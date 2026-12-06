"""Learn from the page's own results and keep the conversation going.

update_stats  - fetch views / reactions / comments / shares for recent posts
summary       - what is working (category, time slot, format) -> fed into the AI prompt
reply_comments- short friendly replies to new comments (AUTO_REPLY: off | preview | on)
first_comment - the page posts a question under its own new post
"""
import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import requests

from . import ai, config

REPORT_FILE = os.path.join(config.BASE_DIR, "state", "report.md")
VIEW_METRICS = ("post_media_view", "post_impressions_unique", "post_impressions")


def _get(path, **params):
    params["access_token"] = config.FB_PAGE_TOKEN
    r = requests.get(f"https://graph.facebook.com/{config.GRAPH_VERSION}/{path}", params=params, timeout=30)
    data = r.json()
    if r.status_code != 200 or "error" in data:
        raise RuntimeError(str(data.get("error", data))[:200])
    return data


def _post(path, **data):
    data["access_token"] = config.FB_PAGE_TOKEN
    r = requests.post(f"https://graph.facebook.com/{config.GRAPH_VERSION}/{path}", data=data, timeout=30)
    out = r.json()
    if r.status_code != 200 or "error" in out:
        raise RuntimeError(str(out.get("error", out))[:200])
    return out


def _views(obj_id, is_reel):
    if is_reel:  # one metric per call: an unknown metric name fails the whole request
        for metric in ("fb_reels_total_plays", "blue_reels_play_count", "post_impressions_unique", "total_video_views"):
            try:
                data = _get(f"{obj_id}/video_insights", metric=metric)
                if data.get("data"):
                    return int(data["data"][0]["values"][0]["value"] or 0)
            except Exception as e:
                print(f"[insights] reel {obj_id} {metric}: {e}")
        return 0
    for metric in VIEW_METRICS:
        try:
            data = _get(f"{obj_id}/insights", metric=metric)
            if data.get("data"):
                return int(data["data"][0]["values"][0]["value"] or 0)
        except Exception:
            continue
    return 0


def _count(obj_id, edge):
    """Total on an edge (reactions / likes)."""
    d = _get(obj_id, fields=f"{edge}.summary(total_count).limit(0)")
    return d.get(edge, {}).get("summary", {}).get("total_count", 0)


def _people_comments(obj_id):
    """Comments by real people (the page's own first comment and replies don't count)."""
    data = _get(f"{obj_id}/comments", fields="from", filter="stream", limit=100).get("data", [])
    return sum(1 for c in data if (c.get("from") or {}).get("id") != config.FB_PAGE_ID)


def _age_hours(rec):
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(rec["time"])).total_seconds() / 3600
    except Exception:
        return 1e9


def score(st):
    """One engagement number led by real reach (views). Shares are capped: the page owner shares every post
    to a few groups by hand, which would otherwise make any post look like a hit."""
    return (st.get("views", 0) / 5 + 2 * st.get("reactions", 0) + 3 * st.get("comments", 0)
            + 3 * min(st.get("shares", 0), 2))


def update_stats(state, max_posts=25):
    """Refresh stats for live posts from the last 7 days (each at most every 3 hours)."""
    if not (config.FB_PAGE_ID and config.FB_PAGE_TOKEN):
        return
    done = 0
    for rec in reversed(state["posted"]):
        oid = rec.get("facebook")
        if rec.get("dry_run") or not oid or _age_hours(rec) > 24 * 7 or done >= max_posts:
            continue
        last = rec.get("stats", {}).get("checked")
        if "reactions" not in rec.get("stats", {}):  # last check failed -> retry now
            last = None
        if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last)) < timedelta(hours=3):
            continue
        is_reel = rec.get("format") == "reel"
        st = {"views": _views(oid, is_reel)}
        for name, fn in (("reactions", lambda: _count(oid, "reactions")),
                         ("comments", lambda: _people_comments(oid)),
                         ("shares", lambda: 0 if is_reel else _get(oid, fields="shares").get("shares", {}).get("count", 0))):
            try:
                st[name] = fn()
            except Exception as e:
                if name == "reactions":  # videos may only expose likes
                    try:
                        st[name] = _count(oid, "likes")
                        continue
                    except Exception:
                        pass
                print(f"[insights] {rec['key']} {name}: {e}")
        if is_reel:  # 12-06: how long people watch (do they leave in the first seconds?)
            try:
                d = _get(f"{oid}/video_insights", metric="post_video_avg_time_watched").get("data")
                if d:
                    st["watch_s"] = round(int(d[0]["values"][0]["value"] or 0) / 1000, 1)
            except Exception as e:
                print(f"[insights] {rec['key']} watch time: {e}")
        st["checked"] = datetime.now(timezone.utc).isoformat(timespec="minutes")
        st["score"] = round(score(st), 1)
        rec["stats"] = st
        done += 1
    if done:
        print(f"[insights] refreshed stats for {done} post(s)")


