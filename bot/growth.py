"""Growth helpers that stay inside Meta's rules.

daily_todo   - once a day, a GitHub issue (GitHub e-mails it to you) with 5-minute growth tasks:
               which posts to share in which Facebook Groups, and which posts to open to
               "Invite" the people who reacted. Bots may not do these actions themselves.
post_threads - cross-post to Threads (needs THREADS_USER_ID + THREADS_TOKEN secrets).
"""
import os
import re
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import requests

from . import config

# the reason to follow, the same promise everywhere (caption, voice and end banner). Owner, 12-11: the page is a
# media / trending-news channel, not only Elon Musk -> "daily trending news" (Elon lines only on Elon posts).
FOLLOW_PROMISE = os.getenv("FOLLOW_PROMISE", "").strip() or "daily trending news"
FOLLOW_LINE = f"👉 Follow Hype Atlas for {FOLLOW_PROMISE} 🔥 #HypeAtlas"

# Owner, 12-01: the same lines in every caption and comment look like spam to Facebook (posting limit of 11-29),
# so each post takes a different wording, and the giveaway / Stars lines go only into a few posts a day.
FOLLOW_LINES = [
    FOLLOW_LINE,
    "🔔 The stories everyone is talking about, every day: follow Hype Atlas #HypeAtlas",
    "📲 Follow Hype Atlas so you never miss what's trending ⚡ #HypeAtlas",
    "👉 Want the biggest stories first? Follow Hype Atlas, new posts every day 🔥 #HypeAtlas",
]
ELON_FOLLOW_LINES = [  # only on Elon Musk posts, mixed with the general ones
    "🚀 Elon Musk, Tesla, SpaceX and every big trending story: follow Hype Atlas #HypeAtlas",
    "🔔 Don't miss Elon's next move or the next big story: follow Hype Atlas 🚀 #HypeAtlas",
]


def follow_line(slot_hour, face=""):
    """The follow line for one post: on an Elon post every other day an Elon wording, else a general one."""
    now = datetime.now(timezone.utc)
    if face == "Elon Musk" and (now.timetuple().tm_yday + (slot_hour or 0)) % 2:
        return pick(ELON_FOLLOW_LINES, slot_hour)
    return pick(FOLLOW_LINES, slot_hour)
GIVEAWAY_LINES = [
    "🎁 10K FOLLOWER GIVEAWAY: if we hit 10,000 followers by Dec 26, 10 followers win $100 each! Free to join, {link}",
    "🎁 Help us reach 10,000 followers by Dec 26 and 10 of you win $100 each! Free to join, {link}",
    "🎁 Our 10K giveaway is on: 10 followers can win $100 each if we hit 10,000 by Dec 26. Free to join, {link}",
]
STARS_LINES = [
    "⭐ Like what we do? Support Hype Atlas with Stars!",
    "⭐ Enjoying the daily news? A few Stars help us keep going!",
    "⭐ Want more posts like this? You can support us with Stars.",
]
COMMENT_GIVEAWAY = [
    "🎁 10K Follower Giveaway: 10 followers win $100! Free to join: see the pinned event on our Page",
    "🎁 We're giving away $100 to 10 followers when we hit 10K! Details in the pinned event on our Page",
]
# which slots (UTC) carry the extra lines: giveaway in 3 of 7 posts (incl. the 3:05 PM ET one with the link),
# Stars in 2, the giveaway comment in 2; the rest stay plain
GIVEAWAY_SLOTS, STARS_SLOTS, COMMENT_SLOTS = {20, 23, 2}, {22, 4}, {0, 5}


IG_HANDLE = os.getenv("IG_HANDLE", "").strip() or "@hypeatlas2026"


