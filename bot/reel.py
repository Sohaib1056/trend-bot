"""Fast-cut vertical Reel (1080x1920), built like the big viral news pages:

  0.0s  hook: the famous face (or the best footage) and the first spoken line as subtitles (no headline on top)
  every ~2s a new scene, never the same picture twice in a row: real moving footage first (NASA for space stories,
        Pixabay, Wikimedia Commons), real photos only when no clip fits the line, all checked by the AI judge;
        clean hard cuts
  voice: AI narration (Cloudflare Deepgram Aura-2) with big word-by-word subtitles in the middle of the screen
  end   "FOLLOW HYPE ATLAS" banner over the footage (no black screen, so the Reel loops smoothly)
  All text stays inside the Reels safe zone (Facebook covers the bottom ~35% with the caption and buttons).
Music: a random track from assets/music/ (royalty-free), quieter under the voice.
"""
import base64
import collections
import glob
import io
import os
import random
import re
import subprocess
import time
import traceback

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from . import config, kinetic
from .growth import FOLLOW_PROMISE
from .poster import (COMMONS_SKIP, NOT_THE_PERSON, FREE_LICENSE, MARKER, INK, PAD, PINK, ORANGE, YELLOW, WHITE, WIKI_UA,
                     BROWSER_UA, _cloudflare_image, _cover, _download, _enhance, _fit, _font, _hgradient, _logo,
                     _wm_thumb, openverse_person, fresh_first, is_recent, nasa_photos, note_used,
                     _paste_rounded, _tokens, _vfade)

RW, RH = 1080, 1920
FPS = 30
PHOTO_W = 1920       # Wikimedia copy width: 1280px photos were blown up ~1.5-2x on a 1080x1920 screen and looked soft
SCENE = 2.0          # target seconds per scene
MAX_SCENES = 9
VOICE_AT = 0.3       # narration starts after the hook frame
END_LEN = 1.8        # follow banner at the end (when there is no voice to time it)
SUB_Y = 1225         # centre of the subtitles: low in the Reels safe zone, under the face (owner: a bit lower)
FACE_Y = 720         # where a face is placed: below the logo, above the subtitles
MUSIC_DIR = os.path.join(config.BASE_DIR, "assets", "music")
# backup footage searches per category, so every Reel gets moving video even when the story is hard to match
BROLL = {
    "SPORTS": ["stadium crowd cheering", "sports fans celebrating"],
    "CELEBRITY": ["red carpet cameras", "paparazzi flash"],
    "TV & FILM": ["film set camera", "cinema audience"],
    "MUSIC": ["concert crowd lights", "stage lights singer"],
    "TECH": ["technology digital", "smartphone screen"],
    "AI": ["artificial intelligence", "robot technology", "data center servers"],
    "POLITICS": ["white house washington", "american flag waving", "us capitol"],
    "GAMING": ["gaming setup neon", "video game controller"],
    "SHOPPING": ["shopping bags city", "online shopping phone"],
    "ROYALS": ["london buckingham palace", "royal guard london"],
    "WEATHER": ["storm clouds timelapse", "heavy rain city"],
    "BUSINESS": ["stock market screen", "city skyline business"],
    "SCIENCE": ["science laboratory", "space stars galaxy"],
    "VIRAL": ["city night timelapse", "crowd phones filming"],
}
CLIP_DIR = os.path.join(config.OUTPUT_DIR, "clips")


def _ease(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def _with_alpha(layer, a):
    if a >= 1:
        return layer
    out = layer.copy()
    out.putalpha(layer.getchannel("A").point(lambda v: int(v * max(0.0, a))))
    return out


_STORY = {"text": "", "things": ()}  # what this Reel is about: every scene is judged against the story, not only its own line


def _green_screen(im):
    """A cut-out clip on flat studio green (live 2027-01-01: a cartoon man on green in the Neuralink Reel)."""
    px = im.convert("RGB").resize((48, 48)).tobytes()
    flat = sum(px[i + 1] > 90 and px[i + 1] > px[i] * 1.8 and px[i + 1] > px[i + 2] * 1.8 for i in range(0, len(px), 3))
    return flat > 48 * 48 * 0.35


def _judge(im, line, thing="", ai=False):
    """The judge's score for one scene of this Reel (see ai.judge_image)."""
    from .ai import judge_image
    if _green_screen(im):
        return 0.0, 0.0, None
    return judge_image(im, line, broll=True, ai=ai, story=_STORY["text"] or line, thing=thing)


def _clip_frame(path, start, width=540):
    """One frame of a clip as it will be seen, or None."""
    import imageio_ffmpeg
    try:
        out = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-ss", str(start), "-i", path,
                              "-frames:v", "1", "-vf", f"scale={width}:-2", "-f", "image2pipe", "-c:v", "png", "-"],
                             capture_output=True, timeout=60).stdout
        return Image.open(io.BytesIO(out)).convert("RGB") if out else None
    except Exception:
        return None


def _clip_start(duration):
    return 1.0 if duration >= 5 else 0.0  # skip slow fade-ins


def _clip_ok(path, duration, line, need):
    """Judges the frame the Reel will really show: a thumbnail can come from another part of the clip (dry run 973: a
    'car interior' thumbnail, but only clouds on screen)."""
    im = _clip_frame(path, _clip_start(duration) + 0.7)
    score = _judge(im, line) if im is not None else None
    return score is None or (score[0] >= need and score[1] >= 6)


def _bars(im):
    """Black bars baked into a clip's top and bottom: (first, last) picture row as fractions, (0, 1) when there are none."""
    w, h = im.size
    rows = [im.crop((0, y, w, y + 1)).convert("L").getextrema()[1] for y in range(h)]
    top = next((y for y, v in enumerate(rows) if v > 24), 0)
    bottom = next((y for y, v in enumerate(reversed(rows)) if v > 24), 0)
    # a letterbox is even: a dark sky or a black floor alone is part of the picture
    if min(top, bottom) < h * 0.03 or abs(top - bottom) > h * 0.04 or top + bottom > h * 0.5:
        return 0.0, 1.0
    return (top + 2) / h, (h - bottom - 2) / h


# ------------------------------------------------------------------ footage
def _pixabay_videos(post, want=3, queries=None, context=None, seen=None, max_judge=9):
    """Real stock video clips for the story, each checked by the AI judge (via its thumbnail).
    queries/context: search for one scene of the narration and judge the clip against that line."""
    from .ai import judge_image
    key = os.getenv("PIXABAY_API_KEY", "").strip()
    if queries is None:
        queries = [q for q in (post.get("video_queries") or []) if isinstance(q, str) and q.strip()]
        queries += [post.get("image_query") or ""] + BROLL.get((post.get("badge") or "").upper(), BROLL["VIRAL"])
    if not key or want <= 0:
        return []
    headline = context or post["headline"].replace("*", "")
    os.makedirs(CLIP_DIR, exist_ok=True)
    clips, judged = [], 0
    seen = set() if seen is None else seen
    for q in queries:  # space stories: real NASA footage of actual launches first, stock footage after
        if len(clips) < want and q.strip() and SPACE.search(q + " " + headline):
            clips += _nasa_videos(q, want - len(clips), headline, seen)
    for q in queries:
        if len(clips) >= want or judged >= max_judge or not q.strip():
            continue
        try:
            r = requests.get("https://pixabay.com/api/videos/", timeout=20, params={
                "key": key, "q": q[:100], "safesearch": "true", "order": "popular", "per_page": 12})
            hits = [h for h in r.json().get("hits", []) if h.get("duration", 0) >= 3 and h["id"] not in seen]
        except Exception as e:
            print(f"[reel] Pixabay video search failed for '{q}': {e}")
            continue
        # full-HD (or bigger) first: smaller clips look soft when cropped to 9:16; vertical clips first
        hits.sort(key=lambda h: (max(h["videos"]["large"].get("width", 0), h["videos"]["large"].get("height", 0)) < 1920,
                                 h["videos"]["large"].get("height", 0) <= h["videos"]["large"].get("width", 1)))
        taken = 0
        for h in hits[:4]:
            if len(clips) >= want or judged >= max_judge or taken >= 2:
                break
            seen.add(h["id"])
            v = h["videos"].get("large") or {}
            if not v.get("url") or v.get("width", 0) < 1280:
                v = h["videos"].get("medium") or {}
            if not v.get("url") or max(v.get("width", 0), v.get("height", 0)) < 1280:  # soft, low-res clips look cheap
                continue
            try:
                judged += 1
                thumb = _download(v["thumbnail"]) if v.get("thumbnail") else None
                score = None if thumb is None else _judge(thumb, headline) if context else judge_image(thumb, headline, broll=True)
                # a line's clip must clearly show what the line says (12-03: 5-6 let a vintage car into a Tesla chip
                # Reel and a stranger on a rooftop into a Starship one)
                if score is not None and (score[0] < (7 if context else 6) or score[1] < 6):
                    print(f"[reel] clip {h['id']} for '{q}' rejected by the judge")
                    continue
                path = os.path.join(CLIP_DIR, f"{h['id']}.mp4")
                if not os.path.exists(path):
                    data = requests.get(v["url"], timeout=90)
                    data.raise_for_status()
                    with open(path, "wb") as f:
                        f.write(data.content)
                if context and not _clip_ok(path, h.get("duration", 0), headline, 7):
                    judged += 1
                    print(f"[reel] clip {h['id']} for '{q}' rejected by the judge (the part on screen)")
                    continue
                clips.append((path, h.get("duration", 0)))
                taken += 1
                print(f"[reel] clip {h['id']} for '{q}' ({v.get('width')}x{v.get('height')}, {h.get('duration')}s)")
            except Exception as e:
                print(f"[reel] clip {h.get('id')} failed: {e}")
    for q in queries:  # owner, 12-19: more real moving footage: Pexels' free videos (same key as the photos)
        if len(clips) < want and judged < max_judge and q.strip():
            got, j = _pexels_videos(q, want - len(clips), headline, seen, context, max_judge - judged)
            clips += got
            judged += j
    for q in queries:  # Pixabay short: free Wikimedia Commons videos
        if len(clips) < want and q.strip():
            clips += _commons_videos(q, want - len(clips), headline, seen)
    return clips