def _ig_stats(media_id):
    """Instagram numbers of one post: likes, comments, and (when the token allows) views, reach, shares, saves."""
    st = {}
    d = _get(media_id, fields="like_count,comments_count")
    st["likes"], st["comments"] = d.get("like_count", 0), d.get("comments_count", 0)
    for metric in ("views", "reach", "shares", "saved"):  # one per call: an unknown metric fails the request
        try:
            data = _get(f"{media_id}/insights", metric=metric).get("data")
            if data:
                st[metric] = int(data[0]["values"][0]["value"] or 0)
        except Exception:
            continue
    return st


def _yt_views():
    """{video id: views} of the channel's latest Shorts, from the public feed (no extra key or scope needed)."""
    import re
    r = requests.get("https://www.youtube.com/feeds/videos.xml", params={"channel_id": config.YT_CHANNEL_ID}, timeout=30)
    r.raise_for_status()
    out = {}
    for e in re.findall(r"<entry>(.*?)</entry>", r.text, re.S):
        vid, views = re.search(r"<yt:videoId>(.*?)</yt:videoId>", e), re.search(r'views="(\d+)"', e)
        if vid and views:
            out[vid.group(1)] = int(views.group(1))
    return out


def update_other_stats(state, max_posts=25):
    """Owner, 12-06: Instagram and YouTube numbers too, not only Facebook (each post at most every 3 hours)."""
    yt, done = None, 0
    for rec in reversed(state["posted"]):
        if rec.get("dry_run") or _age_hours(rec) > 24 * 7 or done >= max_posts:
            continue
        last = rec.get("other_checked")
        if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last)) < timedelta(hours=3):
            continue
        if rec.get("instagram") and config.FB_PAGE_TOKEN:
            try:
                rec["ig_stats"] = _ig_stats(rec["instagram"])
            except Exception as e:
                print(f"[insights] Instagram {rec['key']}: {e}")
        if rec.get("youtube") and config.YT_CHANNEL_ID:
            try:
                yt = _yt_views() if yt is None else yt
                if rec["youtube"] in yt:
                    rec["yt_stats"] = {"views": yt[rec["youtube"]]}
            except Exception as e:
                yt = {}
                print(f"[insights] YouTube views: {e}")
        rec["other_checked"] = datetime.now(timezone.utc).isoformat(timespec="minutes")
        done += 1
    if done:
        print(f"[insights] Instagram/YouTube stats refreshed for {done} post(s)")


def _group(recs, key):
    g = defaultdict(list)
    for r in recs:
        g[key(r)].append(r["stats"]["score"])
    return sorted(((k, sum(v) / len(v), len(v)) for k, v in g.items() if k), key=lambda x: -x[1])


