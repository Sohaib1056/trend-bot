"""Kinetic Reel style (owner, 2027-01-01: "future Reels should look like this demo").

Same story, voice, pictures and Hype Atlas colours as before; what changes is how the Reel moves:
  - the spoken words pop in one by one and build up into a big stacked line, the key words large and yellow
  - the person is cut out of the opening photo, with a big word or year standing behind them on the brand gradient
  - numbers count up; a 'fail' word turns the scene pink-orange; a gradient wipe joins some scenes; soft hits and whooshes
  - photos fill the whole 1080x1920 screen (no blurred bands)
Text stays above y=1330: Facebook covers the bottom of a Reel with the caption and buttons.
REEL_STYLE=classic brings the old look back, and any error here falls back to it by itself (reel.make_reel).
"""
import glob
import os
import re
import subprocess
import wave

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .poster import INK, ORANGE, PINK, WHITE, YELLOW, _enhance, _font, _vfade

ON = os.getenv("REEL_STYLE", "").strip().lower() != "classic"
RW, RH, FPS = 1080, 1920, 30
TEXT_TOP, TEXT_BOTTOM = 920, 1330
MAX_W = 960
FACE_AT = 540       # faces sit higher than in the classic style: the stacked words need more room
SMALL, BIG = 82, 190
MATTE_MODEL = "https://huggingface.co/Xenova/modnet/resolve/main/onnx/model_quantized.onnx"  # MODNet, Apache-2.0, 7 MB

STOP = set("a an the and or but so of to in on at by for from with into as is are was were be been it its his her their he she "
           "they we you i this that these those has have had will would could can may just then than now not no do does did "
           "what who how why when if about after before over up out one's your our my him them there here also still".split())
FAIL = re.compile(r"^(fail\w*|lost|loses?|losing|crash\w*|broke|bankrupt\w*|explod\w*|collaps\w*|cancel\w*|bann?ed|bans?|"
                  r"fired|sued|sues|drop\w*|plung\w*|wip\w*|reject\w*|blocked|worst|disaster)$", re.I)
UNIT = re.compile(r"^(million|billion|trillion|thousand|hundred|percent|%|dollars?|years?|days?|hours?|minutes?|miles?)$", re.I)
COUNT = re.compile(r"^(two|three|four|five|six|seven|eight|nine|ten|first|second|third|fourth|fifth|zero|never|nobody)$", re.I)
CARDS = {w: str(i) for i, w in enumerate("one two three four five six seven eight nine ten".split(), 1)}
ROAR = re.compile(r"^(orbit|lift-?off|blast\w*|explo\w*|launched|launches|ignit\w*)$", re.I)
MUSIC = "krasnoshchok-breaking-news-420075.mp3"  # the approved demo's track (owner, 2027-01-01: "exactly this sound")
VOICE_RMS = .1056    # how loud the demo's voice was: every voice engine is brought to it, so the hits sit the same
NUMBER = re.compile(r"^\$?\d[\d,]*(\.\d+)?(%|[KMBkmb])?$")