def _pexels_videos(q, want, headline, seen, context=None, max_judge=4):
    """Free Pexels stock clips (free licence, no credit needed), checked by the judge like the Pixabay ones.
    Returns ([(path, seconds)], clips judged)."""
    from .ai import judge_image
    key = config.PEXELS_API_KEY
    if not key or want <= 0 or max_judge <= 0:
        return [], 0
    try:
        r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": key}, timeout=20,
                         params={"query": q[:100], "per_page": 10, "size": "medium"})
        vids = [v for v in r.json().get("videos", []) if v.get("duration", 0) >= 3 and f"px{v['id']}" not in seen]
    except Exception as e:
        print(f"[reel] Pexels video search failed for '{q}': {e}")
        return [], 0
    out, judged = [], 0
    for v in vids[:4]:
        if len(out) >= want or judged >= max_judge or len(out) >= 2:
            break
        seen.add(f"px{v['id']}")
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("link")
                 and 1280 <= max(f.get("width") or 0, f.get("height") or 0) <= 2160]
        if not files:
            continue
        # vertical first, then the size closest to full HD (4K files are slow to download and cut)
        f = min(files, key=lambda f: ((f.get("height") or 0) <= (f.get("width") or 1),
                                      abs(max(f.get("width") or 0, f.get("height") or 0) - 1920)))
        try:
            judged += 1
            thumb = _download(v["image"]) if v.get("image") else None
            score = None if thumb is None else _judge(thumb, headline) if context else judge_image(thumb, headline, broll=True)
            if score is not None and (score[0] < (7 if context else 6) or score[1] < 6):
                print(f"[reel] Pexels clip {v['id']} for '{q}' rejected by the judge")
                continue
            path = os.path.join(CLIP_DIR, f"px{v['id']}.mp4")
            if not os.path.exists(path):
                data = requests.get(f["link"], timeout=90)
                data.raise_for_status()
                with open(path, "wb") as fh:
                    fh.write(data.content)
            if context and not _clip_ok(path, v.get("duration", 0), headline, 7):
                judged += 1
                print(f"[reel] Pexels clip {v['id']} for '{q}' rejected by the judge (the part on screen)")
                continue
            out.append((path, v.get("duration", 0)))
            print(f"[reel] Pexels clip {v['id']} for '{q}' ({f.get('width')}x{f.get('height')}, {v.get('duration')}s)")
        except Exception as e:
            print(f"[reel] Pexels clip {v.get('id')} failed: {e}")
    return out, judged


SPACE = re.compile(r"\b(space|rocket|launch|nasa|starship|spacex|mars|moon|orbit|astronaut|satellite|starlink|iss)\b", re.I)


def _judge_clip(thumb_url, context, headers=None):
    try:
        score = _judge(_download(thumb_url, headers), context)
    except Exception:
        return True  # no thumbnail to check: accept
    return score is None or (score[0] >= 6 and score[1] >= 6)


def _nasa_videos(q, want, context, seen):
    """NASA image & video library (public domain). Streamed straight from NASA, skipping the opening titles."""
    out = []
    try:
        items = requests.get("https://images-api.nasa.gov/search", params={"q": q, "media_type": "video"},
                             timeout=20).json()["collection"]["items"]
    except Exception as e:
        print(f"[reel] NASA search failed: {e}")
        return out
    for it in items[:6]:
        if len(out) >= want:
            break
        nid = (it.get("data") or [{}])[0].get("nasa_id", "")
        if not nid or nid in seen:
            continue
        seen.add(nid)
        try:
            files = [f.replace(" ", "%20").replace("http://", "https://")
                     for f in requests.get(it["href"].replace(" ", "%20"), timeout=20).json()]
            # full HD first: a 720p clip cropped to 9:16 is blown up ~2.7x and looks blurry
            mp4 = next((f for size in ("~large.mp4", "~medium.mp4") for f in files if f.endswith(size)), None)
            thumb = next((f for f in files if f.endswith("~small.jpg") or f.endswith("~thumb.jpg")), None)
            if mp4 and (not thumb or _judge_clip(thumb, context)):
                out.append((mp4, 60, 20.0))  # from 20s: past the title card NASA puts at the start
                print(f"[reel] NASA clip for '{q}': {nid}")
        except Exception as e:
            print(f"[reel] NASA clip {nid} failed: {e}")
    return out


def _commons_videos(q, want, context, seen):
    """Free-licensed videos on Wikimedia Commons, streamed from Commons."""
    out = []
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=WIKI_UA, timeout=25, params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": f"{q} filetype:video", "gsrlimit": 10,
            "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 640})
        pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    except Exception as e:
        print(f"[reel] Commons video search failed: {e}")
        return out
    for p in pages:
        if len(out) >= want:
            break
        ii = (p.get("imageinfo") or [{}])[0]
        lic = ii.get("extmetadata", {}).get("LicenseShortName", {}).get("value", "")
        if not ii.get("url") or ii["url"] in seen or not lic.lower().startswith(FREE_LICENSE) or ii.get("size", 0) > 300e6:
            continue
        if min(ii.get("width", 0), ii.get("height", 0)) < 720:  # HD only
            continue
        seen.add(ii["url"])
        if ii.get("thumburl") and not _judge_clip(ii["thumburl"], context, WIKI_UA):
            continue
        out.append((ii["url"], 30, 1.0))
        print(f"[reel] Commons video for '{q}': {p.get('title', '')[:60]} ({lic})")
    return out


def _base_file(title):
    """'File:X, official portrait (cropped).jpg' and 'X, official portrait.jpg' are the same picture."""
    return re.sub(r"\s*\([^)]*\)|\.\w+$|^file:", "", title.lower().replace("_", " ")).strip()


def _person_photos(post, want=3, used=()):
    """More real photos of the person in the story (Wikimedia Commons, free licences only), checked by the judge."""
    from .ai import judge_image
    name = (post.get("wiki_title") or "").strip()
    if not name or not post.get("_person") or want <= 0:
        return []
    last = name.split()[-1].lower()
    out, judged = [], 0
    used = {_base_file(u) for u in used if u}
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=WIKI_UA, timeout=25, params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": f'"{name}" filetype:bitmap', "gsrlimit": 30,
            "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": PHOTO_W})
        pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
        pages = fresh_first(pages, lambda p: p.get("title", ""), post["headline"].replace("*", ""))  # owner, 12-19
    except Exception as e:
        print(f"[reel] Commons search for '{name}' failed: {e}")
        pages = []
    for p in pages:
        if len(out) >= want or judged >= 5:
            break
        title, ii = p.get("title", ""), (p.get("imageinfo") or [{}])[0]
        if (last not in title.lower() or not title.lower().endswith((".jpg", ".jpeg")) or COMMONS_SKIP.search(title)
                or NOT_THE_PERSON.search(title)):
            continue
        if _base_file(title) in used:  # a crop of a photo already in the Reel
            continue
        if min(ii.get("width", 0), ii.get("height", 0)) < 900:
            continue
        meta = ii.get("extmetadata", {})
        lic = meta.get("LicenseShortName", {}).get("value", "")
        if not lic.lower().startswith(FREE_LICENSE) or "non-free" in lic.lower():
            continue
        try:
            im = _download(ii.get("thumburl") or ii["url"], WIKI_UA)
            judged += 1
            score = judge_image(im, f"News about {name}")
            if score is not None and (score[0] < 6 or score[1] < 6):
                print(f"[reel] photo {title[:50]} rejected by the judge")
                continue
            artist = re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value", "")).strip()[:40] or "Wikimedia Commons"
            used.add(_base_file(title))
            note_used(title)
            out.append((im, f"{artist}, {lic}, via Wikimedia Commons", score[2] if score else None))
            print(f"[reel] extra photo of {name}: {title[:60]}")
        except Exception as e:
            print(f"[reel] photo {title[:40]} failed: {e}")
    if len(out) < want:  # Commons busy or short: more free photos from Openverse (Flickr etc.)
        for im, credit, face in openverse_person(name, post["headline"].replace("*", ""), want - len(out)):
            out.append((im, credit.replace("📷 Photo: ", ""), face))
    return out


_OPENVERSE = {"down": False}  # Openverse often times out: after one failure, skip it for the rest of the run


def _real_photo(query, line, seen):
    """A real, free-licensed photo (Openverse: Flickr, Wikimedia...) of the exact thing a line names, e.g. 'Tesla
    Roadster' or 'Falcon 9 launch'; the judge must find it on-topic and good-looking. Returns (img, credit) or None."""
    if _OPENVERSE["down"]:
        return None
    try:
        r = requests.get("https://api.openverse.org/v1/images/", headers=WIKI_UA, timeout=15, params={
            "q": query, "license_type": "commercial", "page_size": 20})
        results = r.json().get("results", [])
    except Exception as e:
        print(f"[reel] Openverse search for '{query}' failed: {str(e)[:120]} -> skipping Openverse for this run")
        _OPENVERSE["down"] = True
        return None
    good = [x for x in results if min(x.get("width") or 0, x.get("height") or 0) >= 900 and x.get("url") not in seen
            and not COMMONS_SKIP.search(x.get("title") or "")]
    if _STORY["things"]:  # a story about one product: only photos named after it (975: a toy robot for Optimus)
        good = [x for x in good if any(_core(t) and _core(t) <= _words_of(x.get("title") or "") for t in _STORY["things"])]
    good = fresh_first(good, lambda x: x.get("url") or "", line)  # owner, 12-19: pictures not shown lately first
    for x in good[:3]:
        seen.add(x["url"])
        url = _wm_thumb(x["url"], PHOTO_W) if x.get("source") == "wikimedia" and (x.get("width") or 0) > PHOTO_W else x["url"]
        try:
            im = _download(url, WIKI_UA if x.get("source") == "wikimedia" else BROWSER_UA)
            score = _judge(im, line)
            if score is None:  # 12-07: with every judge busy a random Flickr portrait went into an Elon Reel
                print(f"[reel] no judge free -> not using an unchecked Openverse photo for '{query}'")
                return None
            if score[0] < 7 or score[1] < 6:  # the backup judge gives most good photos a 6: on-topic counts more
                print(f"[reel] photo for '{query}' rejected by the judge")
                continue
            lic = x.get("license", "")
            lic = "public domain" if lic in ("cc0", "pdm") else f"CC {lic.upper()} {x.get('license_version', '')}".strip()
            print(f"[reel] real photo for '{query}': {(x.get('title') or '')[:50]} ({x.get('source')})")
            note_used(x["url"])
            return im, f"{(x.get('creator') or 'unknown')[:40]}, {lic}, via {(x.get('source') or 'Openverse').title()}"
        except Exception as e:
            print(f"[reel] photo for '{query}' failed: {e}")
    return None