def summary(state):
    """Plain-English performance notes for the AI prompt + report file. '' if not enough data."""
    recs = [r for r in state["posted"] if r.get("stats") and not r.get("dry_run")]
    if len(recs) < 4:
        return ""
    for r in recs:  # re-score old posts with the current formula
        r["stats"]["score"] = round(score(r["stats"]), 1)
    by_cat = _group(recs, lambda r: (r.get("badge") or "").upper())
    by_fmt = _group(recs, lambda r: r.get("format", "photo"))
    by_slot = _group(recs, lambda r: r.get("slot", ""))
    top = sorted(recs, key=lambda r: -r["stats"]["score"])[:3]
    lines = [f"Based on the last {len(recs)} posts on this page:"]
    if by_cat:
        lines.append("Best categories: " + ", ".join(f"{k} ({v:.1f})" for k, v, n in by_cat[:3]))
        if len(by_cat) > 3:
            lines.append("Weakest categories: " + ", ".join(f"{k} ({v:.1f})" for k, v, n in by_cat[-2:]))
    if len(by_fmt) > 1:
        lines.append("Format: " + ", ".join(f"{k} ({v:.1f}, {n} posts)" for k, v, n in by_fmt))
    if by_slot:
        lines.append("Best posting slots (UTC): " + ", ".join(f"{k}:00 ({v:.1f})" for k, v, n in by_slot[:3]))
    faces = face_stats(state)
    if faces:
        lines.append("Best faces on this page (avg views per post): "
                     + ", ".join(f"{f} {v:.0f} ({n} posts)" for f, _, v, n in faces[:6])
                     + ". Prefer the top faces; faces with low numbers only for very big news.")
    week = [r for r in recs if _age_hours(r) <= 24 * 7]
    watch = [r["stats"]["watch_s"] for r in week if r["stats"].get("watch_s")]
    ig = [r["ig_stats"] for r in week if r.get("ig_stats")]
    yt = [r["yt_stats"]["views"] for r in week if r.get("yt_stats")]
    if watch:
        lines.append(f"Facebook Reels last 7 days: people watch {sum(watch) / len(watch):.1f} s on average")
    if ig:
        lines.append("Instagram last 7 days, per post: " + ", ".join(
            f"{k} {sum(x.get(k, 0) for x in ig) / len(ig):.0f}" for k in ("views", "likes", "comments", "shares", "saved")))
    if yt:
        lines.append(f"YouTube Shorts last 7 days: {sum(yt) / len(yt):.0f} views per Short ({len(yt)} Shorts)")
    lines.append("Top posts: " + " | ".join(f"{r['headline'].replace('*', '')} ({r['stats']['score']})" for r in top))
    text = "\n".join(lines)
    _write_report(recs, text)
    return text


def _face_of(rec):
    """The famous person a post was about (stored since 2026-10-09, guessed from the headline for older posts)."""
    if rec.get("face"):
        return rec["face"]
    from .trends import FACES, FOCUS
    text = rec.get("headline", "").replace("*", "").lower()
    names = [n for n in FOCUS + FACES if " " in n and not n.lower().endswith((" ai", " tools"))]
    hits = sorted((text.find(n.lower()), n) for n in names if n.lower() in text)
    return hits[0][1] if hits else ""


def face_stats(state):
    """[(face, avg score, avg views, posts)] best first: which famous faces work on THIS page."""
    g = defaultdict(list)
    for r in state["posted"]:
        if r.get("stats") and not r.get("dry_run") and _face_of(r):
            g[_face_of(r)].append(r["stats"])
    rows = [(f, sum(score(s) for s in v) / len(v), sum(s.get("views", 0) for s in v) / len(v), len(v))
            for f, v in g.items()]
    return sorted(rows, key=lambda x: -x[1])


# ------------------------------------------------ self-learning (owner, 11-29: "grow the page by itself over time")
LEARN_STOP = set("the a an and or of to in on for with from at by as is are was be after over amid new his her their its "
                 "says said just will about into this that than more most facts fact first again big top could would "
                 "now how why what who has have had not but all out up off can may gets get got makes make elon musk "
                 "musk's elon's".split())
# hook styles the A/B test tries; the AI writes the first spoken line and the headline in that style
HOOKS = {
    "number": "Open with the most striking NUMBER or dollar figure from the facts (like '$450 billion gone in two days.').",
    "question": "Open with a short, surprising QUESTION that the story then answers (like 'What if your car drove itself "
                "to work tomorrow?'), using only the facts.",
    "clash": "Open with the CLASH or the boldest claim: who against whom, or the most daring move (like 'Elon Musk just "
             "fired back at Sam Altman.'), using only the facts.",
}


def _matured(state, days=30, min_hours=20):
    """Live posts with stats that had time to collect views (20 h) and are not too old (30 days)."""
    now, out = datetime.now(timezone.utc), []
    for r in state["posted"]:
        if r.get("dry_run") or not r.get("stats"):
            continue
        try:
            age = now - datetime.fromisoformat(r["time"])
        except Exception:
            continue
        if timedelta(hours=min_hours) <= age <= timedelta(days=days):
            out.append(r)
    return out