def ig_caption(body, follow_line, tags):
    """Instagram's own caption (owner, 12-11): Instagram allows only 5 hashtags per post (since Dec 2025) and finds
    posts by the words in the caption; the follow line names the @handle. Topic tags first, the page tag last."""
    follow = follow_line.replace("Follow Hype Atlas", f"Follow {IG_HANDLE}").replace("follow Hype Atlas",
                                                                                  f"follow {IG_HANDLE}")
    follow = re.sub(r"\s*#HypeAtlas\b", "", follow).strip()
    body = body.strip()
    room = max(1, 5 - len(re.findall(r"(?<!\w)#\w", body + " " + follow)) - 1)  # every # counts, the page tag too
    tags = [t for t in tags if t.lower() != "hypeatlas"][:room] + ["HypeAtlas"]
    return body + ("\n\n" + follow if follow else "") + "\n\n" + " ".join("#" + t for t in tags)


def ask_slots(now=None):
    """Owner, 12-11: the follow line and the Stars line only SOMETIMES, so Facebook does not see the same ask in
    every caption: the follow line in 2 of the 7 posts a day, the Stars line in 1 other post, different slots every
    day (by the New York date)."""
    now = now or datetime.now(timezone.utc)
    slots = sorted(config.POST_SLOTS_UTC) or [0]
    day = (now - timedelta(hours=5)).timetuple().tm_yday
    follow = {slots[(day * 3) % len(slots)], slots[(day * 3 + 3) % len(slots)]}
    stars = next(h for k in range(len(slots)) if (h := slots[(day * 3 + 5 + k) % len(slots)]) not in follow) \
        if len(slots) > 2 else None
    return follow, stars


def pick(lines, slot_hour):
    """A different wording each post: by day and slot, so no two posts in a row or on a day repeat a line."""
    now = datetime.now(timezone.utc)
    return lines[(now.timetuple().tm_yday * 7 + (slot_hour or 0)) % len(lines)]


def post_url(rec):
    oid = rec.get("facebook", "")
    if rec.get("format") == "reel":
        return f"https://www.facebook.com/reel/{oid}"
    if "_" in oid:
        page, post = oid.split("_", 1)
        return f"https://www.facebook.com/{page}/posts/{post}"
    return f"https://www.facebook.com/{oid}"


def _group_search(term):
    return "https://www.facebook.com/search/groups/?q=" + urllib.parse.quote(term)


def share_url(rec):
    """Opens Facebook's share box for the post (then pick 'Share to a group')."""
    return "https://www.facebook.com/sharer/sharer.php?u=" + urllib.parse.quote(post_url(rec), safe="")


# USA groups the page owner joined (public, active). Matched to each post by its category.
GROUPS = {
    "ai": [("ChatGPT Community", "https://www.facebook.com/groups/chatgpt/"),
           ("ChatGPT", "https://www.facebook.com/groups/884312880432310/"),
           ("AI Community: ChatGPT & Claude", "https://www.facebook.com/groups/chatgptpromptsandaitools/"),
           ("AI, ChatGPT, AI Tools & News", "https://www.facebook.com/groups/artificialintelligenceforbusines/")],
    "tech": [("Technology News And Innovation", "https://www.facebook.com/groups/1005778496594307/"),
             ("Latest Technology & New Inventions", "https://www.facebook.com/groups/latesttechnologyandnewinvention/")],
    "elon": [("Elon Musk 🇺🇸", "https://www.facebook.com/groups/whatthefaukotha/"),
             ("Elon Musk Fans Group", "https://www.facebook.com/groups/elonmuskfansgroups/"),
             ("Elon Musk News", "https://www.facebook.com/groups/elonmusknewss/")],
    "trump": [("President Donald J. Trump Supporters", "https://www.facebook.com/groups/1943471822837002/"),
              ("Donald Trump Breaking News", "https://www.facebook.com/groups/403462736059777/")],
    "usa": [("USA Community 🇺🇸", "https://www.facebook.com/groups/727497509498049/"),
            ("We Love USA 🇺🇸", "https://www.facebook.com/groups/1387947085887977/"),
            ("USA News Today", "https://www.facebook.com/groups/4030316150358436/"),
            ("America First News", "https://www.facebook.com/groups/770527441988235/")],
}