_COMMONS = {}  # search words -> free Commons photos found


def _commons_scene(query, line, seen, tries=3):
    """A free photo of what a line names from all of Wikimedia Commons, not only from one Wikipedia article.
    Returns (img, credit) or None."""
    if query not in _COMMONS:
        items = []
        try:
            r = requests.get("https://commons.wikimedia.org/w/api.php", headers=WIKI_UA, timeout=25, params={
                "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
                "gsrsearch": f"{query} filetype:bitmap", "gsrlimit": 30,
                "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": PHOTO_W})
            for p in sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99)):
                name, ii = p.get("title", ""), (p.get("imageinfo") or [{}])[0]
                meta = ii.get("extmetadata", {})
                lic = meta.get("LicenseShortName", {}).get("value", "")
                if (not name.lower().endswith((".jpg", ".jpeg")) or COMMONS_SKIP.search(name) or NOT_A_SCENE.search(name)
                        or NOT_THE_PERSON.search(name) or min(ii.get("width", 0), ii.get("height", 0)) < 900
                        or not lic.lower().startswith(FREE_LICENSE) or "non-free" in lic.lower()):
                    continue
                artist = re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value", "")).strip()[:40]
                items.append((name, ii.get("thumburl") or ii["url"], f"{artist or 'Wikimedia Commons'}, {lic}, via Wikimedia Commons"))
        except Exception as e:
            print(f"[reel] Commons search for '{query}' failed: {str(e)[:120]}")
        _COMMONS[query] = items
    for name, url, credit in fresh_first(_COMMONS[query], lambda x: x[0], line):
        if tries <= 0:
            break
        if url in seen or _base_file(name) in seen:
            continue
        if _STORY["things"] and not any(_core(t) and _core(t) <= _words_of(name) for t in _STORY["things"]):
            continue
        seen.update((url, _base_file(name)))
        tries -= 1
        try:
            im = _download(url, WIKI_UA, attempts=2)
            score = _judge(im, line)
            if score is None or score[0] < 7 or score[1] < 6:
                print(f"[reel] Commons photo {name[5:55]} rejected by the judge")
                continue
            print(f"[reel] Commons photo for '{query}': {name[5:65]}")
            note_used(name)
            return im, credit
        except Exception as e:
            print(f"[reel] Commons photo {name[5:45]} failed: {str(e)[:100]}")
    return None


MIN_PICTURES = 5  # owner, 2027-01-02: every Reel shows at least 5 different pictures or clips and never one twice;
# a story without that many goes out as a photo
MAX_HOLD = 3.7  # a picture stays at most this many seconds


class TooFewPictures(RuntimeError):
    pass


AI_SCENES = 6  # at most this many AI-made scenes in a Reel (about 107 of the 10,000 free daily neurons each)
AI_CREDIT = "some scenes are AI-made illustrations"


def _ai_scene(what, line, seed):
    """A realistic AI picture of what a line describes, only when no real one was found (owner, 2027-01-01: AI pictures
    must look real; 01-02: no repeated pictures). Never a real person; the caption says that it is AI-made."""
    im = _cloudflare_image(f"{what}. The moment: {line}", seed, size=(768, 1344))
    if im is None:
        return None
    score = _judge(im, line, ai=True)
    if score is None or score[0] < 6 or score[1] < 7:
        print(f"[reel] AI picture for '{line[:40]}' rejected by the judge")
        return None
    print(f"[reel] AI picture for: {line[:60]}")
    return im


def _print_of(im):
    """A tiny fingerprint of a picture: (brightness pattern, colours)."""
    g = im.convert("L").resize((9, 8)).tobytes()
    return [g[y * 9 + x] > g[y * 9 + x + 1] for y in range(8) for x in range(8)], im.convert("RGB").resize((6, 6)).tobytes()


def _same_look(a, b):
    """The same shot in another crop or size, or two photos nobody could tell apart at a glance."""
    bits = sum(x != y for x, y in zip(a[0], b[0]))
    color = sum(abs(x - y) for x, y in zip(a[1], b[1])) / len(a[1])
    return (bits <= 10 and color < 40) or color < 9


# article pictures that are not scenes: statistics, documents, maps
NOT_A_SCENE = re.compile(r"trends?\b|graph|statistic|percent|survey|census|by (race|age|state|year)|population|"
                         r"locator|location|document|letter|plaque|table|timeline", re.I)
_WIKI_MEDIA = {}  # article title -> its free photos, so several lines about the same thing share one lookup


# words that do not say WHICH product it is
_COMMON = {"tesla", "spacex", "model", "company", "social", "network", "robot", "chatbot", "second", "generation", "texas"}


def _words_of(text):
    return set(re.findall(r"[a-z0-9]{4,}", text.lower()))


def _core(title):
    """The words that name the thing: 'Tesla Cybercab' -> {cybercab}; empty for a whole company ('Tesla, Inc.')."""
    return _words_of(title) - _COMMON


def _is_star_thing(title):
    from .trends import STAR_WORLD
    return any(title.lower() == t.lower() for ts in STAR_WORLD.values() for t in ts)


def _subjects(text, star):
    """The star's products the story itself names, most mentioned first: their real photos carry the Reel."""
    from .trends import STAR_WORLD
    words = collections.Counter(re.findall(r"[a-z0-9]{4,}", text.lower().replace("'s", "")))
    found = [t for t in STAR_WORLD.get(star, []) if _core(t) and all(words[w] for w in _core(t))]
    return sorted(found, key=lambda t: -min(words[w] for w in _core(t)))


def _nasa_scene(query, line, seen):
    """A NASA photo (public domain) of what a space line names, e.g. 'Starship launch'; judged like the others.
    Returns (img, credit) or None."""
    for im, credit, nid in nasa_photos(query, want=2):
        if nid in seen:
            continue
        seen.add(nid)
        score = _judge(im, line)
        if score is None or score[0] < 6 or score[1] < 7:
            print(f"[reel] NASA photo {nid} for '{query}' rejected by the judge")
            continue
        note_used(nid)
        return im, credit
    return None


def _wiki_photos(title, line, seen, skip="", tries=3):
    """A real photo of exactly what a line names, from the photos in its Wikipedia article (e.g. 'SpaceX Starship',
    'Greg Abbott', 'Tesla Cybertruck'): free licences only, big enough, judged on-topic and good-looking.
    `skip` = the main person's last name: their face is shown once, at the start. Returns (img, credit) or None."""
    if title not in _WIKI_MEDIA:
        try:
            r = requests.get("https://en.wikipedia.org/w/api.php", headers=WIKI_UA, timeout=25, params={
                "action": "query", "format": "json", "generator": "images", "titles": title, "gimlimit": 50,
                "redirects": 1, "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": PHOTO_W})
            pages = list(((r.json().get("query") or {}).get("pages") or {}).values())
        except Exception as e:
            print(f"[reel] Wikipedia photos for '{title}' failed: {e}")
            pages = []
        words = set(re.findall(r"[a-z0-9]+", title.lower()))
        items = []
        for p in pages:
            name, ii = p.get("title", ""), (p.get("imageinfo") or [{}])[0]
            lic = ii.get("extmetadata", {}).get("LicenseShortName", {}).get("value", "")
            if (not name.lower().endswith((".jpg", ".jpeg")) or COMMONS_SKIP.search(name) or NOT_A_SCENE.search(name)
                    or min(ii.get("width", 0), ii.get("height", 0)) < 800
                    or not lic.lower().startswith(FREE_LICENSE) or "non-free" in lic.lower()):
                continue
            artist = re.sub(r"<[^>]+>", "", ii.get("extmetadata", {}).get("Artist", {}).get("value", "")).strip()[:40]
            items.append((name, ii.get("thumburl") or ii["url"], f"{artist or 'Wikimedia Commons'}, {lic}, via Wikimedia Commons"))
        # photos whose file name matches the article (e.g. 'Tesla Cybertruck.jpg') first
        items.sort(key=lambda x: -len(words & set(re.findall(r"[a-z0-9]+", x[0].lower()))))
        _WIKI_MEDIA[title] = items
    for name, url, credit in fresh_first(_WIKI_MEDIA[title], lambda x: x[0], line):  # not shown lately first
        if tries <= 0:
            break
        if url in seen or _base_file(name) in seen or (skip and skip in name.lower()):
            continue
        seen.update((url, _base_file(name)))
        tries -= 1
        try:
            im = _download(url, WIKI_UA, attempts=2)  # a busy photo: take the next one (973 lost ~100 s waiting)
            score = _judge(im, line, title)
            # a photo whose file name names the story's own product ('Tesla Cybercab Rear.jpg') IS that product: only
            # its quality counts (973: seven real Cybercab photos were thrown out as 'car not cybercab')
            sure = title in _STORY["things"] and _core(title) and _core(title) <= _words_of(name)
            if score is not None and (score[1] < 6 if sure else score[0] < 7 or score[1] < 7):  # 984: a groom (6) in a New Year story
                print(f"[reel] Wikipedia photo {name[5:55]} rejected by the judge")
                continue
            print(f"[reel] real photo from '{title}': {name[5:65]}" + (" (shown lately)" if is_recent(name) else ""))
            note_used(name)
            return im, credit
        except Exception as e:
            print(f"[reel] photo {name[5:45]} failed: {e}")
    return None


def _good_still(im, line):
    """Every scene must look good: an AI picture is used only if the judge rates it sharp and fitting."""
    from .ai import judge_image
    score = judge_image(im, line, broll=True, ai=True)
    if score is not None and (score[0] < 5 or score[1] < 7):
        print(f"[reel] AI picture for '{line[:40]}' rejected by the judge (quality {score[1]})")
        return False
    return True