def word_weights(state):
    """What THIS page's audience reacts to, learned from the last 30 days: for every headline word used in 3+ posts,
    how its posts scored against the typical post (log ratio, -1..+1). E.g. 'cybertruck' +0.8, 'midterms' -0.7."""
    import math
    import re
    import statistics
    recs = _matured(state)
    if len(recs) < 20:
        return {}
    typical = statistics.median(score(r["stats"]) for r in recs) or 1
    by_word = defaultdict(list)
    for r in recs:
        words = set(re.findall(r"[a-z0-9$]+", r.get("headline", "").replace("*", "").lower())) - LEARN_STOP
        for w in words:
            if len(w) >= 3:
                by_word[w].append(score(r["stats"]))
    return {w: max(-1.0, min(1.0, math.log((statistics.median(v) + 1) / (typical + 1))))
            for w, v in by_word.items() if len(v) >= 3}


def learned_appeal(text, weights):
    """-1..+1: how well a topic's words did on this page (average of its known words)."""
    import re
    hits = [weights[w] for w in set(re.findall(r"[a-z0-9$]+", text.lower())) if w in weights]
    return sum(hits) / len(hits) if hits else 0.0


def pick_hook(state):
    """A/B test of the hook styles: each style is tried until it has 3 matured posts; then the best-scoring one is
    used, with every 4th post still trying another style so the winner keeps being checked."""
    import statistics
    recs = [r for r in _matured(state, days=21) if r.get("hook") in HOOKS]
    scores = {h: [score(r["stats"]) for r in recs if r["hook"] == h] for h in HOOKS}
    now = datetime.now(timezone.utc)
    turn = now.timetuple().tm_yday * 24 + now.hour
    untested = [h for h in HOOKS if len(scores[h]) < 3]
    if untested:
        return untested[turn % len(untested)]
    ranked = sorted(HOOKS, key=lambda h: -statistics.median(scores[h]))
    if turn % 4 == 0:  # explore
        return ranked[1 + turn % (len(ranked) - 1)]
    return ranked[0]


def learning_notes(state, hook):
    """Text for the AI: the hook style to use and the comment questions that got the most replies here."""
    notes = f"HOOK STYLE FOR THIS POST (an A/B test on this page): {HOOKS[hook]}\n"
    asked = sorted((r for r in _matured(state) if r.get("first_comment") and r["stats"].get("comments", 0) >= 5),
                   key=lambda r: -r["stats"].get("comments", 0))[:3]
    if asked:
        notes += ("Questions that got the MOST comments on this page (write the closing question and first_comment "
                  "in this style): " + " | ".join(f"\"{r['first_comment'][:90]}\" ({r['stats']['comments']} comments)"
                                                 for r in asked) + "\n")
    return notes + "\n"


def star_face(state):
    """The page's best-performing face (needs 2+ posts), else Elon Musk."""
    return next((f for f, _, _, n in face_stats(state) if n >= 2), "Elon Musk")


def star_angles(state, star, top=6, bottom=4):
    """What worked for the star on this page: the best and worst of their posts (at least a day old, so every post
    had time to collect views), for the AI to pick angles people stop, like, comment and share for."""
    now = datetime.now(timezone.utc)
    rows = []
    for r in state["posted"]:
        st = r.get("stats")
        if not st or r.get("dry_run") or _face_of(r) != star:
            continue
        try:
            if now - datetime.fromisoformat(r["time"]) < timedelta(hours=20):
                continue
        except Exception:
            continue
        rows.append((score(st), f"{r['headline'].replace('*', '')} ({r.get('format', 'post')}: "
                                f"{st.get('views', 0)} views, {st.get('reactions', 0)} likes, "
                                f"{st.get('comments', 0)} comments)"))
    if len(rows) < 4:
        return ""
    rows.sort(key=lambda x: -x[0])
    return (f"{star} posts that did BEST here (people stopped, liked, commented, shared): "
            + " | ".join(t for _, t in rows[:top])
            + f"\n{star} posts that did WORST here (avoid these kinds of angles): "
            + " | ".join(t for _, t in rows[-bottom:]) + "\n")