def groups_for(rec):
    text = (rec.get("headline", "") + " " + rec.get("topic", "")).lower()
    badge = (rec.get("badge") or "").upper()
    if "musk" in text or "tesla" in text or "spacex" in text:
        key = "elon"
    elif "trump" in text:
        key = "trump"
    elif badge == "AI" or any(w in text for w in ("openai", "chatgpt", " ai ", "altman", "gemini")):
        key = "ai"
    elif badge in ("TECH", "BUSINESS", "SCIENCE", "GAMING"):
        key = "tech"
    else:
        key = "usa"
    day = datetime.now(timezone.utc).toordinal()  # rotate, so the same group isn't used every day
    pool = GROUPS[key]
    return [pool[(day + i) % len(pool)] for i in range(min(2, len(pool)))]


def _todo_body(state):
    today = datetime.now(timezone.utc).date()
    live = [r for r in state["posted"] if r.get("facebook") and not r.get("dry_run")]
    recent = [r for r in live if (today - datetime.fromisoformat(r["time"]).date()).days <= 1]
    if not recent:
        return None
    best = sorted(recent, key=lambda r: (r.get("format") != "reel", -(r.get("stats", {}).get("score", 0))))[:4]
    owner = os.getenv("GITHUB_REPOSITORY", "").split("/")[0]
    lines = [f"@{owner} **Roz 3 minute = asli followers.** Facebook ye kaam bot ko karne nahi deta, isliye ye aapke liye hain 🙏", "",
             "## 1. Ye posts groups mein share karein", "",
             "Har post ke liye: **Share link kholein → \"Share to a group\" chunein → neeche likha group chunein → Post.**  ",
             "Roz sirf 2-3 posts, aur ek group mein din mein 1 post.", ""]
    for i, r in enumerate(best, 1):
        kind = "🎬 Reel" if r.get("format") == "reel" else "🖼️ Photo"
        lines.append(f"**{i}. {kind}: {r['headline'].replace('*', '')}**  ")
        lines.append(f"👉 [Share link (click karein)]({share_url(r)}) · [Post dekhein]({post_url(r)})  ")
        lines.append("Group: " + " · ".join(f"[{name}]({url})" for name, url in groups_for(r)))
        lines.append("")
    reacted = [r for r in live if r.get("stats", {}).get("reactions", 0) > 0][-5:]
    lines += ["## 2. Like karne walon ko Invite karein", "",
              "Har post kholein → reactions (👍❤️ wali ginti) par tap karein → har naam ke saath **Invite** dabayein.", ""]
    if reacted:
        lines += [f"- {post_url(r)} ({r['stats']['reactions']} reactions)" for r in reacted]
    else:
        lines.append("- Abhi koi reaction nahi. Kal dobara dekhein.")
    lines += ["", "## 3. Comments", "",
              "Bot khud jawab deta hai. Aap khud bhi kuch comments like kar dein, page zinda lagta hai.", "",
              "_Kaam ho jaye to ye issue Close kar dein. Kal naya aayega._"]
    return "\n".join(lines)


def daily_todo(state):
    """Opens one GitHub issue per day (uses the workflow's GITHUB_TOKEN)."""
    token, repo = os.getenv("GITHUB_TOKEN", ""), os.getenv("GITHUB_REPOSITORY", "")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not token or not repo or state.get("todo_date") == today or datetime.now(timezone.utc).hour < 3:
        return
    body = _todo_body(state)
    if not body:
        return
    try:
        r = requests.post(f"https://api.github.com/repos/{repo}/issues", timeout=30,
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                          # assigned + @mention: GitHub e-mails assignees (it often skips plain bot issues)
                          json={"title": f"📈 Aaj ka growth kaam ({today})", "body": body,
                                "assignees": [repo.split("/")[0]]})
        r.raise_for_status()
        state["todo_date"] = today
        print(f"[growth] daily to-do issue created: {r.json().get('html_url')}")
    except Exception as e:
        print(f"[growth] could not create to-do issue: {e}")