def _ai_images(post, n):
    """Extra AI scenes (different angles of the story) when real footage is short."""
    base = post.get("image_prompt") or post.get("image_query") or ""
    out = []
    for k, angle in enumerate(("close-up detail of", "wide view of", "low-angle view of")[:n]):
        im = _cloudflare_image(f"{angle} {base}", abs(hash(post["key"])) % 100000 + 17 * (k + 1),
                               size=(768, 1344))
        if im is not None:
            out.append(im)
    return out


# ------------------------------------------------------------------ voice
def _voice_text(post):
    text = post.get("voiceover") or (post["headline"] + ". " + post.get("subtext", ""))
    text = text.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "‑": "-", "–": ", ", "—": ", "}))
    text = re.sub(r"[*#_]|[^\x00-ɏ\s]", "", text).strip()  # drop emoji
    # owner, 12-11: one voice for Facebook, Instagram AND YouTube -> 'follow or subscribe'
    greet = (" " + post["_greeting"]) if post.get("_greeting") else ""  # owner, 12-17: 'Merry Christmas from Hype Atlas!'
    return f"{text}{greet} Follow or subscribe to Hype Atlas for {post.get('_follow') or FOLLOW_PROMISE}."  # series: 'part 5 tomorrow'


KOKORO_FILES = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"


def _kokoro(text, path):
    """Kokoro: free, open-source voice that runs on the GitHub runner itself (no key, no limit).
    Installed and downloaded (~340 MB) only when it is needed."""
    import sys
    try:
        import kokoro_onnx  # noqa: F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "kokoro-onnx", "soundfile"], check=True, timeout=600)
    import soundfile
    from kokoro_onnx import Kokoro
    cache = os.path.join(os.path.expanduser("~"), ".cache", "kokoro")
    os.makedirs(cache, exist_ok=True)
    for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
        target = os.path.join(cache, name)
        if not os.path.exists(target):
            with requests.get(KOKORO_FILES + name, stream=True, timeout=120) as r:
                r.raise_for_status()
                with open(target + ".part", "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            os.replace(target + ".part", target)
    voice = Kokoro(os.path.join(cache, "kokoro-v1.0.onnx"), os.path.join(cache, "voices-v1.0.bin"))
    samples, rate = voice.create(text, voice=os.getenv("KOKORO_VOICE", "af_heart"), speed=1.05, lang="en-us")
    wav = path.rsplit(".", 1)[0] + ".wav"
    soundfile.write(wav, samples, rate)
    import imageio_ffmpeg
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", wav, "-b:a", "160k", path], check=True)
    return True


def _tts(text, path):
    """Voiceover: Cloudflare Workers AI (Deepgram Aura-1, then Aura-2: twice the quota)
    first, then Kokoro (free, unlimited, runs locally), then Cloudflare MeloTTS. VOICE_ENGINE=kokoro puts Kokoro
    first. Returns True on success."""
    acc, tok = os.getenv("CF_ACCOUNT_ID", "").strip(), os.getenv("CF_API_TOKEN", "").strip()
    base = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/"
    speaker = os.getenv("VOICE", "asteria")  # the page's usual voice; Aura-2 has the same speaker names
    # Aura-1 first again (11-28): Aura-2 costs twice the Cloudflare quota and used up the free 10,000 daily neurons
    # by midnight, which also stopped the image judge and the backup writer
    engines = [("@cf/deepgram/aura-1", {"text": text, "speaker": speaker, "encoding": "mp3"}),
               ("@cf/deepgram/aura-2-en", {"text": text, "speaker": speaker, "encoding": "mp3"}),
               ("kokoro", None), ("@cf/myshell-ai/melotts", {"prompt": text, "lang": "en"})]
    if os.getenv("VOICE_ENGINE", "").strip().lower() == "kokoro":
        engines.sort(key=lambda e: e[0] != "kokoro")
    for model, body in engines:
        if model == "kokoro":
            try:
                _kokoro(text, path)
                print(f"[reel] voiceover by Kokoro: \"{text}\"")
                return True
            except Exception as e:
                print(f"[reel] voice Kokoro failed: {e}")
            continue
        if not acc or not tok:
            continue
        try:
            r = requests.post(base + model, headers={"Authorization": f"Bearer {tok}"}, json=body, timeout=90)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:150]}")
            if "json" in r.headers.get("content-type", ""):
                audio = (r.json().get("result") or {}).get("audio")
                if not audio:
                    raise RuntimeError(f"no audio: {r.text[:150]}")
                data = base64.b64decode(audio)
            else:
                data = r.content
            if len(data) < 2000:
                raise RuntimeError("audio too short")
            with open(path, "wb") as f:
                f.write(data)
            print(f"[reel] voiceover by {model}: \"{text}\"")
            return True
        except Exception as e:
            print(f"[reel] voice {model} failed: {e}")
    return False