def best_slot(state):
    """The posting slot (UTC hour) with the best results (needs 2+ posts), else 19."""
    recs = [r for r in state["posted"] if r.get("stats") and not r.get("dry_run") and r.get("slot")]
    rows = [(k, v, n) for k, v, n in _group(recs, lambda r: r.get("slot", "")) if n >= 2]
    return int(rows[0][0]) if rows else 19


def best_format(state):
    """'reel' or 'photo' if one clearly wins (3+ posts each, 30%+ better), else None."""
    recs = [r for r in state["posted"] if r.get("stats") and not r.get("dry_run")]
    for r in recs:  # compare formats on organic reach only
        r["stats"]["score"] = round(score(r["stats"]), 1)
    fm = {k: (v, n) for k, v, n in _group(recs, lambda r: r.get("format", "photo"))}
    if "reel" in fm and "photo" in fm and fm["reel"][1] >= 3 and fm["photo"][1] >= 3:
        r, p = fm["reel"][0], fm["photo"][0]
        if r > p * 1.3:
            return "reel"
        if p > r * 1.3:
            return "photo"
    return None


def _write_report(recs, text):
    rows = "\n".join(
        f"| {r['time'][:16]} | {r.get('format', 'photo')} | {(r.get('badge') or '').upper()} | "
        f"{r['headline'].replace('*', '').replace('|', '/')} | {r['stats'].get('views', 0)} | "
        f"{r['stats'].get('reactions', 0)} | {r['stats'].get('comments', 0)} | {r['stats'].get('shares', 0)} | "
        f"{r['stats'].get('watch_s', '')} | {_ig_cell(r)} | {(r.get('yt_stats') or {}).get('views', '')} | "
        f"{r['stats']['score']} |"
        for r in sorted(recs, key=lambda r: r["time"], reverse=True)[:40])
    os.makedirs(os.path.dirname(REPORT_FILE), exist_ok=True)
    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(f"# Hype Atlas performance report\n\n_Updated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC_\n\n"
                f"```\n{text}\n```\n\nFB = Facebook, watch = average seconds watched (Reels), IG = Instagram "
                f"views / likes / comments / shares / saves, YT = YouTube views.\n\n"
                f"| Time (UTC) | Format | Category | Headline | FB views | Reactions | Comments | Shares | Watch s | "
                f"IG v/l/c/s/sv | YT views | Score |\n|---|---|---|---|---|---|---|---|---|---|---|---|\n{rows}\n")


def _ig_cell(r):
    st = r.get("ig_stats") or {}
    return "/".join(str(st.get(k, "-")) for k in ("views", "likes", "comments", "shares", "saved")) if st else ""


# --------------------------------------------------------------- comments
def first_comment(obj_id, text):
    if not text or config.DRY_RUN:
        return
    try:
        _post(f"{obj_id}/comments", message=text)
        print(f"[insights] first comment posted: {text[:60]}")
    except Exception as e:
        print(f"[insights] first comment failed: {e}")


def _reply_batch(post_headline, comments):
    """Short replies for up to ~20 comments in ONE AI call (saves the free AI quota). {comment id: reply}.
    A reply of "SKIP" means: don't answer (spam, abuse, money requests...)."""
    lines = "\n".join(f'{n}. "{text[:300]}"' for n, (_, text) in enumerate(comments, 1))
    prompt = (f'You manage the Facebook page "{config.PAGE_NAME}". People commented on our post "{post_headline}":\n'
              f"{lines}\n\n"
              "Write ONE short, warm, POSITIVE reply for EACH comment (max 12 words, max 1 emoji). Make every reply "
              "different and specific to that comment; if it asks a question, answer briefly from the post only. "
              "Negative, rude, angry, sarcastic or wrong comments get a kind, upbeat reply too: thank them for "
              "sharing their view, never argue, never correct them harshly, never repeat an insult (e.g. 'Fair "
              "point, thanks for weighing in! 🙌'). Do not add new facts, no politics, no links. "
              'Only for spam/scam links, sexual content, hate or slurs against a group, or requests for money or '
              'personal info, the reply is exactly "SKIP". '
              'Return JSON: {"replies": [{"n": 1, "reply": "..."}, ...]}')
    for engine in (ai._light, ai._groq):  # never Gemini: its small daily quota is kept for the posts
        try:
            data = ai._parse_json(engine(prompt))
            items = data.get("replies", data) if isinstance(data, dict) else data
            out = {}
            for it in items:
                n = int(it.get("n", 0))
                if 1 <= n <= len(comments) and str(it.get("reply", "")).strip():
                    out[comments[n - 1][0]] = str(it["reply"]).strip()
            if out:
                return out
        except Exception as e:
            print(f"[reply] AI batch failed ({getattr(engine, '__name__', 'ai')}): {str(e)[:120]}")
    return {}