def _cl(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def _out(x):
    return 1 - (1 - _cl(x)) ** 4


def _io(x):
    x = _cl(x)
    return 4 * x ** 3 if x < .5 else 1 - (-2 * x + 2) ** 3 / 2


def _back(x):
    x = _cl(x) - 1
    return 1 + 3.2 * x ** 3 + 2.2 * x ** 2


def _mix(a, b, p):
    return a + (b - a) * p


def gradient(w=RW, h=RH):
    """Brand gradient, pink (top left) -> orange -> yellow (bottom right)."""
    small = Image.new("RGB", (27, 48))
    for y in range(48):
        for x in range(27):
            p = (x / 26 * .3 + y / 47 * .7)
            a, b, q = (PINK, ORANGE, p / .62) if p < .62 else (ORANGE, YELLOW, (p - .62) / .38)
            small.putpixel((x, y), tuple(int(_mix(m, n, q)) for m, n in zip(a, b)))
    return small.resize((w, h), Image.BICUBIC)


# ------------------------------------------------------------------ words
def _bare(w):
    return re.sub(r"^[^\w$]+|[^\w%]+$", "", w)


def _weight(w):
    """How much a word deserves to be the big yellow one (0 = never)."""
    b = _bare(w)
    if not b or b.lower() in STOP:
        return 0
    if NUMBER.match(b):
        return 9
    if FAIL.match(b):
        return 8
    if COUNT.match(b):
        return 6.5
    return min(len(b), 9) / 2 + (1.5 if b[0].isupper() else 0)


def _phrases(chunks):
    """The timed words cut into screens: a whole sentence when it is short (<= 9 words), else even parts that break at
    a comma or before a small word, never between a number and its unit and never leaving one word alone."""
    sentences, cur = [], []
    for item in (w for c in chunks for w in c):
        cur.append(item)
        if item[0][-1] in ".!?":
            sentences.append(cur)
            cur = []
    if cur:
        sentences.append(cur)
    out = []
    for s in sentences:
        while len(s) > 9:
            want = len(s) / -(-len(s) // 7)

            def cost(k):
                before, after = s[k - 1][0], s[k][0]
                c = abs(k - want)
                if before[-1] in ",;:":
                    c -= 2.5
                elif _bare(after).lower() in STOP and _bare(before).lower() not in STOP:
                    c -= 1
                if _bare(before).lower() in STOP:
                    c += 2
                if UNIT.match(_bare(after)) or (_bare(before)[:1].isupper() and _bare(after)[:1].isupper()):
                    c += 6
                return c
            k = min(range(3, len(s) - 2), key=cost)
            out.append(s[:k])
            s = s[k:]
        out.append(s)
    return out


def _lines(phrase, shown=None):
    """[(is_big, [words])]: one or two key groups on their own big line, the rest small around them."""
    score = [0 if _bare(w) == shown else _weight(w) for w, _, _ in phrase]  # `shown` already stands behind the person
    if score[-1]:
        score[-1] += 2  # the last word is usually the point of the sentence
    order = sorted(range(len(phrase)), key=lambda i: (-score[i], -i))
    keys = {i for i in order[:2 if len(phrase) >= 5 else 1] if score[i] >= 2}
    for i in sorted(keys):  # "1.6 billion dollar": the number keeps its unit
        while NUMBER.match(_bare(phrase[i][0])) and i + 1 < len(phrase) and UNIT.match(_bare(phrase[i + 1][0])):
            keys.add(i + 1)
            i += 1
            if not UNIT.match(_bare(phrase[i][0])) or i + 1 >= len(phrase) or not UNIT.match(_bare(phrase[i + 1][0])):
                break
            keys.add(i + 1)
            break
    for i in range(len(phrase) - 1):  # a name stays together: "ELON MUSK", never "Elon" small and "MUSK" big
        m, n = _bare(phrase[i][0]), _bare(phrase[i + 1][0])
        if (m[:1].isupper() and n[:1].isupper() and m.lower() not in STOP and n.lower() not in STOP
                and phrase[i][0][-1] not in ",;:." and (i in keys) != (i + 1 in keys)):
            if len(m) + len(n) <= 12:
                keys |= {i, i + 1}
    lines = []
    for i, item in enumerate(phrase):
        big = i in keys
        if lines and lines[-1][0] == big:
            text = " ".join(x[0] for x in lines[-1][1]) + " " + item[0]
            if len(text) <= (12 if big else 20):
                lines[-1][1].append(item)
                continue
        lines.append((big, [item]))
    return lines


class _Word:
    """One word on screen: drawn once, then popped in."""

    def __init__(self, text, size, color, x, y, t, big):
        self.t, self.big, self.size, self.color = t, big, size, color
        self.cx, self.cy = x, y
        self.count = None
        m = re.match(r"^(\$?)(\d[\d,]*)(\.\d+)?(.*)$", text)
        if big and m and (m[1] or m[3] or float(m[2].replace(",", "")) > 3):
            value = float(m[2].replace(",", "") + (m[3] or ""))
            if not (m[1] == "" and not m[3] and "," not in m[2] and 1900 <= value <= 2100):  # a year does not count up
                self.count = (m[1], value, len(m[3]) - 1 if m[3] else 0, "," in m[2], m[4])
        self.text = text
        self.pic = self._draw(text)
        self.half = self.pic.width / 2, self.pic.height / 2

    def _draw(self, text):
        f = _font("bold", self.size)
        x0, y0, x1, y1 = f.getbbox(text)
        pad = 34
        im = Image.new("RGBA", (x1 - x0 + 2 * pad, y1 - y0 + 2 * pad), (0, 0, 0, 0))
        at = (pad - x0, pad - y0)
        ImageDraw.Draw(im).text((at[0], at[1] + 5), text, font=f, fill=(0, 0, 0, 215), stroke_width=3, stroke_fill=(0, 0, 0, 215))
        im = im.filter(ImageFilter.GaussianBlur(9))
        ImageDraw.Draw(im).text(at, text, font=f, fill=self.color + (255,))
        return im

    def paint(self, frame, t):
        p = (t - self.t + .05) / .24
        if p <= 0:
            return
        pic = self.pic
        if self.count and p < 2.4:
            sign, value, dec, comma, tail = self.count
            v = value * _out(p / 2.4)
            pic = self._draw(f"{sign}{v:{',' if comma else ''}.{dec}f}{tail}")
        dy = 0.0
        if p < 1:
            s = _mix(1.9, 1, _out(p)) if self.big else _mix(.72, 1, _back(p))
            dy = 0 if self.big else _mix(60, 0, _out(p))
            pic = pic.resize((max(1, int(pic.width * s)), max(1, int(pic.height * s))), Image.BILINEAR)
            a = _cl(p * 2.5)
            if self.big and p < .6:
                pic = pic.filter(ImageFilter.GaussianBlur((1 - _out(p)) * 12))
            if a < 1:
                pic.putalpha(pic.getchannel("A").point(lambda v: int(v * a)))
        frame.paste(pic, (int(self.cx - pic.width / 2), int(self.cy - pic.height / 2 + dy)), pic)


def _layout(phrase, shown=None):
    """Places a phrase's words as a centred stack between TEXT_TOP and TEXT_BOTTOM."""
    rows = []
    for big, items in _lines(phrase, shown):
        texts = [(_bare(w) + ("!" if w.endswith("!") else "?" if w.endswith("?") else "")).upper() if big else w.rstrip(".,;:")
                 for w, _, _ in items]
        size = BIG if big else SMALL
        width = _font("bold", size).getlength(" ".join(texts))
        size = int(size * min(1, MAX_W / max(1, width)))
        rows.append([big, items, texts, size])
    room, gap = TEXT_BOTTOM - TEXT_TOP, .98
    total = sum(r[3] * gap for r in rows)
    shrink = min(1, room / total)
    y = TEXT_TOP + (room - total * shrink) * .8  # low: clear of the chin
    words, yellow = [], True
    for big, items, texts, size in rows:
        size = max(40, int(size * shrink))
        f = _font("bold", size)
        x = (RW - f.getlength(" ".join(texts))) / 2
        for (_, a, _b), text in zip(items, texts):
            w = f.getlength(text)
            words.append(_Word(text, size, (YELLOW if yellow else WHITE) if big else WHITE, x + w / 2, y + size * gap / 2, a, big))
            x += w + f.getlength(" ")
        if big:
            yellow = not yellow  # the second key line is white, like the demo
        y += size * gap
    return words


# ------------------------------------------------------------------ cut-out person
_MATTE = {"session": None}


def _matte(img):
    """Soft mask (L) of the person in img, or None when it does not look like one clean person."""
    import numpy as np
    if _MATTE["session"] is None:
        import onnxruntime as ort
        import requests
        cache = os.path.join(os.path.expanduser("~"), ".cache", "matte")
        os.makedirs(cache, exist_ok=True)
        target = os.path.join(cache, "modnet-q.onnx")
        if not os.path.exists(target):
            r = requests.get(MATTE_MODEL, timeout=120)
            r.raise_for_status()
            with open(target + ".part", "wb") as f:
                f.write(r.content)
            os.replace(target + ".part", target)
        _MATTE["session"] = ort.InferenceSession(target, providers=["CPUExecutionProvider"])
    sess = _MATTE["session"]
    s = 512 / min(img.size)
    w, h = (max(32, int(round(v * s / 32)) * 32) for v in img.size)
    x = np.asarray(img.convert("RGB").resize((w, h), Image.BICUBIC), dtype=np.float32) / 127.5 - 1
    a = sess.run(None, {sess.get_inputs()[0].name: x.transpose(2, 0, 1)[None]})[0][0, 0]
    solid = a > .5
    if not .10 < solid.mean() < .85 or ((a > .15) & (a < .85)).mean() > .12:
        print("[kinetic] no clean cut-out of this photo -> plain photo")
        return None, 0
    rows = np.nonzero(solid.mean(axis=1) > .04)[0]
    return Image.fromarray((a * 255).clip(0, 255).astype("uint8")).resize(img.size, Image.BICUBIC), rows[0] / h


def _behind_word(post, phrase):
    """The big word behind the person: a year or number said in the first line, else their last name."""
    for w, _, _ in phrase:
        b = _bare(w)
        if NUMBER.match(b) and 2 <= len(b) <= 5:
            return b
    name = re.sub(r"\(.*?\)", "", str(post.get("wiki_title") or "")).split()
    return name[-1].upper() if name and len(name[-1]) <= 9 else None


def _hero_frames(post, img, n, phrase):
    """Opening: the full photo, then the background opens into the brand gradient with a big word behind the person.
    Returns (word, generator), or None when the photo does not suit it."""
    word = _behind_word(post, phrase)
    if not word or n < FPS:
        return None
    src = _enhance(img).convert("RGB")
    mask, head = _matte(src)
    if mask is None or head < .025:  # the head touches the top edge: a cut-out would look chopped
        return None
    s = max(RW * 1.04 / src.width, RH * 1.02 / src.height)
    size = int(src.width * s), int(src.height * s)
    pic, mask = src.resize(size, Image.LANCZOS), mask.resize(size, Image.BICUBIC)
    left = (size[0] - RW) // 2
    shift = int(_cl(410 - head * size[1], -(size[1] - RH), 520))
    pic, mask = pic.crop((left, 0, left + RW, size[1])), mask.crop((left, 0, left + RW, size[1]))
    grad = gradient()
    f = _font("bold", 430)
    f = _font("bold", int(430 * min(1, 1020 / f.getlength(word))))
    x0, y0, x1, y1 = f.getbbox(word)
    top = 285 + max(0, (300 - (y1 - y0)) // 2)

    def frames():
        for i in range(n):
            t = i / FPS
            p = _io((t - .22) / .45)
            dy = int(round(shift * p))
            z = 1 + .05 * i / max(1, n - 1)
            if p <= 0:
                out = pic.crop((0, 0, RW, RH))
            else:
                bg = grad.copy()
                q = (t - .34) / .35
                if q > 0:
                    ImageDraw.Draw(bg).text(((RW - x1 - x0) / 2, top - y0 + _mix(240, 0, _out(q))), word, font=f, fill=INK)
                layer = Image.new("RGB", (RW, RH), (8, 8, 12))
                layer.paste(pic, (0, dy))
                m = Image.new("L", (RW, RH), 0)
                m.paste(mask, (0, dy))
                if p < 1:  # the old background closes in a circle around the face
                    hole = Image.new("L", (RW // 4, RH // 4), 0)
                    r = (1 - p) * 300
                    ImageDraw.Draw(hole).ellipse([135 - r, 150 - r, 135 + r, 150 + r], fill=255)
                    edge = Image.new("L", (RW, RH), 0)
                    edge.paste(255, (0, max(0, dy), RW, min(RH, dy + pic.height)))
                    m = ImageChops.lighter(m, ImageChops.multiply(hole.resize((RW, RH), Image.BILINEAR), edge))
                out = Image.composite(layer, bg, m)
            w, h = RW / z, RH / z
            yield out.resize((RW, RH), Image.BICUBIC, box=((RW - w) / 2, (RH - h) * .4, (RW + w) / 2, (RH - h) * .4 + h))
    return word, frames()


def _full_photo(img, n, k):
    """A photo that fills the whole screen; a wide one is panned across its subject (the nearest thing in the picture)."""
    from . import reel
    img = _enhance(img).convert("RGB")
    bh = int(RH * 1.12) + 4
    bw = int(RW * 1.12) + 4
    s = max(bh / img.height, bw / img.width)
    pic = img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)
    focus = .5
    if pic.width > RW * 1.3:
        small = pic.resize((518, max(14, int(518 * pic.height / pic.width))), Image.BILINEAR)
        dep = reel._depth_map(small)
        if dep is not None:
            col = (dep[: int(dep.shape[0] * .8)] ** 3).mean(axis=0)
            col = col - col.min() * .9
            focus = float((col * range(len(col))).sum() / max(1e-6, col.sum()) / len(col))
    way = 1 if k % 2 else -1
    spare = max(0.0, pic.width - RW * 1.12)
    sweep = min(spare * .5, RW * .28)
    mid = _cl(focus * pic.width - RW * .56, sweep / 2, max(sweep / 2, spare - sweep / 2))
    rects = []
    for i in range(n):
        p = i / max(1, n - 1)
        z = _mix(1, 1.10, p if k % 3 else 1 - p)
        w, h = RW * 1.12 / z, RH * 1.12 / z
        x = mid + way * sweep * (p - .5) + (RW * 1.12 - w) / 2
        rects.append((_cl(x, 0, pic.width - w), (pic.height - h) * .4, w, h))
    yield from reel._moving_views(pic, rects)


# ------------------------------------------------------------------ the Reel
def music():
    """The demo's track every time; REEL_MUSIC=random picks any track again."""
    from . import reel
    hit = glob.glob(os.path.join(reel.MUSIC_DIR, MUSIC))
    return hit[0] if hit and os.getenv("REEL_MUSIC", "").strip().lower() != "random" else reel._music()


def listen(exe, voice, chunks):
    """(chunks, gain): word times moved onto the real pauses between the spoken sentences, so words and hits land with
    the voice (they were only estimated from word length), and the gain that brings this voice to the demo's level."""
    import numpy as np
    from . import reel
    sr = 16000
    raw = subprocess.run([exe, "-loglevel", "error", "-i", voice, "-f", "f32le", "-ac", "1", "-ar", str(sr), "-"],
                         capture_output=True, check=True).stdout
    a = np.frombuffer(raw, np.float32)
    hop = sr // 100
    lev = np.sqrt((a[: len(a) // hop * hop].reshape(-1, hop) ** 2).mean(1))
    loud = lev > max(.004, lev.max() * .04)
    if not loud.any():
        return chunks, 1.0
    gain = float(np.clip(VOICE_RMS / np.sqrt((lev[loud] ** 2).mean()), .4, 4))
    on = np.nonzero(loud)[0].tolist()  # plain numbers: numpy ones confuse the drawing code
    first, last = on[0] / 100, (on[-1] + 1) / 100
    gaps = [(on[i] / 100 + .01, on[i + 1] / 100) for i in range(len(on) - 1) if on[i + 1] - on[i] > 7]
    sents, cur = [], []
    for w in (w for c in chunks for w in c):
        cur.append(w)
        if w[0][-1] in ".!?":
            sents.append(cur)
            cur = []
    if cur:
        sents.append(cur)
    at = reel.VOICE_AT
    def spoken(w):  # digits take longer to say than to write: "2008", "1.6", "$20,000"
        return len(w) + 3 + 3.5 * sum(ch.isdigit() for ch in w) + (6 if "$" in w else 0) + (6 if w[-1] in ".,!?;:" else 0)
    size = [sum(spoken(w[0]) for w in s) for s in sents]
    want = [first + (last - first) * sum(size[: i + 1]) / sum(size) for i in range(len(sents) - 1)]
    if len(gaps) < len(want):
        return chunks, gain
    # the best pause for every sentence end, in order: near the estimate, and long pauses first
    INF = 1e9
    best = [[INF] * len(gaps) for _ in want]
    back = [[-1] * len(gaps) for _ in want]
    for i, t in enumerate(want):
        for j, (g0, g1) in enumerate(gaps):
            c = abs(g0 - t) - 2.5 * min(g1 - g0, .5)
            if i == 0:
                best[i][j] = c
            else:
                p = min(range(j), key=lambda q: best[i - 1][q], default=None)
                if p is not None and best[i - 1][p] < INF:
                    best[i][j], back[i][j] = best[i - 1][p] + c, p
    picks = []
    if want:
        j = min(range(len(gaps)), key=lambda q: best[-1][q])
        for i in range(len(want) - 1, -1, -1):
            picks.append(gaps[j])
            j = back[i][j]
        picks.reverse()
    starts, ends = [first] + [g[1] for g in picks], [g[0] for g in picks] + [last]
    moved = {}
    for s, a0, b0 in zip(sents, starts, ends):
        k, t = (b0 - a0) / sum(spoken(w[0]) for w in s), at + a0
        for w in s:
            moved[id(w)] = (w[0], t, t + spoken(w[0]) * k)
            t += spoken(w[0]) * k
    return [[moved[id(w)] for w in c] for c in chunks], gain


class _Card:
    """A full-colour card for a counted word said alone ("One. Two. Three."): huge digit, crossed out when the line
    before was about failing, with a falling rocket in rocket stories."""

    def __init__(self, k, word, a, b, crossed, rocket):
        self.a, self.b, self.k, self.crossed = a, b, k, crossed
        self.bg = (PINK, ORANGE, YELLOW)[k % 3]
        fg = INK if self.bg == YELLOW else WHITE
        self.cross = PINK if self.bg == YELLOW else INK
        f = _font("bold", 1180)
        x0, y0, x1, y1 = f.getbbox(CARDS[word])
        self.digit = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        ImageDraw.Draw(self.digit).text((-x0, -y0), CARDS[word], font=f, fill=fg + (255,))
        self.word = word.upper()
        self.fg, self.font = fg, _font("bold", 190)
        self.rocket = None
        if rocket:
            body = PINK if self.bg == YELLOW else YELLOW
            im = Image.new("RGBA", (1000, 1000), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.polygon([(425, 820), (380, 900), (425, 900)], fill=INK), d.polygon([(575, 820), (620, 900), (575, 900)], fill=INK)
            d.ellipse([425, 90, 575, 590], fill=body), d.rectangle([425, 340, 575, 860], fill=body)
            d.rectangle([425, 440, 575, 500], fill=INK), d.polygon([(460, 862), (540, 862), (555, 920), (445, 920)], fill=INK)
            self.rocket = im

    def paint(self, t):
        import math
        u = t - self.a
        f = u / max(.01, self.b - self.a)
        im = Image.new("RGB", (RW, RH), self.bg)
        shake = math.exp(-u * 9) * 26
        z = _mix(1.5, 1, _out(u / .2))
        dg = self.digit if z < 1.005 else self.digit.resize((int(self.digit.width * z), int(self.digit.height * z)), Image.BILINEAR)
        im.paste(dg, (int(RW / 2 - dg.width / 2 + math.sin(u * 90) * shake), int(690 - dg.height / 2 + math.cos(u * 77) * shake)), dg)
        side = -1 if self.k % 2 else 1
        if self.rocket:
            r = self.rocket.rotate(-_mix(8, 150, f) * side, resample=Image.BICUBIC)
            im.paste(r, (int(40 + 330 * f * f * side), int(_mix(170, 900, f * f))), r)
        if self.crossed:
            d = ImageDraw.Draw(im)
            for j, (x0, x1) in enumerate(((200, 880), (880, 200))):
                p = _out((f - .36 - j * .14) / .2)
                if p > 0:
                    d.line([(x0, 350), (_mix(x0, x1, p), _mix(350, 1030, p))], fill=self.cross, width=80)
        _w = self.font.getlength(self.word)
        ImageDraw.Draw(im).text((RW / 2 - _w / 2, 1100 + _mix(50, 0, _out(u / .2))), self.word, font=self.font, fill=self.fg)
        return im


class Plan:
    """Everything decided before rendering: word screens, wipes, tinted scenes and the sound hits."""

    def __init__(self, post, scenes, duration, chunks, follow_at):
        from . import reel
        self.post, self.scenes, self.duration, self.chunks = post, scenes, duration, chunks
        self.phrases = _phrases(chunks)
        last = self.phrases[-1]
        # the follow strip replaces the spoken follow line; without one it waits until the last words are read
        self.follow_at = last[0][1] if last[0][0].lower().startswith("follow") else min(last[-1][2] + .15, duration - .6)
        self.hero = None
        if scenes[0][0] == "face":
            try:
                self.hero = _hero_frames(post, scenes[0][1][0], scenes[0][2], self.phrases[0])
            except Exception as e:
                print(f"[kinetic] cut-out failed ({e}) -> plain photo")
        alone = [_bare(p[0][0]).lower() if len(p) == 1 else "" for p in self.phrases]
        run = [w in CARDS and (alone[k - 1: k] + alone[k + 1: k + 2] != [""] * len(alone[k - 1: k] + alone[k + 1: k + 2]))
               for k, w in enumerate(alone)]
        said = " ".join(w[0] for c in chunks for w in c)
        self.cards, self.card_at = [], set()
        for k, ok in enumerate(run):
            if ok:
                j = next((q for q in range(k, -1, -1) if not run[q]), None)
                crossed = j is not None and any(FAIL.match(_bare(w)) for w, _, _ in self.phrases[j])
                end = self.phrases[k + 1][0][1] - .07 if k + 1 < len(run) else duration
                self.cards.append(_Card(len(self.cards), alone[k], self.phrases[k][0][1] - .07, end, crossed,
                                        bool(re.search(r"\brockets?\b", said, re.I))))
                self.card_at.add(k)
        self.screens = []
        for k, ph in enumerate(self.phrases):
            end = self.phrases[k + 1][0][1] - .05 if k + 1 < len(self.phrases) else self.follow_at
            self.screens.append((ph[0][1] - .05, min(end, self.follow_at), _layout(ph, self.hero[0] if self.hero and k == 0 else None)))
        cuts, f = [], 0
        for _, _, n in scenes:
            cuts.append((f / FPS, (f + n) / FPS))
            f += n
        self.cuts = cuts
        self.wipes = [a for k, (a, _) in enumerate(cuts) if k and k % 2 == 1][:4]
        self.tints = []
        for w, a, _ in (x for c in chunks for x in c):
            if FAIL.match(_bare(w)) and len(self.tints) < 2:
                end = next((e for s, e in cuts if s <= a < e), None)
                if end and a >= cuts[0][1] and not any(s <= a < e for s, e in self.tints):
                    self.tints.append((a, end))

    def _sounds(self):
        """(whooshes, [(time, strength)] hits, roar or None), the way the approved demo does it: a whoosh on every new
        line or scene, a strong hit on every count card, hits on the hook's last key word, on big numbers and on a '!'
        word, and an engine roar under a launch."""
        whoosh, hits, roar = [], [], None
        for t in sorted([p[0][1] - .04 for p in self.phrases[1:]] + [c[0] for c in self.cuts[1:]]):
            if t < self.duration - .4 and (not whoosh or t - whoosh[-1] > .35):
                whoosh.append(t)
        last = 0.0
        for k, (ph, (_, _, words)) in enumerate(zip(self.phrases, self.screens)):
            if ph[0][1] >= self.follow_at:
                break
            if k in self.card_at:
                hits.append((ph[0][1], .6))
                last = ph[0][1]
                continue
            big = [w for w in words if w.big]
            for w in big:
                n = .7 if w.text.endswith("!") else .5 if w.count else .5 if w is big[-1] and (k == 0 or w.t - last > 4) else 0
                if n:
                    hits.append((w.t, n))
                    last = w.t
            if roar is None and any(ROAR.match(_bare(w)) for w, _, _ in ph):
                roar = ph[0][1] - .1
        return whoosh, hits, roar

    def sound(self, path):
        """The demo's sound effects (made here, no licence needed), same shapes and strength."""
        import numpy as np
        sr = 44100
        o = np.zeros(int(self.duration * sr) + sr, np.float32)
        rng = np.random.default_rng(7)

        def put(at, s):
            k = max(0, int(at * sr))
            s = s[: max(0, len(o) - k)]
            o[k:k + len(s)] += s

        def lowpass(x, c):
            y, out = 0.0, np.empty(len(x), np.float32)
            for i, (v, q) in enumerate(zip(x.tolist(), c.tolist())):
                y += q * (v - y)
                out[i] = y
            return out
        whoosh, hits, roar = self._sounds()
        p = np.arange(int(.4 * sr)) / sr / .4
        bell = np.sin(np.pi * p) ** 2
        for t in whoosh:
            put(t - .22, .39 * lowpass(rng.uniform(-1, 1, len(p)), .03 + .3 * bell) * bell)
        x = np.arange(int(.7 * sr)) / sr
        boom = np.sin(2 * np.pi * (48 * x + 9 * (1 - np.exp(-x * 18)))) * np.exp(-x * 7)
        for t, g in hits:
            put(t, g * boom)
        if roar is not None:
            x = np.arange(int(2.6 * sr)) / sr
            put(roar, .55 * lowpass(rng.uniform(-1, 1, len(x)), np.full(len(x), .06)) * np.minimum(1, x * 4) * np.exp(-x * .9))
        print(f"[kinetic] sound: {len(whoosh)} whooshes, {len(hits)} hits{', launch roar' if roar is not None else ''}")
        with wave.open(path, "wb") as f:
            f.setnchannels(1), f.setsampwidth(2), f.setframerate(sr)
            f.writeframes((np.clip(o, -1, 1) * 32000).astype("<i2").tobytes())
        return path

    def _source(self, exe):
        from . import reel
        for k, (kind, item, n) in enumerate(self.scenes):
            if kind == "video":
                try:
                    yield from reel._video_frames(exe, item[0], item[1], n, item[2] if len(item) > 2 else None)
                    continue
                except Exception as e:
                    print(f"[kinetic] {e} -> using the photo instead")
                    item = self.post["_photo"]
            if kind == "face":
                if k == 0 and self.hero:
                    print(f"[kinetic] opening: cut-out person in front of {self.hero[0]}")
                    yield from self.hero[1]
                else:
                    yield from reel._face_frames(item[0], n, item[1], reel.FACE_MOVES[k % len(reel.FACE_MOVES)], FACE_AT)
                continue
            yield from _full_photo(item, n, k)

    def frames(self, exe):
        from . import reel
        shade = Image.alpha_composite(_vfade(RW, RH, 0, 330, (0, 0, 0), a0=120, a1=0, power=1),
                                      _vfade(RW, RH, 700, 1500, (8, 8, 12), a1=205, power=1.0))
        ImageDraw.Draw(shade).rectangle([0, 1500, RW, RH], fill=(8, 8, 12, 205))
        header = reel._header_layer(self.post)
        top = Image.alpha_composite(shade, header)
        banner = reel._follow_banner()
        bar = reel._hgradient(RW, 10, [PINK, ORANGE, YELLOW]).convert("RGB")
        grad = gradient()
        band = Image.new("RGBA", (RW + 500, 560), (0, 0, 0, 0))
        band.paste(grad.resize((RW + 500, 560)), (0, 0))
        band = band.rotate(9, expand=True, resample=Image.BICUBIC)
        total = sum(n for _, _, n in self.scenes)
        for i, base in enumerate(self._source(exe)):
            t = i / FPS
            frame = base.convert("RGB")
            for a, b in self.tints:
                if a <= t < b:
                    frame = Image.blend(frame, ImageChops.multiply(frame, grad), .9 * _out((t - a) / .3))
            card = next((c for c in self.cards if c.a <= t < c.b), None)
            if card:
                frame = card.paint(t)
            frame.paste(header if card else top, (0, 0), header if card else top)
            if card:
                pass
            elif t < self.follow_at:
                for a, b, words in self.screens:
                    if a <= t < b:
                        for w in words:
                            w.paint(frame, t)
                        break
            else:
                q = (t - self.follow_at) / .35
                b = reel._with_alpha(banner, _cl(q * 2))
                frame.paste(b, (0, int(_mix(120, 0, _back(q)))), b)
            for c in self.wipes:
                d = (t - c) / .17
                if abs(d) < 1:
                    frame.paste(band, (-250, int(RH / 2 - band.height / 2 - d * (RH / 2 + band.height / 2))), band)
            frame.paste(bar.crop((0, 0, max(1, int(RW * (t + 1 / FPS) / self.duration)), 10)), (0, 0))
            yield frame.tobytes()
            if i + 1 >= total:
                break