ALARM_HELP = {  # what the owner should do, in his words, per kind of problem
    "token": "Facebook ne bot ka login band kar diya (password change ya security). Naya page token banana hoga: "
             "Graph API Explorer -> Generate -> Extend -> 1397517856769204?fields=access_token -> GitHub Secret "
             "FB_PAGE_TOKEN update karein.",
    "limit": "Facebook ki posting limit (spam rok). Bot khud 24 ghante ka aaram le raha hai aur phir sirf 1 post "
             "try karega. Aap kuch na karein, aur page par khud jaldi jaldi post na karein.",
    "identity": "Facebook pehchan ki tasdeeq maang raha hai. Facebook app kholein aur jo kahe (ID / selfie) woh karein.",
    "other": "Upar wala error dekhein; agle run mein bot dobara koshish karega. Masla rahe to Claude ko batayein.",
}


def alarm(state, platform, error):
    """Owner, 12-01: know about a problem the moment it happens, not two days later. Opens a GitHub issue (GitHub
    e-mails it to the owner) the first time a platform fails, then at most once a day per platform."""
    token, repo = os.getenv("GITHUB_TOKEN", ""), os.getenv("GITHUB_REPOSITORY", "")
    if not token or not repo or config.DRY_RUN:
        return
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    sent = state.setdefault("alarms", {})
    if sent.get(platform) == today:
        return
    e = str(error)
    kind = ("token" if "session has been invalidated" in e or "Error validating access token" in e
            else "limit" if "We limit how often" in e or "'code': 368" in e
            else "identity" if "Confirm your identity" in e else "other")
    body = (f"**{platform}** par post nahi gayi.\n\n**Kya karna hai:** {ALARM_HELP[kind]}\n\n"
            f"**Error:**\n```\n{e[:600]}\n```\n\n@{repo.split('/')[0]}")
    try:
        r = requests.post(f"https://api.github.com/repos/{repo}/issues", timeout=30,
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                          json={"title": f"⚠️ {platform} post fail hui ({today})", "body": body,
                                "assignees": [repo.split("/")[0]]})
        r.raise_for_status()
        sent[platform] = today
        print(f"[alarm] {platform} problem e-mailed to the owner: {r.json().get('html_url')}")
    except Exception as ex:
        print(f"[alarm] could not open the alarm issue: {ex}")


# ------------------------------------------------------------------ Threads
THREADS = "https://graph.threads.net/v1.0"


def threads_text(headline, caption):
    first = caption.strip().split("\n")[0]
    text = f"{headline.replace('*', '')}\n\n{first}\n\nFollow for daily trends 🔥 #HypeAtlas"
    return text[:490]


def post_threads(media_url, text, is_video=False):
    """Cross-post to Threads. Returns the Threads post id, or None if not configured / failed."""
    uid, tok = os.getenv("THREADS_USER_ID", "").strip(), os.getenv("THREADS_TOKEN", "").strip()
    if not uid or not tok or not media_url or config.DRY_RUN:
        return None
    try:
        data = {"media_type": "VIDEO" if is_video else "IMAGE", "text": text, "access_token": tok,
                ("video_url" if is_video else "image_url"): media_url}
        r = requests.post(f"{THREADS}/{uid}/threads", data=data, timeout=60)
        cid = r.json()["id"]
        for _ in range(30 if is_video else 6):  # Threads needs a moment to fetch the media
            time.sleep(10 if is_video else 5)
            st = requests.get(f"{THREADS}/{cid}", params={"fields": "status", "access_token": tok}, timeout=30).json()
            if st.get("status") in ("FINISHED", None):
                break
            if st.get("status") == "ERROR":
                raise RuntimeError(f"Threads processing error: {st}")
        r = requests.post(f"{THREADS}/{uid}/threads_publish", data={"creation_id": cid, "access_token": tok}, timeout=60)
        pid = r.json()["id"]
        print(f"[threads] posted: {pid}")
        return pid
    except Exception as e:
        print(f"[threads] failed: {e}")
        return None