def _all_comments(obj_id, cap=2000):
    """Every top-level comment on a post (follows Facebook's pages of 100)."""
    data = _get(f"{obj_id}/comments", fields="id,message,from", filter="toplevel", limit=100)
    out = data.get("data", [])
    nxt = (data.get("paging") or {}).get("next")
    while nxt and len(out) < cap:
        page = requests.get(nxt, timeout=30).json()
        out += page.get("data", [])
        nxt = (page.get("paging") or {}).get("next")
    return out


REPLIES_PER_DAY = 150  # owner, 12-01: Facebook's posting limit counts replies too; at most 150 a day, 30 a run


def reply_comments(state, max_replies=30, batch=20, gap=7.0, budget=6 * 60, per_day=None):
    """Answers new comments on posts from the last 7 days (a short, positive, different reply each): at most 30 a
    run and REPLIES_PER_DAY a day, 7 s apart, so the Page never looks like a spam burst to Facebook (the posting
    limit of 11-29 counted every Page action). Stops after `budget` seconds so a posting run stays inside the
    workflow's time limit. AUTO_REPLY=preview only prints the replies; on = actually reply."""
    import random
    import time
    start = time.monotonic()
    mode = config.AUTO_REPLY
    if mode == "off" or not (config.FB_PAGE_ID and config.FB_PAGE_TOKEN):
        return
    today = (datetime.now(timezone.utc) - timedelta(hours=5)).date().isoformat()  # the New York day
    count = state.setdefault("replies_today", {})
    if count.get("date") != today:
        count.clear()
        count.update(date=today, n=0)
    per_day = per_day or REPLIES_PER_DAY
    max_replies = min(max_replies, per_day - count["n"])
    if max_replies <= 0:
        print(f"[reply] daily limit of {per_day} replies reached -> next replies tomorrow")
        return
    replied = set(state.setdefault("replied", []))
    sent = 0
    for rec in reversed(state["posted"]):
        oid = rec.get("facebook")
        if sent >= max_replies or time.monotonic() - start > budget:
            break
        if rec.get("dry_run") or not oid or _age_hours(rec) > 24 * 7:
            continue
        try:
            comments = _all_comments(oid)
        except Exception as e:
            print(f"[insights] comments for {rec['key']}: {e}")
            continue
        new = [(c["id"], c["message"]) for c in comments if c["id"] not in replied and c.get("message")
               and (c.get("from") or {}).get("id") != config.FB_PAGE_ID]
        for k in range(0, len(new), batch):
            if sent >= max_replies or time.monotonic() - start > budget:
                break
            chunk = new[k:k + batch]
            replies = _reply_batch(rec["headline"].replace("*", ""), chunk)
            for cid, text in chunk:
                reply = replies.get(cid, "")
                if not reply:
                    continue  # AI gave nothing: try again next run
                if reply.upper().strip('". ') == "SKIP":
                    replied.add(cid)
                    continue
                if mode == "on" and not config.DRY_RUN:
                    try:
                        _post(f"{cid}/comments", message=reply)
                        replied.add(cid)
                        sent += 1
                        count["n"] += 1
                        print(f"[reply] '{text[:50]}' -> '{reply}'")
                        time.sleep(gap + random.uniform(0, 3))  # a human-like, uneven pace: no burst for Facebook
                    except Exception as e:
                        print(f"[reply] failed: {e}")
                        if "limit" in str(e).lower() or "spam" in str(e).lower():
                            state["replied"] = list(replied)[-20000:]
                            return  # Facebook asked us to slow down: continue next hour
                else:
                    print(f"[reply preview] '{text[:50]}' -> '{reply}'")
                    sent += 1
    if sent:
        print(f"[reply] answered {sent} comment(s) this run")
    state["replied"] = list(replied)[-20000:]