def _audio_secs(exe, path):
    out = subprocess.run([exe, "-i", path], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


# ------------------------------------------------------------------ scenes
def _people(post, photo, want):
    """Real photos of the story's famous person, with where the face is: [(img, face_y)]."""
    people = []
    if post.get("_person"):
        from .ai import judge_image
        score = judge_image(photo, post["headline"].replace("*", ""))  # where is the face?
        people.append((photo, score[2] if score else None))
        extra_people = _person_photos(post, want=want, used=[photo.info.get("wm_file", "")])
        people += [(im, face) for im, _, face in extra_people]
        if extra_people:
            post["_reel_credits"] = [c for _, c, _ in extra_people]
    return people


SEARCH_SECS = 240  # at most this long looking for the Reel's pictures (then reuse what was found)
MIN_SCENE, MAX_SCENE = 1.0, 2.2  # seconds: a new picture at least every ~2s (owner: more scenes)
REEL_LEN = 15.0  # Reels run 15 seconds...
MAX_LEN = 17.0   # ...or up to 17 when the full story needs it (owner's rule)
LIFE_LEN, LIFE_MAX = 25.0, 30.0  # life-story series Reels: 25-30 seconds (owner, 11-11)


def _planned_scenes(post, photo, words, duration):
    """Scenes that follow the narration: the AI split the voiceover into lines and named what each one is about.
    Owner's rule: the person's face once, at the start; then real scenes of exactly what is said - a real photo
    from the Wikipedia article of the thing/person/place the line names, else real footage, else other real
    photos. Returns [(kind, item, frames)] or None."""
    plan = [s for s in (post.get("scenes") or []) if isinstance(s, dict) and str(s.get("line", "")).strip()]
    if len(plan) < 2 or not words:
        return None
    # start time of each line = when its first word is spoken
    starts, idx = [], 0
    for s in plan:
        starts.append(0.0 if not starts else words[min(idx, len(words) - 1)][1])
        idx += len(str(s["line"]).split())
    bounds = [(starts[i], starts[i + 1] if i + 1 < len(plan) else duration) for i in range(len(plan))]
    segs = []  # merge too-short lines into the previous one, split long ones so every scene is ~2s
    for s, (a, b) in zip(plan, bounds):
        if segs and b - a < MIN_SCENE:
            segs[-1][2] = b
            continue
        n = max(1, -(-(b - a) // MAX_SCENE))
        n = int(n)
        segs += [[s, a + (b - a) * j / n, a + (b - a) * (j + 1) / n, j] for j in range(n)]
    people = _people(post, photo, want=1)  # the opening face (+ one spare, only if nothing else can be found)
    backdrop = bool(photo.info.get("backdrop"))  # live 01-02: 'ROSE' on brand colours came back 7 times in one Reel
    others = [im for im in post.get("_extras", []) if im is not photo] + ([] if post.get("_person") or backdrop else [photo])
    main = (post.get("wiki_title") or "").strip()
    skip = main.split()[-1].lower() if main and post.get("_person") else ""  # the face is shown once, at the start
    wikis = list(dict.fromkeys(str(s.get("wiki") or "").strip() for s in plan if str(s.get("wiki") or "").strip()))
    from .trends import STAR_WORLD  # the star's world (rockets, cars, robots...): professional photos for any line
    story = (post["headline"] + " " + str(post.get("voiceover", ""))).lower()
    world = sorted(STAR_WORLD.get(main, []), key=lambda t: not any(w in story for w in re.findall(r"[a-z0-9]{4,}", t.lower())))
    _STORY["text"] = post["headline"].replace("*", "")
    subjects = _subjects(post["headline"].replace("*", "") + " " + str(post.get("voiceover", "")), main)
    _STORY["things"] = tuple(subjects + [w for w in wikis if _is_star_thing(w)])
    if subjects:
        print(f"[reel] the story shows: {', '.join(subjects)}")
    seen, clips_cache, out, stills, credits, used = set(), {}, [], {}, [], set()
    # 12-14: a story with no real pictures (a cat on a Cybercab) made the run judge 150+ photos for 15 minutes and
    # used up the free judge quota; after SEARCH_SECS the remaining scenes reuse the scenes already found
    deadline = time.monotonic() + SEARCH_SECS
    shown = collections.Counter()  # fallback photos taken from each article
    ai_made = 0
    def key(item):  # clips by file, photos (and faces) by object
        first = item[0] if isinstance(item, tuple) else item
        return first if isinstance(first, str) else id(first)

    prints = [_print_of(people[0][0])] if people else []

    def is_new(im):  # never the same picture twice, also not as another file or crop
        p = _print_of(im)
        if any(_same_look(p, q) for q in prints):
            print("[reel] looks like a picture already in this Reel -> another one")
            return False
        prints.append(p)
        return True

    def new_photo(get):
        for _ in range(3):
            got = get()
            if not got:
                return None
            if key(got[0]) not in used and is_new(got[0]):
                credits.append(got[1])
                return got[0]
        return None

    def new_clip(cache_key, fetch):
        if cache_key not in clips_cache:
            clips_cache[cache_key] = fetch()
        for c in clips_cache[cache_key]:
            if key(c) in used:
                continue
            im = None if c[0].startswith("http") else _clip_frame(c[0], _clip_start(c[1]) + 0.7)
            if im is None or is_new(im):
                return c
            used.add(key(c))
        return None

    def ai_scene(what, line, n):
        im = _ai_scene(what, line, abs(hash(post["key"])) % 100000 + 17 * (n + 1))
        return im if im is not None and is_new(im) else None

    for k, (s, a, b, part) in enumerate(segs):
        query = str(s.get("query") or "").strip()
        wiki = str(s.get("wiki") or "").strip()
        line = str(s["line"])
        q = str(s.get("photo") or query).strip()
        tries = []
        if wiki and wiki.lower() != main.lower():  # a real photo of exactly what the line names
            tries.append(("photo", lambda: new_photo(lambda: _wiki_photos(wiki, line, seen, skip))))
            if q:
                tries.append(("photo", lambda: new_photo(lambda: _commons_scene(q, line, seen))))
            tries.append(("photo", lambda: new_photo(lambda: _commons_scene(wiki, line, seen))))
            shown[wiki] += 1
        if query:  # real footage of the action
            tries.append(("video", lambda: new_clip(query, lambda: _pixabay_videos(
                post, want=3, queries=[query], context=line, seen=seen, max_judge=4))))
        if q and SPACE.search(q + " " + line):  # owner, 12-19: NASA's public-domain photos for space lines
            tries.append(("photo", lambda: new_photo(lambda: _nasa_scene(q, line, seen))))
        if q:  # a real photo (Openverse) of the thing the line names
            tries.append(("photo", lambda: new_photo(lambda: _real_photo(q, line, seen))))
            if not (wiki and wiki.lower() != main.lower()):
                tries.append(("photo", lambda: new_photo(lambda: _commons_scene(q, line, seen))))
        # the story's own product: its real photos, before a stock clip of some other car or rocket
        own = [w for w in subjects if w.lower() != wiki.lower()]
        if own:
            w = min(own, key=lambda w: shown[w])
            tries.insert(3 if _is_star_thing(wiki) else 0, ("photo", lambda: new_photo(lambda: _wiki_photos(w, line, seen, skip))))
            shown[w] += 1
        # owner, 11-11: moving footage like a professional Reel, not a slideshow of photos: a clip that fits the
        # line (the judge checks it) comes first, a photo only when there is none. 12-03: but when the line names
        # a real thing (wiki: 'SpaceX Starship', 'Tesla Cybertruck'), its own real photo comes first: a generic
        # stock clip showed a different rocket in a Starship Reel
        if not own and not (wiki and wiki.lower() != main.lower()):
            tries.sort(key=lambda t: t[0] != "video")
        kind = item = None
        if k == 0 and people:  # owner's rule: the person's face once, at the start; then real scenes
            kind, item = "face", people[0]
        late = time.monotonic() > deadline
        if late and not kind and out:
            print(f"[reel] picture search over {SEARCH_SECS}s -> only the last checks now")
        for kd, fn in ([] if kind or (late and out) else tries):
            item = fn()
            if item is not None:
                kind = kd
                break
        if kind is None and not late:  # another professional real photo: the story's articles, then the star's world
            # a story about one product never borrows another one (975: a Cybertruck at the end of a robot Reel)
            pool = [w for w in dict.fromkeys(wikis + (subjects or world)) if w.lower() != main.lower()]
            for w in sorted(pool, key=lambda w: shown[w])[:4]:  # a different article each time (not 5x Cybertruck)
                if time.monotonic() > deadline:
                    break
                item = new_photo(lambda: _wiki_photos(w, line, seen, skip, tries=2))
                if item is not None:
                    kind = "photo"
                    shown[w] += 1
                    break
        # a made-up picture of a real product would be wrong: those stories show the real one from another side instead
        if kind is None and not subjects and ai_made < AI_SCENES and time.monotonic() < deadline + 60:
            item = ai_scene(q or str(post.get("image_prompt") or line), line, k)
            if item is not None:
                kind = "photo"
                ai_made += 1
        if kind is None and others:  # another good picture found for the poster
            while others and kind is None:
                im = others.pop(0)
                if is_new(im):
                    kind, item = "photo", im
                    ai_made += bool(im.info.get("ai"))
        frames = int(round((b - a) * FPS))
        if kind is None:  # nothing new: no picture is shown twice, the scenes around it stay on longer
            out.append([None, None, frames])
            print(f"[reel] {a:4.1f}-{b:4.1f}s no new picture for: {line[:60]}")
            continue
        if kind != "face":
            used.add(key(item))
        out.append([kind, item, frames])
        print(f"[reel] {a:4.1f}-{b:4.1f}s {kind:5} for: {line[:60]}")
    # too few: more pictures of the story's product and its person, then realistic AI scenes
    need = max(MIN_PICTURES, -(-duration // MAX_HOLD))
    story = post["headline"].replace("*", "")
    more = [("video", lambda q=q: new_clip(q, list)) for q, got in clips_cache.items() for _ in got]  # passed, not shown yet
    more += [("photo", lambda w=w: new_photo(lambda: _wiki_photos(w, story, seen, skip))) for w in subjects + wikis] + [
        ("photo", lambda w=w: new_photo(lambda: _commons_scene(w, story, seen))) for w in subjects + wikis] + [
        ("face", lambda p=p: p if is_new(p[0]) else None) for p in people[1:]]
    angles = ("wide view of", "close-up detail of", "low-angle view of", "view from behind of", "view from above of")
    base = str(post.get("image_prompt") or post.get("image_query") or story)
    if not subjects:
        more += [("ai", lambda n=n, g=g: ai_scene(f"{g} {base}", story, 50 + n)) for n, g in enumerate(angles)]
    for kd, get in more:
        gaps = [i for i, x in enumerate(out) if x[0] is None]
        if len(out) - len(gaps) >= need or time.monotonic() > deadline + 120:
            break
        item = get() if kd != "ai" or ai_made < AI_SCENES else None
        if item is None:
            continue
        ai_made += kd == "ai"
        spot = gaps[len(gaps) // 2] if gaps else None
        if spot is not None:
            out[spot][:2] = ["photo" if kd == "ai" else kd, item]
        else:  # every line has a picture but there are few lines: split the longest scene
            i = max(range(len(out)), key=lambda i: out[i][2])
            half = out[i][2] // 2
            out[i][2] -= half
            out.insert(i + 1, ["photo" if kd == "ai" else kd, item, half])
    total = sum(x[2] for x in out)
    kept = [x for x in out if x[0] is not None]
    for i, x in enumerate(out):  # a line without a picture: the scene before it stays on, or the next one starts early
        if x[0] is None and kept:
            near = next((y for y in reversed(out[:i]) if y[0] is not None), None) or next(y for y in out[i:] if y[0] is not None)
            near[2] += x[2]
    if kept and max(x[2] for x in kept) > MAX_HOLD * FPS:  # one picture would stand too long: share the time evenly
        for i, x in enumerate(kept):
            x[2] = total * (i + 1) // len(kept) - total * i // len(kept)
    out = kept
    if ai_made:
        credits.append(AI_CREDIT)
    shots = collections.Counter(key(x[1]) for x in out)
    print(f"[reel] {len(out)} scenes, {len(shots)} different pictures, {ai_made} AI-made")
    if len(shots) < need:
        raise TooFewPictures(f"only {len(shots)} different pictures for this story")
    if credits:  # real photos used need attribution in the caption
        post["_reel_credits"] = list(dict.fromkeys((post.get("_reel_credits") or []) + credits))
    out[-1][2] += int(duration * FPS) - sum(n for _, _, n in out)  # exact total length
    return [tuple(x) for x in out]


def _scenes(post, photo, count):
    """Ordered list of ('photo', img) / ('video', (path, duration)) scenes, no picture shown twice in a row."""
    people = _people(post, photo, want=0)[:1]  # owner's rule: the face once, at the start
    others =([] if post.get("_person") else [photo]) + [im for im in post.get("_extras", []) if im is not photo]
    videos = _pixabay_videos(post, want=min(4, count - len(people)))
    scenes = []
    if people:  # a real face is the strongest hook
        scenes.append(("face", people.pop(0)))
    elif videos:
        scenes.append(("video", videos.pop(0)))
    while len(scenes) < count and (videos or people or others):
        for pool, kind in ((videos, "video"), (people, "face"), (others, "photo")):
            if pool and len(scenes) < count:
                scenes.append((kind, pool.pop(0)))
    distinct = len(scenes)
    k, reuse = 0, [x for x in scenes if x[0] != "face"] or scenes[:]  # the face is not repeated
    while len(scenes) < count:  # still short: re-use pictures, never next to themselves
        cand = reuse[k % len(reuse)]
        if cand is not scenes[-1] or len(reuse) == 1:
            scenes.append(cand)
        k += 1
    print(f"[reel] {len(scenes)} scenes ({distinct} different): " + ", ".join(kind for kind, _ in scenes))
    return scenes


def _video_frames(exe, path, duration, n, start=None):
    """Yields n RGB frames of the clip (a file or a URL to stream), cropped to fill 1080x1920
    (last frame held if the clip is short)."""
    if start is None:
        start = _clip_start(duration)
    net = ["-rw_timeout", "30000000"] if path.startswith("http") else []  # give up on a stalled stream after 30s
    # NASA videos have their own captions burned in at the bottom: cut that band off so they don't clash with ours
    trim = "crop=iw:ih*0.8:0:0," if "nasa.gov" in path else ""
    if not trim and not path.startswith("http"):
        im = _clip_frame(path, start + 0.7, 270)
        a, b = _bars(im) if im is not None else (0.0, 1.0)
        if (a, b) != (0.0, 1.0):
            trim = f"crop=iw:ih*{b - a:.4f}:0:ih*{a:.4f},"
            print(f"[reel] black bars cut off {os.path.basename(path)}")
    cmd = [exe, "-loglevel", "error", *net, "-ss", str(start), "-i", path, "-an",
           "-vf", f"{trim}scale={RW}:{RH}:force_original_aspect_ratio=increase,crop={RW}:{RH},fps={FPS},eq=contrast=1.06:saturation=1.15",
           "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    size, last = RW * RH * 3, None
    try:
        for _ in range(n):
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            last = Image.frombytes("RGB", (RW, RH), buf)
            yield last
            n -= 1
    finally:
        proc.stdout.close()
        proc.wait()
    if last is None:
        raise RuntimeError(f"could not decode {os.path.basename(path)}")
    for _ in range(n):
        yield last


MOVES = [(1.00, 1.16, 0.5, 0.35), (1.16, 1.02, 0.5, 0.3), (1.08, 1.18, 0.3, 0.3), (1.08, 1.18, 0.7, 0.35)]
FACE_MOVES = [(1.00, 1.12), (1.12, 1.02), (1.04, 1.16)]  # slow push-in / pull-out, face stays in place


# ------------------------------------------------------------------ 3D motion (owner, 12-19)
# Owner: Reels should move like real video, not a slideshow. A free AI depth model (Depth Anything V2 Small,
# Apache-2.0, 27 MB, runs on the GitHub runner's CPU) sees what is near and what is far in a photo; the camera move
# then pushes near things (a face, a rocket, a car) more than the background, like a real camera shot. The photo
# itself is never changed (no AI-made pictures, no deepfake): only how the camera moves over it. Same framing as
# before (the owner's 27f613f look). Any problem -> the plain Ken Burns move, never a lost Reel.
DEPTH_MODEL = "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model_quantized.onnx"
DEPTH_ON = os.getenv("REEL_3D", "true").strip().lower() not in ("0", "false", "no", "off")
DEPTH_PUSH, DEPTH_SWAY, MESH = 0.08, 0.03, 20  # near things grow 8% more; a 3% sideways parallax; 20px warp cells
_DEPTH = {"session": None, "failed": False}


def _depth_session():
    if _DEPTH["session"] is not None or _DEPTH["failed"] or not DEPTH_ON:
        return _DEPTH["session"]
    try:
        import onnxruntime as ort
        cache = os.path.join(os.path.expanduser("~"), ".cache", "depth")
        os.makedirs(cache, exist_ok=True)
        target = os.path.join(cache, "depth-anything-v2-small-q.onnx")
        if not os.path.exists(target):
            with requests.get(DEPTH_MODEL, stream=True, timeout=120) as r:
                r.raise_for_status()
                with open(target + ".part", "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            os.replace(target + ".part", target)
        _DEPTH["session"] = ort.InferenceSession(target, providers=["CPUExecutionProvider"])
        print("[reel] 3D motion: depth model ready")
    except Exception as e:
        _DEPTH["failed"] = True
        print(f"[reel] 3D motion off for this run ({e}) -> normal zoom")
    return _DEPTH["session"]


def _depth_map(img):
    """0 = far, 1 = near, for every pixel of img (numpy float32), or None."""
    sess = _depth_session()
    if sess is None:
        return None
    try:
        import numpy as np
        w = 518
        h = max(14, int(round(img.height * w / img.width / 14)) * 14)
        x = np.asarray(img.convert("RGB").resize((w, h), Image.BICUBIC), dtype=np.float32) / 255.0
        x = (x - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
        out = sess.run(None, {"pixel_values": x.transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
        d = (out - out.min()) / max(1e-6, float(out.max() - out.min()))
        dm = Image.fromarray((d * 255).astype(np.uint8)).resize(img.size, Image.BICUBIC).filter(ImageFilter.GaussianBlur(6))
        return np.asarray(dm, dtype=np.float32) / 255.0
    except Exception as e:
        print(f"[reel] depth failed ({e}) -> normal zoom for this picture")
        return None


def _moving_views(canvas, rects):
    """The camera windows `rects` [(left, top, w, h) per frame] of canvas, in 3D when the depth model works."""
    dep = _depth_map(canvas) if len(rects) >= 3 else None  # a single still (the cover) needs no 3D
    if dep is None:
        for r in rects:
            yield _view(canvas, *r)
        return
    import numpy as np
    from PIL import ImageTransform
    H, W = dep.shape
    gys = np.arange(0, RH + MESH, MESH, dtype=np.float32)
    gxs = np.arange(0, RW + MESH, MESH, dtype=np.float32)
    uy, ux = np.meshgrid(gys / RH - 0.5, gxs / RW - 0.5, indexing="ij")  # -0.5..0.5 across the frame
    zoom_in = len(rects) < 2 or rects[-1][2] <= rects[0][2]
    n = len(rects)
    for i, (left, top, w, h) in enumerate(rects):
        t = i / max(1, n - 1)
        e = t * t * (3 - 2 * t)
        p = e if zoom_in else 1 - e  # the camera moving in (or back out): near things lead the move
        cx, cy = left + w / 2, top + h / 2
        d = dep[np.clip((cy + uy * h).astype(np.int32), 0, H - 1), np.clip((cx + ux * w).astype(np.int32), 0, W - 1)]
        s = 1 + DEPTH_PUSH * p * d
        sx = np.clip(cx + ux * w / s + DEPTH_SWAY * w * (e - 0.5) * (d - 0.5), 0, W - 1)
        sy = np.clip(cy + uy * h / s, 0, H - 1)
        mesh = []
        for r in range(len(gys) - 1):
            for c in range(len(gxs) - 1):
                mesh.append(((int(gxs[c]), int(gys[r]), int(min(gxs[c + 1], RW)), int(min(gys[r + 1], RH))),
                             (float(sx[r, c]), float(sy[r, c]), float(sx[r + 1, c]), float(sy[r + 1, c]),
                              float(sx[r + 1, c + 1]), float(sy[r + 1, c + 1]), float(sx[r, c + 1]), float(sy[r, c + 1]))))
        yield canvas.transform((RW, RH), ImageTransform.MeshTransform(mesh), Image.BICUBIC)


def _face_frames(img, n, face_y, move, at=FACE_Y):
    """Person photo with the face held at `at`: clear of the headline card above and the subtitles below.
    A blurred copy of the photo fills any space above it when the face sits high in the picture."""
    z0, z1 = move
    face_y = 0.33 if face_y is None else face_y  # head-and-shoulders portraits: face in the upper third
    src = _enhance(img).convert("RGB")
    cw0 = int(RW * 1.15)
    s = max(cw0 / src.width, RH / src.height)
    pic = src.resize((int(src.width * s), int(src.height * s)), Image.LANCZOS)
    left0 = (pic.width - cw0) // 2
    pic = pic.crop((left0, 0, left0 + cw0, pic.height))
    pad = RH  # room above the photo, so the face can be pushed down
    canvas = _cover(src, cw0, pic.height + pad).filter(ImageFilter.GaussianBlur(40))
    canvas = Image.blend(canvas, Image.new("RGB", canvas.size, (8, 8, 12)), 0.45)
    canvas.paste(pic, (0, pad))
    fy = pad + face_y * pic.height
    rects = []
    for i in range(n):
        z = z0 + (z1 - z0) * (i / max(1, n - 1))
        cw, ch = RW / z, RH / z
        top = fy - at / RH * ch
        top = max(pad - ch * 0.30, min(top, canvas.height - ch))  # never more than 30% blurred band
        left = (canvas.width - cw) / 2
        rects.append((left, top, cw, ch))
    yield from _moving_views(canvas, rects)



def _photo_frames(img, n, move):
    """Ken Burns move (zoom in/out, drift left/right) over n frames."""
    z0, z1, fx, fy = move
    bw, bh = int(RW * 1.2), int(RH * 1.2)
    img = _enhance(img)
    if img.width / img.height > 0.9:  # landscape photo: show all of it on a blurred copy, not a thin middle strip
        big = Image.blend(_cover(img, bw, bh).filter(ImageFilter.GaussianBlur(40)), Image.new("RGB", (bw, bh), (8, 8, 12)), 0.4)
        s = min(bw * 1.0 / img.width, bh * 0.62 / img.height)
        fg = img.resize((int(img.width * s), int(img.height * s)), Image.LANCZOS)
        big.paste(fg, ((bw - fg.width) // 2, int(bh * 0.40) - fg.height // 2))  # centred a bit high, above the subtitles
    else:
        big = _cover(img, bw, bh)
    rects = []
    for i in range(n):
        z = z0 + (z1 - z0) * (i / max(1, n - 1))
        cw, ch = RW * 1.2 / z, RH * 1.2 / z
        rects.append(((big.width - cw) * fx, (big.height - ch) * fy, cw, ch))
    yield from _moving_views(big, rects)


def _view(img, left, top, w, h):
    """The (left, top, w, h) window of img scaled to the Reel. Sub-pixel position + bicubic: whole-pixel crops made
    slow zooms step and shake, and bilinear looked soft."""
    return img.resize((RW, RH), Image.BICUBIC, box=(left, top, left + w, top + h))


# ------------------------------------------------------------------ overlays
def _header_layer(post):
    layer = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x, y = PAD - 22, 150  # below the Reels top bar
    lg = _logo(96)
    if lg:
        d.ellipse([x - 4, y - 4, x + 100, y + 100], fill=WHITE)
        layer.alpha_composite(lg, (x, y))
    d.text((x + 120, y + 4), "HYPE ATLAS", font=_font("bold", 40), fill=WHITE, stroke_width=2, stroke_fill=(0, 0, 0))
    d.text((x + 122, y + 56), "VIRAL & TRENDING", font=_font("bold", 22), fill=YELLOW, stroke_width=2, stroke_fill=(0, 0, 0))
    # owner, 11-29: no category badge, Part pill, giveaway counter or big Stars pill on the Reel any more: they
    # covered the top third of the video and views fell; only small follow / Stars labels for the first 3 s
    return layer


def _subtitle_timeline(text, secs):
    """Word timings for the narration (estimated from word length + pauses), grouped in chunks of <= 3 words."""
    words = text.split()
    weights = [len(w) + 3 + (6 if w[-1] in ".,!?;:" else 0) for w in words]
    scale = secs / max(1, sum(weights))
    t, timed = VOICE_AT + 0.05, []
    for w, wt in zip(words, weights):
        timed.append((w, t, t + wt * scale))
        t += wt * scale
    chunks, cur = [], []
    for item in timed:
        cur.append(item)
        if len(cur) == 3 or item[0][-1] in ".,!?;:":
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    return chunks


def _draw_subtitle(frame, chunk, t, font):
    """Big centred subtitle, the word being spoken in yellow and slightly raised."""
    d = ImageDraw.Draw(frame)
    words = [w.upper() for w, _, _ in chunk]
    space = d.textlength(" ", font=font)
    widths = [d.textlength(w, font=font) for w in words]
    total = sum(widths) + space * (len(words) - 1)
    size = font.size
    while total > RW - 2 * PAD and size > 50:  # long words: shrink to fit
        size -= 6
        font = _font("bold", size)
        space = d.textlength(" ", font=font)
        widths = [d.textlength(w, font=font) for w in words]
        total = sum(widths) + space * (len(words) - 1)
    x = (RW - total) / 2
    for (_, a, b), w, ww in zip(chunk, words, widths):
        active = a <= t < b
        d.text((x, SUB_Y - size // 2 - (8 if active else 0)), w, font=font, fill=YELLOW if active else WHITE,
               stroke_width=7, stroke_fill=(0, 0, 0))
        x += ww + space


LABELS_UNTIL = 3.0  # owner, 11-29: the small follow and Stars labels only in the first 3 seconds, then a clean video


def _follow_label(post):
    """Small '+ Follow' pill at the top right, under the Reels top bar, for the first 3 seconds only."""
    layer = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f = _font("bold", 28)
    text = f"+ Follow for {FOLLOW_PROMISE}"
    w, h = int(d.textlength(text, font=f)) + 48, 58
    x, y = RW - PAD + 22 - w, 150 + 124
    d.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill=YELLOW + (240,), outline=(255, 255, 255, 230), width=2)
    d.text((x + 24, y + 13), text, font=f, fill=(15, 15, 20))
    return layer


def _stars_label(post):
    """Small '★ Send Stars' pill on the right side, mid-height, for the first 3 seconds only (owner, 11-29).
    The star is drawn: the font has no emoji."""
    import math
    layer = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f = _font("bold", 26)
    text = "Send Stars"
    w, h = int(d.textlength(text, font=f)) + 74, 54
    x, y = RW - 24 - w, 820  # right edge, beside the face, above the subtitles
    _paste_rounded(layer, _hgradient(w, h, [PINK, ORANGE]).convert("RGBA"), (x, y), h // 2)
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, outline=(255, 255, 255, 230), width=2)
    cx, cy, r = x + 28, y + h // 2, 15
    star = [(cx + (r if k % 2 == 0 else r * 0.45) * math.sin(k * math.pi / 5),
             cy - (r if k % 2 == 0 else r * 0.45) * math.cos(k * math.pi / 5)) for k in range(10)]
    d.polygon(star, fill=YELLOW, outline=(255, 255, 255))
    d.text((x + 52, y + 12), text, font=f, fill=WHITE)
    return layer


BANNER_LEN = 1.5  # 12-03: the end banner covered the last ~6 s of footage; now only the last 1.5 s, low and small


def _follow_banner():
    """Small 'Follow HYPE ATLAS' strip low on the screen (above Facebook's caption area), so the footage stays
    visible behind and above it."""
    layer = Image.new("RGBA", (RW, RH), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f1, f2 = _font("bold", 54), _font("medium", 30)
    t1, t2 = "FOLLOW HYPE ATLAS", f"for {FOLLOW_PROMISE}"
    w = int(max(d.textlength(t1, font=f1), d.textlength(t2, font=f2))) + 170
    x, y, h = (RW - w) // 2, 1095, 130
    d.rounded_rectangle([x, y, x + w, y + h], radius=34, fill=(8, 8, 12, 215), outline=YELLOW + (255,), width=3)
    lg = _logo(88)
    if lg:
        d.ellipse([x + 22, y + 19, x + 114, y + 111], fill=WHITE)
        layer.alpha_composite(lg, (x + 24, y + 21))
    d.text((x + 136, y + 18), t1, font=f1, fill=YELLOW)
    d.text((x + 138, y + 80), t2, font=f2, fill=(225, 225, 232))
    return layer


def _frames(post, scenes, exe, duration, chunks, follow_at):
    shade = Image.alpha_composite(_vfade(RW, RH, 0, 360, (0, 0, 0), a0=150, a1=0, power=1),
                                  _vfade(RW, RH, 880, RH, (6, 6, 10), a1=200, power=1.1))
    header = _header_layer(post)

    banner = _follow_banner()
    label = _follow_label(post) if config.ON_SCREEN_ASKS else None  # owner, 12-11: off
    stars = _stars_label(post) if config.STARS_ON and config.ON_SCREEN_ASKS else None
    sub_font = _font("bold", 86)
    bar = _hgradient(RW, 10, [PINK, ORANGE, YELLOW]).convert("RGBA")
    total = sum(n for _, _, n in scenes)

    def source():
        for k, (kind, item, n) in enumerate(scenes):
            if kind == "video":
                try:
                    yield from _video_frames(exe, item[0], item[1], n, item[2] if len(item) > 2 else None)
                    continue
                except Exception as e:
                    print(f"[reel] {e} -> using the photo instead")
                    item = post["_photo"]
            if kind == "face":
                yield from _face_frames(item[0], n, item[1], FACE_MOVES[k % len(FACE_MOVES)])
                continue
            yield from _photo_frames(item, n, MOVES[k % len(MOVES)])

    follow_at = max(follow_at, duration - BANNER_LEN)  # the subtitles (incl. the spoken follow line) run till then
    for i, base in enumerate(source()):
        t = i / FPS
        # clean hard cuts like a news channel (owner, 11-11: the white flash + zoom punch looked like a template)
        frame = base.convert("RGBA")
        frame.alpha_composite(shade)
        frame.alpha_composite(header)
        if label is not None and t < LABELS_UNTIL:  # small follow + Stars labels, fading out at 3 s (off since 12-11)
            fade = _ease(min(1.0, (LABELS_UNTIL - t) / 0.3))
            frame.alpha_composite(_with_alpha(label, fade))
            if stars is not None:
                frame.alpha_composite(_with_alpha(stars, fade))
        if t < follow_at:  # no headline on top (owner's choice): the footage stays clear, the subtitles tell the story
            for chunk in chunks:
                if chunk[0][1] <= t < chunk[-1][2] + 0.15:
                    _draw_subtitle(frame, chunk, t, sub_font)
                    break
        else:
            frame.alpha_composite(_with_alpha(banner, _ease((t - follow_at) / 0.3)))
        frame.alpha_composite(bar.crop((0, 0, max(1, int(RW * (t + 1 / FPS) / duration)), 10)), (0, 0))
        yield frame.convert("RGB").tobytes()
        if i + 1 >= total:
            break


def _music():
    tracks = glob.glob(os.path.join(MUSIC_DIR, "*.mp3")) + glob.glob(os.path.join(MUSIC_DIR, "*.m4a"))
    return random.choice(tracks) if tracks else None


# ------------------------------------------------------------------ cover photo
def _cover_text(post):
    """3-5 big words for the cover (AI 'cover' field), else the headline cut to fit; *word* = yellow."""
    text = str(post.get("cover") or "").strip() or post["headline"]
    text = re.sub(r"[^\x00-\u024f*'\-\s]", "", text).upper().split()
    return text[:6] if post.get("cover") else text[:14]  # the whole headline, never cut mid-sentence


def _pic_hash(img):
    """A tiny fingerprint of a picture (8x8 average hash): the same photo gives (almost) the same number."""
    small = img.convert("L").resize((8, 8), Image.BILINEAR)
    px = list(small.getdata())
    avg = sum(px) / len(px)
    return sum(1 << i for i, v in enumerate(px) if v > avg)


def _seen_cover(h, recent):
    return any(bin(h ^ int(r)).count("1") <= 10 for r in recent)


def make_cover(post, scenes, photo, path):
    """Owner, 12-11: the picture shown before the Reel plays (feed, profile grid, YouTube), made to stop the scroll:
    the Reel's most expressive face (judge's 'emotion' score), darker edges so the eye goes to the face, the
    Hype Atlas header, a brand bar and 3-6 suspense words low on the picture (key words in a yellow box), inside
    Instagram's 3:4 grid crop (y 240-1680). Returns the jpg path, or None (then each platform shows its own frame)."""
    try:
        pics = [(kind, item) for kind, item, _ in scenes if kind in ("face", "photo")]
        # owner, 12-19: a different picture on every cover (the same Elon photo was on 3 covers in a row): the most
        # striking face first, then the story's other photos, skipping any picture used on the last covers
        faces = sorted([it for k, it in pics if k == "face"],
                       key=lambda it: -(getattr(it[0], "info", {}).get("emotion", 0) or 0))
        order = [("face", it[0], it) for it in faces] + [("photo", it, it) for k, it in pics if k == "photo"]
        if photo is not None:
            order.append(("photo", photo, photo))
        recent = post.get("_recent_covers") or []
        fresh = []
        for kind, im, it in order:
            try:
                h = _pic_hash(im)
            except Exception:
                continue
            if not _seen_cover(h, recent) and all(h != x[3] for x in fresh):
                fresh.append((kind, im, it, h))
        if fresh:
            kind, im, it, h = fresh[0]
        elif order:  # every picture was on a recent cover: the best one anyway
            kind, im, it = order[0]
            h = _pic_hash(im)
            print("[reel] cover: every picture was used on a recent cover -> the best one anyway")
        else:
            return None
        post["_cover_hash"] = str(h)
        if kind == "face":
            base = next(_face_frames(it[0], 1, it[1], (1.06, 1.06)))
        else:
            base = next(_photo_frames(im, 1, (1.08, 1.08, 0.5, 0.35)))
        print(f"[reel] cover picture: {kind}" + (" (new, not on the last covers)" if fresh else ""))
        base = ImageEnhance.Brightness(base).enhance(1.04)
        img = base.convert("RGBA")
        # vignette: darker edges pull the eye to the face
        mask = Image.new("L", (RW // 8, RH // 8), 0)
        ImageDraw.Draw(mask).ellipse([-RW // 40, RH // 40, RW // 8 + RW // 40, RH // 8 - RH // 16], fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(14)).resize((RW, RH), Image.BICUBIC)
        dark = Image.new("RGBA", (RW, RH), (0, 0, 0, 150))
        dark.putalpha(Image.eval(mask, lambda v: int(150 * (255 - v) / 255)))
        img.alpha_composite(dark)
        img.alpha_composite(Image.alpha_composite(_vfade(RW, RH, 0, 330, (0, 0, 0), a0=150, a1=0, power=1),
                                                  _vfade(RW, RH, 1080, 1640, (6, 6, 10), a1=225, power=1.1)))
        img.alpha_composite(_header_layer(post))
        d = ImageDraw.Draw(img)
        words, size, on = [], 112, False
        for w in _cover_text(post):  # *a few words* = one highlighted run, even across lines
            start, end = w.startswith("*"), w.endswith("*") and len(w) > 1
            words.append((w.strip("*"), on or start))
            on = (on or start) and not end
        while True:  # biggest size that fits in at most 3 lines
            font = _font("bold", size)
            space = d.textlength(" ", font=font)
            lines, cur = [], []
            for w in words:
                trial = " ".join(x for x, _ in cur + [w])
                if cur and d.textlength(trial, font=font) + 40 > RW - 2 * PAD:
                    lines.append(cur)
                    cur = [w]
                else:
                    cur.append(w)
            lines.append(cur)
            if len(lines) <= 3 or size <= 70:
                break
            size -= 6
        lh = int(size * 1.18)
        y = 1640 - lh * len(lines)  # text ends at 1620: below the face, inside the 3:4 grid crop
        bar = _hgradient(180, 12, [PINK, ORANGE, YELLOW]).convert("RGBA")
        img.alpha_composite(bar, ((RW - 180) // 2, int(y - 44)))
        asc, desc = font.getmetrics()
        for line in lines:
            parts = [(w, hl) for w, hl in line if w]
            lw = sum(d.textlength(w, font=font) for w, _ in parts) + space * (len(parts) - 1)
            x = (RW - lw) / 2
            for w, hl in parts:
                ww = d.textlength(w, font=font)
                if hl:  # key word: black on a yellow box
                    d.rounded_rectangle([x - 14, y + asc * 0.10, x + ww + 14, y + asc + desc * 0.30], radius=14,
                                        fill=YELLOW)
                    d.text((x, y), w, font=font, fill=(10, 10, 14))
                else:
                    d.text((x, y), w, font=font, fill=WHITE, stroke_width=5, stroke_fill=(0, 0, 0))
                x += ww + space
            y += lh
        img.convert("RGB").save(path, "JPEG", quality=92)
        return path
    except Exception as e:
        print(f"[reel] cover failed (platforms show their own frame): {e}")
        return None


def make_reel(post, photo, path):
    """Renders the Reel to `path` (mp4). Returns the path, or None if rendering failed."""
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        voice = path.replace(".mp4", "-voice.mp3")
        text = _voice_text(post)
        vsecs = _audio_secs(exe, voice) if _tts(text, voice) else 0.0
        # 15s normally; up to 17s when the full story needs it, so the main point is always said clearly.
        # Life-story series (owner, 11-11): 25s, up to 30s
        reel_len, max_len = (LIFE_LEN, LIFE_MAX) if post.get("_life_part") else (REEL_LEN, MAX_LEN)
        fit15, fit17, tempo = reel_len - VOICE_AT - 0.5, max_len - VOICE_AT - 0.5, 1.1
        # 12-07: shorter versions are timed from the first recording (seconds per word), and only the final
        # text is recorded again - one voice call less per Reel, saving the free Cloudflare quota the backup
        # writer needs
        per_word, shortened = (vsecs / max(1, len(text.split()))), False
        for _ in range(3):
            parts = re.split(r"(?<=[.!?])\s+", text.strip())
            if not vsecs or vsecs <= fit15 * tempo:
                break
            follow = bool(parts) and parts[-1].lower().startswith("follow")
            if vsecs > fit17 * tempo and len(parts) > (4 if follow else 3):
                # too long for 17s: drop a story sentence, keep the hook, the twist, the question and the follow line
                parts.pop(len(parts) - (4 if follow else 3))
            elif follow and vsecs > fit17 * tempo:
                parts = parts[:-1]  # still too long: the follow banner on screen says it
            else:
                break  # 15-17s: everything stays, the follow line too (owner: more followers)
            text = " ".join(parts)
            post["scenes"] = [s for s in (post.get("scenes") or []) if isinstance(s, dict)
                              and str(s.get("line", "")).strip()[:25] in text]  # keep scenes in step with the voice
            print(f"[reel] voice {vsecs:.1f}s is too long -> shorter narration")
            vsecs, shortened = per_word * len(text.split()), True
        if shortened:
            vsecs = _audio_secs(exe, voice) if _tts(text, voice) else 0.0
        fit = fit15 if vsecs <= fit15 * tempo and not kinetic.ON else fit17  # kinetic: natural speed up to 17s
        if vsecs > fit:  # a little long: speak a touch faster (max 1.1x, still clear)
            fast = voice.replace(".mp3", "-fit.mp3")
            subprocess.run([exe, "-y", "-loglevel", "error", "-i", voice, "-filter:a",
                            f"atempo={min(tempo, vsecs / fit):.3f}", "-b:a", "160k", fast], check=True)
            os.replace(fast, voice)
            vsecs = _audio_secs(exe, voice)
        if vsecs:
            chunks = _subtitle_timeline(text, vsecs)
            gain = 1.25
            if kinetic.ON:
                try:
                    chunks, gain = kinetic.listen(exe, voice, chunks)
                except Exception as e:
                    print(f"[reel] could not time the voice ({e}) -> estimated word times")
            follow_at = next((c[0][1] for c in chunks if c[0][0].lower().startswith("follow")), vsecs - 1.5)
            # no spoken follow line: a little room after the last words for the follow strip (kinetic demo)
            tail = 1.7 if kinetic.ON and not any(c[0][0].lower().startswith("follow") for c in chunks) else 0.5
            duration = min(max_len, max(reel_len, vsecs + VOICE_AT + tail))  # 15s, at most 17s (life: 25-30s)
        else:
            chunks, duration = [], reel_len
            follow_at = duration - END_LEN
        words = [w for c in chunks for w in c]
        scenes = _planned_scenes(post, photo, words, duration)  # visuals that follow what the voice says
        if not scenes:
            count = max(3, min(int(MAX_SCENES * max_len / MAX_LEN), round(duration / SCENE)))
            plain, had = [], []
            for kd, it in _scenes(post, photo, count):  # no picture twice here either
                if not any(it is h for h in had) and not (kd == "photo" and it.info.get("backdrop")):
                    had.append(it)
                    plain.append((kd, it))
            if len(plain) < max(MIN_PICTURES, -(-duration // MAX_HOLD)):
                raise TooFewPictures(f"only {len(plain)} different pictures for this story")
            per = int(duration * FPS) // len(plain)
            scenes = [(k, it, per) for k, it in plain]
            scenes[-1] = (scenes[-1][0], scenes[-1][1], int(duration * FPS) - per * (len(plain) - 1))
        track = kinetic.music() if kinetic.ON else _music()
        plan = sfx = None
        if kinetic.ON and chunks:  # owner, 2027-01-01: the kinetic style; any problem -> the classic look
            try:
                plan = kinetic.Plan(post, scenes, duration, chunks, follow_at)
                sfx = plan.sound(path.replace(".mp4", "-sfx.wav"))
            except Exception as e:
                print(f"[reel] kinetic style failed ({e}) -> classic style")
                plan = sfx = None
        cmd = [exe, "-y", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{RW}x{RH}", "-r", str(FPS), "-i", "-"]
        if track:
            cmd += ["-stream_loop", "-1", "-i", track]
        else:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
        fades = f"afade=t=in:d=0.3,afade=t=out:st={duration - 1.2:.2f}:d=1.2"
        if vsecs:
            ms = int(VOICE_AT * 1000)
            if sfx:  # the approved demo's mix: voice + effects softly clipped together, quiet music, -14 LUFS
                mix = (f"[1:a]volume=0.2,{fades}[m];[2:a]aformat=channel_layouts=mono,aresample=44100,volume={gain:.3f},"
                       f"adelay={ms},apad[v];[3:a]apad[s];[v][s]amix=inputs=2:duration=longest:normalize=0,"
                       f"asoftclip=type=tanh,aformat=channel_layouts=stereo[f];"
                       f"[m][f]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[a]")
            else:
                mix = (f"[1:a]volume=0.22,{fades}[m];[2:a]adelay={ms}|{ms},volume=1.5[v];"
                       f"[m][v]amix=inputs=2:duration=first:normalize=0[a]")
            cmd += ["-i", voice, *(["-i", sfx] if sfx else []), "-filter_complex", mix, "-map", "0:v", "-map", "[a]"]
        else:
            cmd += ["-af", f"{fades},volume=0.8", "-map", "0:v", "-map", "1:a"]
        cmd += ["-t", f"{duration:.2f}",
                "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p",
                "-profile:v", "high", "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-movflags", "+faststart", path]
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

        def encode(frames):
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
            try:
                for buf in frames:
                    proc.stdin.write(buf)
            finally:
                proc.stdin.close()
                code = proc.wait()
            if code != 0:
                raise RuntimeError(f"ffmpeg exit code {code}")

        try:
            encode(plan.frames(exe) if plan else _frames(post, scenes, exe, duration, chunks, follow_at))
        except Exception as e:
            if plan is None:
                raise
            print(f"[reel] kinetic style failed ({type(e).__name__}: {e}, "
                  f"line {traceback.extract_tb(e.__traceback__)[-1].lineno}) -> classic style")
            plan = None
            encode(_frames(post, scenes, exe, duration, chunks, follow_at))
        if sfx and os.path.exists(sfx):
            os.remove(sfx)
        print(f"[reel] rendered {os.path.basename(path)}, {duration:.0f}s, {'kinetic, ' if plan else ''}{'voice + ' if vsecs else ''}"
              f"{'music: ' + os.path.basename(track) if track else 'no music'}")
        post["_cover"] = make_cover(post, scenes, photo, path.replace(".mp4", "-cover.jpg"))
        return path
    except Exception as e:
        print(f"[reel] failed: {e}")
        return None
