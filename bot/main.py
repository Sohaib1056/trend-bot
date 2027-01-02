"""Trend Bot: find trending topic -> AI writes post -> make poster -> upload to FB + IG."""
import json
import os
import re
import sys

import requests
from datetime import datetime, timedelta, timezone

from . import ai, config, growth, holiday, insights, meta, poster, reel, trends, youtube

# extra safety net on top of the AI's own rules
BLOCK_WORDS = re.compile(
    r"\b(dead|deadly|dies|died|death|deaths|fatal|fatality|fatalities|killed|kill|kills|murder|shooting|shot|stabb|crash|victim|funeral|obituary|"
    r"suicide|attacks?|attacked|wars?|warfare|bombs?|bombing\w*|bombed|missiles?|military strikes?|terror\w*|rape|abuse|arrest\w*|overdose|missing|gunfire|molotov|execution|executed|execute|lethal|shooter|firing squad|death row|convicted|sentenced|prison|trial|protests?|protesters?|riots?|teargas|"
    # legal trouble (owner, 10-27: risky for the page and easy to get wrong)
    r"indict\w*|raid|raided|raids|subpoena\w*|fbi|(federal|criminal|justice department|doj) (probe|investigation)|"
    r"under investigation|(home|house|office)s? (was |were )?searched|"
    # 12-07 review: an Elon-Epstein-Trump headline and a racism-case headline went out; both are risky claims
    r"epstein|racis[mt]\w*|discriminat\w*|sexual (misconduct|harassment|assault)|harass\w*)\b", re.I)
# what the trending test slot may be about (owner, 11-11): money and tech, the page's best-performing kinds of news
MONEY_TECH = re.compile(
    r"\b(stocks?|shares|market|wall street|dow|nasdaq|s&p|ipo|earnings|profits?|revenue|billion\w*|trillion\w*|"
    r"millionaires?|valuation|economy|prices?|tariffs?|bitcoin|crypto\w*|interest rates?|the fed|"
    r"ai|a\.i\.|openai|chatgpt|gemini|nvidia|apple|iphone|google|microsoft|amazon|meta|tesla|spacex|nasa|rocket|"
    r"robots?|robotaxi|chips?|semiconductor\w*|tech|startup|gadget|smartphone|electric vehicles?|evs?)\b", re.I)
# Elon Reels since 10-29 (owner, 11-11: "you should know what gets the best response"): the hits were Tesla products
# and huge money (Cybercab 26k, $450 billion 21k, Cybertruck 11k, Optimus 9k views); politics (avg 1.4k) and niche
# tech (Neuralink, orbit data centers, analyst targets, software: 300-400) did worst. Star topics are ranked by this.
STAR_HOT = re.compile(
    r"\b(cybercab|cybertruck|optimus|robotaxi|robots?|model [3ysx]|roadster|semi|tesla|starship|falcon|spacex|"
    r"\$?\d[\d.,]*\s*(billion|trillion)|billions?|trillions?|net worth|richest|wealth|pay ?package|wipeout|"
    r"revenue|ipo|stock|shares)\b", re.I)
STAR_COLD = re.compile(
    r"\b(midterms?|elections?|republicans?|democrats?|gop|campaign|senate|congress|voters?|ballot|trump|"
    r"neuralink|data cent(er|re)s?|price target|analysts?|morningstar|c\+\+|software update)\b", re.I)


def star_appeal(c):
    """How likely a star topic is to go viral on this page: +1 Tesla product / big money / SpaceX, -1 politics or
    niche tech (both can match: they cancel out)."""
    blob = c["topic"] + " " + " ".join(n["title"] for n in c["news"][:3])
    return bool(STAR_HOT.search(blob)) - bool(STAR_COLD.search(blob))


def load_state():
    try:
        with open(config.STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"posted": []}


def save_state(state):
    state["posted"] = state["posted"][-300:]
    os.makedirs(os.path.dirname(config.STATE_FILE), exist_ok=True)
    with open(config.STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def current_slot(now):
    """Start time of the posting slot we are inside, or None."""
    for day in (0, -1):
        for h in sorted(config.POST_SLOTS_UTC, reverse=True):
            start = (now + timedelta(days=day)).replace(hour=h, minute=0, second=0, microsecond=0)
            if start <= now < start + timedelta(hours=config.SLOT_WINDOW_HOURS):
                return start
    return None


def should_post_now(state):
    """Hourly GitHub runs and cron-job.org triggers post once per slot window.
    A manual 'Run workflow' with dry_run set to true/false always runs (for testing)."""
    event = os.getenv("GITHUB_EVENT_NAME", "")
    if event != "schedule" and not (event == "workflow_dispatch" and os.getenv("RUN_MODE", "default") in ("", "default")):
        return True
    now = datetime.now(timezone.utc)
    slot = current_slot(now)
    if slot is None:
        print(f"[main] {now:%H:%M} UTC is not in a posting window {config.POST_SLOTS_UTC} -> nothing to do")
        return False
    for p in reversed(state["posted"]):
        try:
            t = datetime.fromisoformat(p["time"])
        except Exception:
            continue
        if t >= slot and bool(p.get("dry_run", False)) == config.DRY_RUN:
            print(f"[main] slot {slot:%H:%M} UTC already done ({p.get('topic', p['key'])}) -> nothing to do")
            return False
    print(f"[main] posting for slot {slot:%H:%M} UTC")
    return True


STOP = set("the a an and or of to in on for with from at by as is are was be after over amid new his her their its "
           "says said just will about into this that than more most facts fact wild first again big top shocking huge".split())


# words Facebook's rules penalise (sexual, slurs, profanity): such wording is never posted
RISKY = re.compile(r"\b(sex|sexual|sexually|porn|nude|naked|traffick\w*|p[a]?edophil\w*|molest\w*|grooming|incest|fuck\w*|shit\w*|bitch\w*|bastard|whore|slut|retard\w*)\b", re.I)

# if the star has nothing new: only faces as big as the star (people stop, like, share and follow for them)
BIG_FACES = ["Donald Trump", "Mark Zuckerberg", "Jeff Bezos", "Bill Gates", "Sam Altman", "Jensen Huang", "Taylor Swift",
             "Cristiano Ronaldo", "Lionel Messi", "LeBron James", "Kim Kardashian", "Dwayne Johnson", "MrBeast",
             "Barack Obama", "Rihanna", "Oprah Winfrey", "Tom Cruise", "Kylie Jenner"]

# words that tell the same story in other words ('richest' = 'trillionaire' = 'net worth')
SAME = {w: "wealth" for w in ("rich", "richer", "richest", "wealth", "wealthy", "wealthiest", "trillion", "trillionaire",
                              "billion", "billionaire", "net", "worth", "fortune")}


def _words(text):
    return {SAME.get(w, w) for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2 and w not in STOP}


# names that are in almost every star post, so sharing them doesn't make two stories the same
COMMON_NAMES = {"elon", "musk", "musk's", "tesla", "tesla's", "spacex", "spacex's", "x", "ai", "us", "u.s.", "report",
                "reports", "breaking", "new", "the", "a", "his", "he", "why", "how", "what", "after", "inside", "is",
                "this", "in", "is", "just", "who", "when", "billionaire", "ceo", "world's", "richest"}


def same_name_today(headline, face, state, hours=24):
    """Two posts about the same star within a day must not share another name - 'Putin calls Musk a genius' and
    'SpaceX retreats as Putin criticizes Musk', or two Cybercab posts 2 hours apart (owner, 10-29: no duplicates).
    Returns the old headline or ''."""
    def names(h):
        words = re.findall(r"[A-Za-z][\w.'’-]*", h.replace("*", ""))
        return {w.lower().replace("’", "'") for w in words if w[0].isupper()} - COMMON_NAMES - _words(face)
    mine, now = names(headline), datetime.now(timezone.utc)
    for r in state["posted"]:
        try:
            if r.get("dry_run") or r.get("face") != face or now - datetime.fromisoformat(r["time"]) > timedelta(hours=hours):
                continue
        except Exception:
            continue
        if mine & names(r.get("headline", "")):
            return r.get("headline", "").replace("*", "")
    return ""


# words that name only one life chapter, so a normal post with that word means the chapter was told (12-06)
LIFE_OWN_WORDS = {"blastar", "stanford", "zip2", "x.com", "falcon 1", "flamethrower", "chopsticks"}


def recent_duplicate(text, face, state, hours=48, min_common=2, must=""):
    """Same person + same story posted in the last 2 days (wording may differ), e.g. 'Nicolas Cage refuses AI
    waiver' vs 'Nicolas Cage rejects Amazon AI waiver'. Returns the old headline or ''."""
    now = datetime.now(timezone.utc)
    name = _words(face or "")
    mine = _words(text) - name
    for r in state["posted"]:
        if r.get("dry_run"):
            continue
        try:
            if now - datetime.fromisoformat(r["time"]) > timedelta(hours=hours):
                continue
        except Exception:
            continue
        old_text = r.get("topic", "") + " " + r.get("headline", "")
        theirs = _words(old_text) - name
        same_person = bool(name) and name <= _words(old_text)
        common = mine & theirs
        if must and must not in common:
            continue
        if (same_person and len(common) >= min_common) or len(common) >= 4:
            return r.get("headline", "").replace("*", "")
    return ""


def choose_format(state):
    fmt = config.POST_FORMAT
    if fmt == "slots":  # 2 photos (US morning + lunch) and 4 Reels (afternoon to prime time) a day
        slot = current_slot(datetime.now(timezone.utc))
        return "photo" if slot is not None and slot.hour in config.PHOTO_SLOTS_UTC else "reel"
    if fmt == "alternate":
        n = sum(1 for x in state["posted"] if not x.get("dry_run"))
        winner = insights.best_format(state)  # once one format clearly wins, use it 2 of every 3 posts
        if winner:
            fmt = winner if n % 3 else ("photo" if winner == "reel" else "reel")
        else:
            fmt = "reel" if n % 2 == 0 else "photo"
    return fmt


def add_facts(cands, n=4):
    """The strongest topics get the real reporting (several outlets + one full article), so the AI writes from
    facts and not from a single headline. Facts topics already carry their Wikipedia text."""
    for c in cands[:n]:
        if "facts" not in c and not any(x.get("source") == "Wikipedia" for x in c["news"]):
            c["facts"] = trends.article_facts(c["news"][0]["title"] if c["news"] else c["topic"])


MIN_SCRIPT = 6  # the editor's score below which another story is looked for first (owner, 2027-01-01)


def facts_for(p, cands):
    """Everything the bot knows about the post's topic, as text for the AI editor."""
    mine = set(norm(p.get("topic", "") + " " + p["headline"].replace("*", "")).split())
    best = max(cands, key=lambda c: len(mine & set(norm(c["topic"] + " " + " ".join(
        n["title"] for n in c["news"])).split())), default=None)
    if not best:
        return ""
    items = best["news"][:3] + (best.get("facts") or [])
    return "\n".join(f"- {n['title']}: {n.get('snippet', '')[:1200]}" for n in items)


FB_LIMIT = ("We limit how often", "'code': 368")


def note_fb_limit(state):
    """Facebook's posting limit (code 368, 'We limit how often you can post'): every refused attempt makes it last
    longer, and on 11-29/30 the hourly retries kept it going for a day. When the last live post was refused that
    way, Facebook gets a 24 h break (48 h if it happened again within 3 days of a break): no posts, retries or
    comment replies there; Instagram and YouTube go on as usual."""
    last = next((r for r in reversed(state["posted"]) if not r.get("dry_run")), None)
    if not last or not any(k in (last.get("facebook_error") or "") for k in FB_LIMIT):
        return
    now = datetime.now(timezone.utc)
    try:
        since = now - datetime.fromisoformat(state.get("fb_pause_until", ""))
    except ValueError:
        since = None
    if since is not None and since < timedelta(0):
        return  # already paused
    if since is not None and since < timedelta(minutes=90) and last.get("fb_pause_noted"):
        return  # this refusal already started the last break
    # owner, 11-30: let the full 24 hours pass, then ONE post; 12-02: every break is 24 h (no 48 h), followed by
    # the warm-up (fb_warmup_allows)
    state["fb_pause_until"] = (now + timedelta(hours=24)).isoformat(timespec="minutes")
    before = fb_posts_24h(state, datetime.fromisoformat(last["time"]))
    state["fb_cap"] = max(config.FB_CAP_MIN, min(fb_cap(state), before - 1 if before else config.FB_CAP_MIN))
    state["fb_cap_changed"] = now.isoformat(timespec="minutes")
    print(f"[main] Facebook refused after {before} posts in 24 h -> Facebook cap now {state['fb_cap']} a day")
    last["fb_pause_noted"] = True
    print("[main] Facebook posting limit hit -> Facebook break for 24 h, then the warm-up")
    save_state(state)


def _fb_pause_end(state):
    """End of the Facebook break, never more than 24 h after the refusal that started it (owner, 12-02: the
    48 h break set the night before is cut to 24 h)."""
    try:
        until = datetime.fromisoformat(state.get("fb_pause_until", ""))
    except ValueError:
        return None
    refused = [r for r in state["posted"] if r.get("fb_pause_noted")]
    if refused:
        try:
            until = min(until, datetime.fromisoformat(refused[-1]["time"]) + timedelta(hours=24)
                        - timedelta(minutes=10))  # 12-05: the same slot a day later counts as 24 h (the record time is
            # written ~2 min after the slot starts, so the 24 h mark fell just after the next day's run)
        except Exception:
            pass
    return until


def fb_paused(state):
    """True during the Facebook break: the full break must pass before the one test post."""
    until = _fb_pause_end(state)
    return until is not None and datetime.now(timezone.utc) < until


def fb_warmup_day(state):
    """0, 1, 2... days since the last Facebook break ended; None when there was no break or the warm-up is over."""
    until = _fb_pause_end(state)
    if until is None:
        return None
    day = int((datetime.now(timezone.utc) - until).total_seconds() // 86400)
    return day if 0 <= day < len(config.FB_WARMUP_ORDER) - 3 else None


def fb_warmup_allows(state, hour):
    """Warm-up after a break (owner, 12-02): Facebook gets the 3 best slots on the first day and one more slot
    each day until all 7 are back; the other posts go to Instagram and YouTube only."""
    day = fb_warmup_day(state)
    n = len(config.FB_WARMUP_ORDER) if day is None else 3 + day
    ny_day = (datetime.now(timezone.utc) - timedelta(hours=5)).date().isoformat()  # New York date (EST)
    n = max(n, config.FB_WARMUP_MIN.get(ny_day, 0))
    # the same best slots every day, as many as the cap allows: any 24 hours then hold at most `cap` posts and the
    # best times (3:05, 5:05, 9:05 PM ET first) are never the ones left out
    # owner's minimum for a New York date (FB_WARMUP_MIN) wins over the cap too (owner, 12-05: "minimum 4")
    k = max(min(n, fb_cap(state)), config.FB_WARMUP_MIN.get(ny_day, 0))
    return hour in config.FB_WARMUP_ORDER[:k]


def fb_posts_24h(state, at=None):
    """Facebook posts made in the 24 hours before `at` (now by default)."""
    at = at or datetime.now(timezone.utc)
    n = 0
    for r in state["posted"]:
        if r.get("dry_run") or not r.get("facebook"):
            continue
        try:
            t = datetime.fromisoformat(r["time"])
        except Exception:
            continue
        if at - timedelta(hours=24) <= t < at:
            n += 1
    return n


def fb_cap(state):
    """How many Facebook posts a day (see config.FB_CAP_START): one more for every FB_CAP_STEP_DAYS quiet days
    (owner, 12-06: "if today's 4 go without an issue, one more each day up to 7"); a refusal resets it."""
    cap = state.get("fb_cap") or config.FB_CAP_START
    try:
        changed = datetime.fromisoformat(state.get("fb_cap_changed", ""))
    except ValueError:
        changed = None
    now = datetime.now(timezone.utc)
    step = timedelta(days=config.FB_CAP_STEP_DAYS)
    if cap < config.FB_CAP_MAX and changed and now - changed >= step and not fb_paused(state):
        steps = int((now - changed) / step)
        cap = min(config.FB_CAP_MAX, cap + steps)
        state["fb_cap"] = cap
        state["fb_cap_changed"] = (changed + steps * step).isoformat(timespec="minutes")  # keeps the daily rhythm
        print(f"[main] no Facebook refusal -> Facebook cap raised to {cap} a day")
    elif not changed:
        state["fb_cap"], state["fb_cap_changed"] = cap, now.isoformat(timespec="minutes")
    return cap


PENDING_DIR = "pending"


def posting_day(t):
    """The New York posting day a UTC time belongs to: slots run 3 PM - 12 AM ET (20-05 UTC), so 05 UTC still
    counts as the day before."""
    return (t - timedelta(hours=6)).date().isoformat()


def save_pending(state, record, path, caption, ig_caption, cover):
    """12-14 (owner): Meta was down for hours and two finished posts were lost. A post that reached neither
    Facebook nor Instagram is kept (file in pending/, committed by the workflow) and posted by the next run of the
    same New York day, so the day still gets its 7 posts; after that day it is dropped (never an 8th post)."""
    try:
        import shutil
        drop_pending(state)  # one kept post at most: a newer failure replaces it
        os.makedirs(PENDING_DIR, exist_ok=True)
        ext = os.path.splitext(path)[1]
        keep = os.path.join(PENDING_DIR, record["key"][:60] + ext)
        shutil.copyfile(path, keep)
        cov = None
        if cover and os.path.exists(cover):
            cov = os.path.join(PENDING_DIR, record["key"][:60] + "-cover.jpg")
            shutil.copyfile(cover, cov)
        rec = {k: v for k, v in record.items() if not k.endswith("_error")}
        rec["format"] = "reel" if ext == ".mp4" else "photo"
        state["pending"] = {"record": rec, "file": keep, "cover": cov, "caption": caption, "ig_caption": ig_caption,
                            "day": posting_day(datetime.now(timezone.utc))}
        print(f"[pending] kept '{record['headline'][:50]}' -> posted by the next run today if Meta is back")
    except Exception as e:
        print(f"[pending] could not keep the post: {e}")


def drop_pending(state):
    pend = state.pop("pending", None) or {}
    for f in (pend.get("file"), pend.get("cover")):
        try:
            if f and os.path.exists(f):
                os.remove(f)
        except Exception:
            pass


def catch_up(state):
    """Post the kept post (save_pending) to Facebook and Instagram; YouTube already has it if it was a Reel."""
    pend = state.get("pending")
    if not pend or config.DRY_RUN:
        return
    now = datetime.now(timezone.utc)
    if pend.get("day") != posting_day(now) or not os.path.exists(pend.get("file") or ""):
        print(f"[pending] '{pend['record'].get('headline', '')[:50]}' is from {pend.get('day')} -> dropped "
              "(never more than 7 posts a day)")
        drop_pending(state)
        return
    rec, path = dict(pend["record"]), pend["file"]
    reel_post = rec["format"] == "reel"
    print(f"[pending] catching up: '{rec['headline'][:60]}' ({rec['format']})")
    if reel_post:
        if config.POST_TO_FACEBOOK:
            try:
                rec["facebook_reel"] = rec["facebook"] = meta.retry(meta.publish_reel, path, pend["caption"],
                                                                     what="Facebook Reel (catch-up)")
                meta.set_reel_cover(rec["facebook"], pend.get("cover"))
            except Exception as e:
                rec["facebook_error"] = str(e)[:300]
                print(f"[pending] Facebook Reel failed: {e}")
        if config.POST_TO_INSTAGRAM and config.IG_USER_ID:
            try:
                rec["instagram"] = meta.retry(meta.post_instagram_reel, path, pend["ig_caption"], pend.get("cover"),
                                              what="Instagram Reel (catch-up)")
            except Exception as e:
                print(f"[pending] Instagram Reel failed: {e}")
    else:
        rec.update(meta.publish(path, pend["caption"], pend["ig_caption"]))
    if not (rec.get("facebook") or rec.get("instagram")):
        print("[pending] Meta still refuses it -> kept for the next run today")
        save_state(state)
        return
    rec["caught_up"] = now.isoformat(timespec="minutes")
    if not rec.get("facebook") and config.POST_TO_FACEBOOK:
        rec["caption"] = pend["caption"]  # retry_facebook posts it from the Instagram copy later
    state["posted"].append(rec)
    drop_pending(state)
    save_state(state)
    print(f"[pending] '{rec['headline'][:60]}' is posted now")


def retry_facebook(state):
    """Owner, 11-29: a post must not be lost when Facebook refuses it for a while (spam limit, server error).
    Posts of the last 6 hours that reached Instagram but not Facebook are posted to Facebook again from the
    Instagram copy, at most twice, one hour apart (every run is about an hour after the last)."""
    if config.DRY_RUN or not config.POST_TO_FACEBOOK:
        return
    now = datetime.now(timezone.utc)
    for rec in state["posted"][-10:]:
        if (rec.get("dry_run") or rec.get("facebook") or not rec.get("instagram") or not rec.get("caption")
                or rec.get("fb_retries", 0) >= 2):
            continue
        if any(k in (rec.get("facebook_error") or "") for k in FB_LIMIT + ("Facebook paused", "Facebook warm-up")):
            continue  # refused by the posting limit or skipped in the break: retrying only makes the limit longer
        try:
            age = now - datetime.fromisoformat(rec["time"])
            last = datetime.fromisoformat(rec.get("fb_retry_at", rec["time"]))
        except Exception:
            continue
        if age > timedelta(hours=6) or now - last < timedelta(minutes=50):
            continue
        rec["fb_retries"], rec["fb_retry_at"] = rec.get("fb_retries", 0) + 1, now.isoformat(timespec="minutes")
        try:
            kind, url = meta.ig_media(rec["instagram"])
            path = os.path.join(config.OUTPUT_DIR, f"retry-{rec['key'][:40]}" + (".mp4" if kind == "VIDEO" else ".jpg"))
            os.makedirs(config.OUTPUT_DIR, exist_ok=True)
            data = requests.get(url, timeout=120)
            data.raise_for_status()
            with open(path, "wb") as f:
                f.write(data.content)
            if kind == "VIDEO":
                rec["facebook_reel"] = rec["facebook"] = meta.publish_reel(path, rec["caption"])
            else:
                rec["facebook_photo_id"], rec["facebook"] = meta.post_facebook_photo(path, rec["caption"])
            rec.pop("facebook_error", None)
            print(f"[retry] '{rec['headline'][:50]}' is now on Facebook too (try {rec['fb_retries']})")
        except Exception as e:
            rec["facebook_error"] = str(e)[:300]
            print(f"[retry] Facebook still refuses '{rec['headline'][:50]}' (try {rec['fb_retries']}): {str(e)[:150]}")
        save_state(state)


def recovering(state):
    """Recovery mode (set by health_check): views fell sharply, so the bot plays it safe for a day."""
    try:
        return datetime.now(timezone.utc) < datetime.fromisoformat(state.get("recovery_until", ""))
    except ValueError:
        return False


def health_check(state):
    """Once a day (owner, 11-29: 'improve by itself instead of telling me'): the posts of the last day (24-48 h
    old) against the 7 days before them. If the typical post got less than half the views, recovery mode for the
    next 24 h: only the topics that go viral here (Tesla products, big money, SpaceX), and no Stars / giveaway
    asks in captions and comments (Facebook can cut the reach of posts that keep asking)."""
    import statistics
    now = datetime.now(timezone.utc)
    today = (now - timedelta(hours=5)).date().isoformat()  # the New York day
    if state.get("health_date") == today:
        return
    state["health_date"] = today
    recent, base = [], []
    for r in state["posted"]:
        if r.get("dry_run") or (r.get("stats") or {}).get("views") is None:
            continue
        try:
            age = now - datetime.fromisoformat(r["time"])
        except Exception:
            continue
        views = r["stats"].get("views", 0)
        if timedelta(hours=24) <= age < timedelta(hours=48):
            recent.append(views)
        elif timedelta(days=2) <= age < timedelta(days=9):
            base.append(views)
    if len(recent) < 3 or len(base) < 10:
        print(f"[health] not enough data yet ({len(recent)} recent, {len(base)} older posts)")
        return
    r_med, b_med = statistics.median(recent), statistics.median(base)
    print(f"[health] last day: typical post {r_med:.0f} views; the 7 days before: {b_med:.0f}")
    if r_med < 0.5 * b_med:
        state["recovery_until"] = (now + timedelta(hours=24)).isoformat(timespec="minutes")
        print("[health] views fell by more than half -> recovery mode for 24 h: best topics only, no Stars or "
              "giveaway asks in captions and comments")
    save_state(state)


def engage(state):
    """Live runs: answer comments and the daily growth to-do."""
    if config.DRY_RUN:
        return
    try:
        if fb_paused(state):  # quiet on Facebook while the posting limit cools down
            print("[insights] Facebook cooldown: no comment replies this run")
        elif fb_warmup_day(state) is not None:  # warm-up: a few replies a day only
            insights.reply_comments(state, max_replies=10, per_day=config.WARMUP_REPLIES)
        else:
            insights.reply_comments(state)
        growth.daily_todo(state)
    except Exception as e:
        print(f"[insights] skipped: {e}")
    save_state(state)


# 12-11: facts posts read like today's news ('Elon Musk just purchased Twitter for $44B' = 2022, 'reacquires X.com'
# = 2017) and one stated wrongdoing as fact ('Elon Musk faked supercomputer...')
NOW_WORDS = re.compile(r"\b(just|now|today|tonight|breaking|finally)\b[ \t]*(?:[:!,\u2013\u2014-]+[ \t]*)?", re.I)
ACCUSE = re.compile(r"\b(faked?|faking|lie[ds]?|lying|fraud\w*|st[oe]le|steal\w*|scam\w*|cheat\w*|brib\w*|embezzl\w*)\b", re.I)
ATTRIBUTED = re.compile(r"\b(says?|said|claims?|claimed|admits?|admitted|reported\w*|accus\w*|alleg\w*|according|lawsuit|sued|"
                        r"suit|charges?|charged|denies|denied|recalls?|recalled|reveals?|revealed|told|tells|joked?)\b", re.I)


def fix_past_tense(p):
    """Takes 'just', 'now', 'today', 'breaking'... out of a facts post's headline and first caption line."""
    for k in ("headline", "subtext"):
        if p.get(k):
            new = re.sub(r"\s{2,}", " ", NOW_WORDS.sub("", p[k])).strip()
            if new != p[k]:
                print(f"[main] facts post: '{p[k][:60]}' -> '{new[:60]}' (past, not today's news)")
                p[k] = new
    first, _, rest = p.get("caption", "").partition("\n")
    p["caption"] = re.sub(r"\s{2,}", " ", NOW_WORDS.sub("", first)).strip() + ("\n" + rest if rest else "")


def accuses(p):
    """True when the headline states wrongdoing as fact, with nobody saying it ('faked' without 'admits'...)."""
    h = p.get("headline", "").replace("*", "")
    return bool(ACCUSE.search(h)) and not ATTRIBUTED.search(h)


SPARE_HOURS, SPARE_MAX = 30, 6


def keep_spares(state, unused, done_keys):
    """12-07 (owner: a post or Reel must never stop): the AI writes 3 scripts per slot and 1 is posted. The unused
    ones about a famous face are kept for 30 h; when every AI engine is down (runs #710/#713, 12-06) the slot posts
    one of them. They still pass all the repeat checks, so nothing the page already told goes out again."""
    now = datetime.now(timezone.utc)
    keep = [q for q in state.get("spare_posts", [])
            if now - datetime.fromisoformat(q["saved"]) < timedelta(hours=SPARE_HOURS) and q["key"] not in done_keys]
    have = {q["key"] for q in keep}
    for q in unused:
        if q.get("wiki_title") and q.get("key") and q["key"] not in done_keys and q["key"] not in have:
            spare = {k: v for k, v in q.items() if not k.startswith("_")}
            spare["saved"] = now.isoformat(timespec="minutes")
            keep.append(spare)
            have.add(q["key"])
    state["spare_posts"] = keep[-SPARE_MAX:]
    if unused:
        print(f"[main] {len(state['spare_posts'])} spare script(s) kept for a slot when the AI is down")


def take_spares(state):
    """The saved spare scripts, newest first (taken out of the state, so each is tried once)."""
    now = datetime.now(timezone.utc)
    spares = [q for q in state.pop("spare_posts", [])
              if now - datetime.fromisoformat(q["saved"]) < timedelta(hours=SPARE_HOURS)]
    out = []
    for q in reversed(spares):
        q = dict(q)
        q.pop("saved", None)
        q["_edited"] = True  # the AI editor is down too: the script was written by the full AI writer anyway
        out.append(q)
    return out


def main():
    print(f"== Trend Bot | page: {config.PAGE_NAME} | countries: {config.COUNTRIES} | DRY_RUN={config.DRY_RUN}")
    state = load_state()
    try:  # read-only, so it also runs in test mode
        insights.update_stats(state)
    except Exception as e:
        print(f"[insights] stats skipped: {e}")
    try:  # Instagram + YouTube numbers (owner, 12-06)
        insights.update_other_stats(state)
    except Exception as e:
        print(f"[insights] Instagram/YouTube stats skipped: {e}")
    note_fb_limit(state)
    slot_start = current_slot(datetime.now(timezone.utc))
    slot_hour = (slot_start or datetime.now(timezone.utc)).hour
    if slot_start and f"{slot_start:%Y-%m-%dT%H}" == config.FB_FORCE_SLOT:  # owner asked: try Facebook this slot
        print(f"[main] owner's request: Facebook is tried in this slot ({config.FB_FORCE_SLOT} UTC)")
    elif fb_paused(state):  # Facebook cooldown: Instagram and YouTube still get every post
        config.POST_TO_FACEBOOK = False
        print(f"[main] Facebook posting limit: Facebook paused until {_fb_pause_end(state):%Y-%m-%d %H:%M} UTC, "
              "posting to Instagram and YouTube only")
    elif not fb_warmup_allows(state, slot_hour):  # Facebook's daily allowance / warm-up: not this slot
        config.POST_TO_FACEBOOK = False
        day = fb_warmup_day(state)
        print(f"[main] Facebook cap {fb_cap(state)} a day" + (f", warm-up day {day + 1}" if day is not None else "")
              + f": slot {slot_hour:02d} UTC goes to Instagram and YouTube only")
    for step in (retry_facebook, catch_up, health_check):  # never let a safety step stop the posting
        try:
            step(state)
        except Exception as e:
            print(f"[main] {step.__name__} skipped: {e}")
    if not should_post_now(state):
        engage(state)  # between slots: answer comments + daily to-do
        return 0
    meta.check_connection()
    live = [p for p in state["posted"] if not p.get("dry_run")]  # test runs must not use up topics
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    poster.RECENT = {k for r in live if r.get("time", "") >= week_ago for k in r.get("photos", [])}
    print(f"[main] photo memory: {len(poster.RECENT)} pictures shown in the last 7 days")
    done_keys = {p["key"] for p in live}
    done_topics = {norm(p.get("topic", "")) for p in live}
    if state.get("pending"):  # the kept post (save_pending) is not written again as a new post
        done_keys.add(state["pending"]["record"]["key"])
        done_topics.add(norm(state["pending"]["record"].get("topic", "")))
        live = live + [state["pending"]["record"]]

    items = trends.rank(trends.collect(config.COUNTRIES))
    seen, candidates = set(), []
    for it in items:
        t = norm(it["topic"])
        blob = it["topic"] + " " + " ".join(n["title"] + " " + n["snippet"] for n in it["news"])
        if not t or t in seen or t in done_topics or BLOCK_WORDS.search(blob):
            continue
        dup = recent_duplicate(it["topic"] + " " + " ".join(n["title"] for n in it["news"][:1]), "", state)
        if dup:
            print(f"[main] already covered recently: {it['topic'][:60]} (~ {dup[:50]})")
            continue
        seen.add(t)
        candidates.append(it)
    candidates = candidates[:25]
    print(f"[main] {len(candidates)} safe, fresh candidate topics (strongest first)")
    for c in candidates[:5]:
        print(f"[main]   power {c['power']:>9,} | {c['country']:<11} | {c['topic']}")
    if not candidates and datetime.now(timezone.utc) >= config.ALL_STAR_UNTIL:  # star-only: the star's own news
        print("Nothing new to post right now.")                                  # and facts below still work
        return 0

    already = [p.get("topic", p["key"]) for p in live]
    performance = insights.summary(state)
    if performance:
        print("[insights] " + performance.replace("\n", "\n[insights] "))
    # a couple of spares, so one skipped post doesn't leave the slot empty
    special, facts_topic, star, all_candidates = "", "", "", candidates
    life_key = ""  # life-story slot: the chapter of the star's life this post tells
    followers = None  # the Page's follower count, fetched once per run for the giveaway counter
    slot_now = current_slot(datetime.now(timezone.utc))
    if slot_now is None and config.DRY_RUN:  # test run between slots: behave like the next slot
        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        slot_now = next(now + timedelta(hours=k) for k in range(1, 25) if (now + timedelta(hours=k)).hour in config.POST_SLOTS_UTC)
        print(f"[main] test run: acting as the {slot_now:%H}:00 UTC slot")
    star_slots = set(config.STAR_SLOTS_UTC)
    all_star = datetime.now(timezone.utc) < config.ALL_STAR_UNTIL
    if all_star:  # owner's request: every post (Reels and photos) about the star for now
        star_slots |= set(config.POST_SLOTS_UTC)
    star_slots -= config.TREND_SLOTS_UTC  # trending slots are about whatever is hottest, not the star
    if slot_now is not None and slot_now.hour in config.TREND_SLOTS_UTC:
        # owner, 12-11: the day's biggest story the WHOLE WORLD is watching, about anyone (not only money/tech): the
        # topic buzzing on the most platforms (X, Reddit, Google, Wikipedia) first, then the biggest search traffic
        # across the US, UK, Canada and Australia; the safety filters above already dropped deaths, crime, war...
        if candidates:
            candidates = sorted(candidates, key=lambda c: (-len(c.get("trends") or []), -c["power"]))
            special = ("TRENDING SLOT: this post MUST be about the single BIGGEST story the whole world is talking "
                       "about and watching right now - any famous person, celebrity, athlete, creator, tech, money or "
                       "entertainment - the one trending on the most platforms (X, Reddit, Google, Wikipedia) and in "
                       "the most countries. Topics are listed hottest first; take the top one unless it is unsafe, "
                       "political or has no famous person or real image. It does NOT have to be about Elon Musk.\n\n")
            print(f"[main] trending slot {slot_now:%H}:00 UTC -> the world's top story: {candidates[0]['topic'][:60]}")
        else:  # nothing safe is trending: the slot stays an Elon slot
            print(f"[main] trending slot {slot_now:%H}:00 UTC: no safe trending topic -> star post instead")
            star_slots.add(slot_now.hour)
    hol, hol_key, angle = holiday.theme(slot_now), "", None  # owner, 12-17: Christmas / New Year slots
    if hol and hol != "elon_newyear":
        # 24-25 Dec, 31 Dec, 1 Jan: a true, warm holiday story instead of Elon (fresh holiday news first, else a
        # real Wikipedia story the page has not told yet)
        star_slots.discard(slot_now.hour)
        pool = []
        for q in holiday.NEWS_QUERIES.get(hol, [])[:3]:
            try:
                news = [n for n in trends.article_facts(q, want=3) if not BLOCK_WORDS.search(n["title"] + " " + n["snippet"])]
            except Exception as e:
                print(f"[holiday] news for '{q}' failed: {e}")
                news = []
            if news:
                pool.append({"topic": q, "traffic": "", "country": "US", "source": "holiday", "news": news,
                             "power": 1, "trends": ["holiday"], "countries": ["US"]})
        st = holiday.story(slot_now, state)
        what = "a true holiday story from the Wikipedia text"
        if st:
            try:
                ft = trends.person_facts(st[1])
                ft["topic"] = f"{st[1]} story"
                pool.append(ft)
                what = st[2] + f" (topic exactly '{st[1]} story', from the Wikipedia text)"
                hol_key = f"{hol}:{st[0]}"
            except Exception as e:
                print(f"[holiday] story '{st[1]}' failed: {e}")
        if pool:
            candidates, special = pool, holiday.prompt(hol, slot_now, what)
            print(f"[holiday] {hol} slot {slot_now:%H}:00 UTC -> {len(pool)} topics, story: {st[1] if st else '-'}")
        else:  # nothing found at all: the slot stays a normal Elon slot (never empty)
            hol = ""
            star_slots.add(slot_now.hour)
    if (all_star or choose_format(state) == "reel") and slot_now is not None and slot_now.hour in star_slots:
        # the page's best slot always gets a Reel about its best-performing face: fresh news, else facts & stats
        star = insights.star_face(state)
        facts_topic = norm(f"{star} facts")
        terms = [t.lower() for t in trends.STAR_TERMS.get(star, [star])]
        about = lambda c: any(t in (c["topic"] + " " + " ".join(n["title"] for n in c["news"])).lower() for t in terms)
        pool = [c for c in candidates if about(c)]
        try:  # more sources: Google News for the star and their companies + their fan communities on Reddit
            seen_topics = {norm(c["topic"]) for c in pool}
            for c in trends.rank(trends.star_sources(star)):
                blob = c["topic"] + " " + " ".join(n["title"] + " " + n.get("snippet", "") for n in c["news"])
                if (norm(c["topic"]) in seen_topics or norm(c["topic"]) in done_topics or BLOCK_WORDS.search(blob)
                        or recent_duplicate(c["topic"], "", state)):
                    continue
                seen_topics.add(norm(c["topic"]))
                pool.append(c)
        except Exception as e:
            print(f"[main] extra sources for {star} failed: {e}")
        # what goes viral here first: the fixed rule (Tesla products, big money, SpaceX; politics and niche tech
        # last) plus what the page itself learned from its last 30 days (insights.word_weights), then buzz across
        # platforms; politics is still used when it is the only fresh news
        weights = insights.word_weights(state)
        learned = lambda c: insights.learned_appeal(
            c["topic"] + " " + " ".join(n["title"] for n in c["news"][:3]), weights)
        pool.sort(key=lambda c: (-(star_appeal(c) + learned(c)), -len(c.get("trends") or [])))
        if recovering(state):  # views fell: only what goes viral here, when there is any
            pool = [c for c in pool if star_appeal(c) + learned(c) >= 1] or pool
            print("[main] recovery mode: only the topics that go viral here")
        print(f"[main] learned from {len(weights)} headline words of the last 30 days")
        for c in pool[:5]:
            print(f"[main]   appeal {star_appeal(c):+d} learned {learned(c):+.2f} | {c['topic'][:70]}")
        pool = pool[:10]
        try:
            pool.append(trends.person_facts(star))
        except Exception as e:
            print(f"[main] facts for {star} failed: {e}")
        if pool:
            candidates = pool
            recent = [r["headline"].replace("*", "") for r in live if star.lower() in r.get("headline", "").lower()][-30:]
            special = (f"PEAK SLOT: this post MUST be about {star}, the face that performs best on this page. "
                       f"If a fresh news topic about {star} is listed, use it. Otherwise write a FACTS & STATS Reel "
                       f"(or photo post) from the '{star} facts' topic (e.g. 'X wild facts about {star}', 'his wildest records'): set "
                       f"topic to exactly '{star} facts', and use ONLY numbers and facts stated in the text. "
                       f"wiki_title must be '{star}'.\n"
                       f"The page already posted these {star} stories. NEVER repeat any of them or their main fact "
                       f"(e.g. the same net worth figure again). A NEW angle on money or power is fine. Pick a clearly "
                       f"NEW story, or new facts from a different area (rockets, cars, AI, X, Neuralink, childhood, "
                       f"records, habits...): "
                       f"{' | '.join(recent) or 'none'}\n"
                       f"{insights.star_angles(state, star)}"
                       f"Choose the story most likely to make people STOP scrolling, like, comment, share and follow: "
                       f"the kind of angle that did best above (personality, power, money, a clash, a shock move), "
                       f"never the kind that did worst. Stories buzzing on several platforms are the strongest.\n"
                       f"On this page the biggest hits were Tesla PRODUCTS and HUGE MONEY: 'Tesla adopts Cybercab "
                       f"inverter for 2026 Model 3' (26k views), '$450 billion two-day wipeout' (21k), 'extra shift to "
                       f"Cybertruck before Cybercab' (11k), 'Optimus robot reservations' (9k). Politics averaged 1.4k "
                       f"and niche tech (Neuralink, orbit data centers, analyst targets, software) 300-400: pick those "
                       f"ONLY when no Tesla / SpaceX / money story is listed. Topics are listed best first. HOOK: name "
                       f"the product or the dollar figure in the first 8 words, in patterns like '[product] just [what "
                       f"happened].' or 'Elon Musk [lost/made/spent] $[figure] in [time].', using ONLY facts and "
                       f"numbers from the reports.\n\n")
            print(f"[main] star slot {slot_now:%H}:00 UTC -> Reel about {star} ({len(pool)} topics)")
        chapters = trends.LIFE_CHAPTERS.get(star, [])
        if slot_now.hour in config.LIFE_SLOTS_UTC and chapters:
            # a chapter of the star's life no post told yet (a different one first each day, so a chapter the
            # duplicate check keeps rejecting, e.g. Zip2 told on 11-06, never blocks the rest); when all are told,
            # the one told longest ago
            last = {r["life"]: r["time"] for r in state["posted"] if r.get("life") and not r.get("dry_run")}
            recent = [r["headline"].replace("*", "") for r in live if star.lower() in r.get("headline", "").lower()][-30:]
            day = datetime.now(timezone.utc).timetuple().tm_yday
            order = sorted(range(len(chapters)), key=lambda i: (last.get(chapters[i][0], ""), (i - day) % len(chapters)))
            month_ago = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
            told = " ".join(r.get("headline", "").replace("*", "").lower() for r in live if r["time"] >= month_ago)
            for ch in (chapters[i] for i in order):
                # 12-06: never a story the page told in the last 30 days, in the series or as a normal post
                # (Zip2 $305M went out on 11-29 and again on 12-06; the repeat got 121 views)
                own = ch[3][0].lower()  # the chapter's own word, when it names only this story (not 'optimus')
                if last.get(ch[0], "") >= month_ago or (own in LIFE_OWN_WORDS and own in told):
                    continue
                try:
                    ft = trends.life_facts(star, ch)
                except Exception as e:
                    print(f"[main] life story '{ch[1]}' failed: {e}")
                    continue
                candidates, life_key, facts_topic = [ft], ch[0], norm(ft["topic"])
                special = (f"LIFE STORY SLOT: write ONE Reel about a chapter of {star}'s life, told like a gripping "
                           f"mini documentary: topic exactly '{ft['topic']}', wiki_title '{star}', badge 'VIRAL'. "
                           f"The headline and the whole story MUST be about this chapter: '{ch[1]}' (never today's "
                           f"news or another story found in the reports). "
                           f"This Reel is LONGER, 25-30 seconds: voiceover 60-72 words in 7-9 short sentences (this "
                           f"replaces the 30-36 word rule) and 8-10 scenes. "
                           f"HOOK (first 8 words): the most surprising TRUE moment of this chapter (an age, a dollar "
                           f"figure, a near-failure). Then what happened step by step, the turning point, and how it "
                           f"led to who he is today; end with a question. Use ONLY facts from the text, never invent "
                           f"quotes, numbers or feelings. The little-known details from the feature stories are the "
                           f"most engaging part: use the best one. A real quote from Wikiquote may be used word for "
                           f"word with when he said it (e.g. 'In 1998 he said: ...'), never changed. The page already posted these {star} stories, tell this "
                           f"chapter from a different angle: {' | '.join(recent) or 'none'}\n\n")
                print(f"[main] life-story slot {slot_now:%H}:00 UTC -> {star}: {ch[1]}")
                break
    if hol == "elon_newyear" and star:  # 26-30 Dec: Elon with a New Year touch
        angle = holiday.elon_angle(slot_now, state)
        if angle:  # 6:05 PM: a New Year look at Elon (his 2026, his 2027 plans...), a different angle each day
            news = []
            for q in angle[2]:
                try:
                    news += trends.article_facts(q, want=3, recent=False)
                except Exception as e:
                    print(f"[holiday] news for '{q}' failed: {e}")
            try:
                news += trends.person_facts(star)["news"][:2]
            except Exception as e:
                print(f"[holiday] facts for {star} failed: {e}")
            news = [n for n in news if not BLOCK_WORDS.search(n["title"] + " " + n["snippet"])][:6]
            if news:
                topic = f"{star} {angle[0]}"
                candidates = [{"topic": topic, "traffic": "", "country": "US", "source": "holiday", "news": news,
                               "power": 1, "focus": True, "trends": ["new year"], "countries": ["US"]}]
                facts_topic, hol_key = norm(topic), f"elon_newyear:{angle[0]}"
                special = holiday.elon_prompt(angle)
                print(f"[holiday] New Year Elon slot -> {angle[1]} ({len(news)} reports)")
            else:
                special = holiday.ELON_TOUCH + special
        else:  # 11:05 PM: his fresh news, told with a New Year feel
            special = holiday.ELON_TOUCH + special

    def star_only(new):
        """Star slots: only posts about the star (with the star's face), e.g. no faceless 'DOGE records' story."""
        if not star:
            return new
        keep = []
        for q in new:
            if q.get("wiki_title") != star and star.lower() in (q["headline"] + " " + q.get("topic", "")).lower():
                q["wiki_title"] = star
            terms = [t.lower() for t in trends.STAR_TERMS.get(star, [star])] + [w.lower() for w in star.split()] + [
                "starship", "falcon", "grok", "xai", "optimus", "cybercab", "model y", "model 3", "model s", "model x",
                "boring company", "gigafactory", "starbase", "dogecoin", "doge", "twitter", " x ", "x's", "x to "]
            on_topic = any(t in q["headline"].lower() for t in terms)  # 12-27: a BYD headline passed on wiki_title alone
            if q.get("wiki_title") == star and on_topic:
                keep.append(q)
            else:
                print(f"[main] star slot: dropping '{q['headline'][:60]}' (not about {star})")
        return keep

    def write_posts(*a):
        """ai.write_posts, but an AI failure (all engines busy/out of quota) never crashes the run: the slot
        goes on to the next fallback (star facts, world-famous face...) instead. Runs #710/#713 (12-06) died here."""
        try:
            return ai.write_posts(*a)
        except RuntimeError as e:
            spare = take_spares(state)
            print(f"[main] AI failed ({e}) -> " + (f"using {len(spare)} spare script(s) saved by earlier runs"
                                                   if spare else "trying the next fallback"))
            return spare

    hook = insights.pick_hook(state)  # the A/B-tested hook style for this post
    special += insights.learning_notes(state, hook)
    print(f"[main] hook style: {hook}")
    add_facts(candidates)
    known = candidates + all_candidates  # what the AI editor checks the scripts against
    posts = star_only(write_posts(candidates, already, config.POSTS_PER_RUN + 2, performance, special))

    posts.sort(key=lambda p: not p.get("wiki_title"))  # stories about a famous person first
    made, i, faceless, repeats, retries = 0, 0, [], [], 0
    similar = []  # stories skipped only as 'like an older one': the last resort before an empty slot
    weak, edits, fact_tries = [], 0, 0  # scripts scored under 8, scripts checked, extra star facts asked for
    good = lambda: any(s >= MIN_SCRIPT for s, _ in weak)  # a script good enough to post when none reaches 8
    max_facts, world_tries = (5 if all_star else 3), 0
    while made < config.POSTS_PER_RUN:
        if i < len(posts):
            p = posts[i]
            i += 1
        elif star and retries < 2 and not good():  # no usable star post yet: ask the AI again (the facts topic always works)
            retries += 1
            print(f"[main] no new {star} post yet -> asking the AI again ({retries}/2)")
            got = write_posts(candidates, already, config.POSTS_PER_RUN + 2, performance, special +
                                              f"Every post MUST be about {star} (wiki_title '{star}'). " +
                                              ("REJECTED because the page already told these stories - do something "
                                               "else: " + " | ".join(repeats) if repeats else "") + "\n\n")
            if not got:  # AI out of quota: no 2nd retry, go on to the smaller facts prompt
                retries = 2
            posts += star_only(got)
            repeats = []
            continue
        elif good():  # no script scored 8+: post the best-scored one
            weak.sort(key=lambda x: -x[0])
            score, p = weak.pop(0)
            print(f"[main] no script scored 8+ -> posting the best one ({score:.0f}/10): {p['headline'][:60]}")
        elif star and fact_tries < max_facts:  # no new star story: new facts from another part of their article
            fact_tries += 1                      # (owner, 10-27: star slots stay about the star, not Oprah)
            print(f"[main] no new {star} story -> facts from another part of their life ({fact_tries}/{max_facts})")
            try:
                ft = trends.person_facts(star, shift=fact_tries)
            except Exception as e:
                print(f"[main] facts for {star} failed: {e}")
                continue
            known.append(ft)
            posts += star_only(write_posts([ft], already, 1, performance, special +
                                              f"Write ONE FACTS & STATS post about {star} from the '{star} facts' topic "
                                              f"(topic exactly '{star} facts'), using ONLY facts from its first "
                                              "section - facts the page never posted before. " +
                                              ("Already told, do NOT repeat: " + " | ".join(repeats) if repeats else "")
                                              + "\n\n"))
            repeats = []
            continue
        elif star and all_star and world_tries < 4:  # owner, 10-29: ONLY the star, no repeats: facts about one
            world_tries += 1                           # of the star's companies/products, told with the star's face
            items = trends.STAR_WORLD.get(star, [])
            if not items:
                world_tries = 4
                continue
            now = datetime.now(timezone.utc)
            article = items[(now.timetuple().tm_yday * 7 + now.hour + world_tries * 5) % len(items)]
            print(f"[main] still nothing new about {star} -> facts about {star}'s {article} ({world_tries}/4)")
            try:
                ft = trends.person_facts(article, shift=world_tries)
            except Exception as e:
                print(f"[main] facts for {article} failed: {e}")
                continue
            known.append(ft)
            facts_topic = norm(ft["topic"])
            posts += star_only(write_posts([ft], already, 1, performance, special +
                                              f"Write ONE FACTS & STATS post about {star}'s {article} from the "
                                              f"'{article} facts' topic (topic exactly '{article} facts'): the headline "
                                              f"starts with {star}'s name, wiki_title '{star}', ONLY facts from the "
                                              "text, facts the page never posted before. " +
                                              ("Already told, do NOT repeat: " + " | ".join(repeats) if repeats else "")
                                              + "\n\n"))
            repeats = []
            continue
        elif star and not faceless and not all_star:  # nothing new about the star: another world-famous face
            print(f"[main] no new {star} story today -> a post about another world-famous face instead")
            star = ""
            big = [c for c in all_candidates if any(f.lower() in (c["topic"] + " " + " ".join(
                n["title"] for n in c["news"])).lower() for f in BIG_FACES)][:6]
            now = datetime.now(timezone.utc)
            alt = BIG_FACES[(now.timetuple().tm_yday * 24 + now.hour) % len(BIG_FACES)]
            try:
                big.append(trends.person_facts(alt))
            except Exception as e:
                print(f"[main] facts for {alt} failed: {e}")
            facts_topic = norm(f"{alt} facts")
            add_facts(big)
            known += big
            new = write_posts(big, already, config.POSTS_PER_RUN + 2, performance,
                                 f"This post MUST be about ONE of these world-famous people: {', '.join(BIG_FACES)}. "
                                 f"wiki_title must be exactly that person's name as written here. If no fresh news "
                                 f"topic about them is listed, write a FACTS & STATS post from the '{alt} facts' topic "
                                 f"(set topic to exactly '{alt} facts'), using ONLY facts stated in the text.\n\n")
            posts += [q for q in new if q.get("wiki_title") in BIG_FACES]
            continue
        elif faceless:  # no story had a real photo of its person: post the best one anyway (never skip a slot)
            p = faceless.pop(0)
            print(f"[main] no story with a real face photo -> posting '{p['headline'][:60]}' with its best image")
        elif similar and not made:  # 12-02 7:05 PM ET slot went empty: every story was 'like an old one' and the
            p = similar.pop(0)      # AI quota was out. Never skip a slot: the first 'similar' (not identical) one
            p["_similar_ok"] = True
            edits = min(edits, 6)  # the last resort is always checked too
            print(f"[main] every story was close to an older one -> trying the first: '{p['headline'][:60]}'")
        else:
            if weak and not made:  # owner, 2027-01-02: a weak script is never posted, the next slot tries again
                print(f"[main] best script only {max(s for s, _ in weak):.0f}/10 (needs {MIN_SCRIPT}) -> no post this time")
            break
        if p.get("_img"):
            img = p["_img"]
        else:
            facts = facts_topic and norm(p.get("topic", "")) == facts_topic
            if facts:  # facts Reels may repeat the topic (one per slot), never the same facts
                p["key"] = f"{p['key'][:40]}-{datetime.now(timezone.utc):%Y%m%d%H}"
            elif p["key"] in done_keys or norm(p.get("topic", "")) in done_topics:
                print(f"[main] skipping {p['key']} (already posted)")
                continue
            face = p.get("wiki_title", "")
            dup = recent_duplicate(p["headline"] if facts else p.get("topic", "") + " " + p["headline"], face, state)
            if not dup and star and face == star:  # star Reels: no story or theme the page already told
                dup = (recent_duplicate(p["headline"], face, state, hours=72, min_common=1, must="wealth") if "wealth" in _words(p["headline"])
                       else recent_duplicate(p["headline"], face, state, hours=24 * 60, min_common=3))
            if not dup and star and face == star:  # same name within a day: 'Putin calls Musk a genius' twice
                dup = same_name_today(p["headline"], face, state)
            if not dup and face:  # same story in other words ('teases Roadster' = 'unveils flying Tesla')
                since = datetime.now(timezone.utc) - timedelta(days=7)
                told = [r["headline"].replace("*", "") for r in live if r.get("face") == face
                        and datetime.fromisoformat(r["time"]) > since][-20:]
                dup = ai.same_story(p["headline"].replace("*", ""), told)
            if dup and not p.get("_similar_ok"):
                print(f"[main] skipping {p['key']}: same story as '{dup[:60]}'")
                repeats.append(p["headline"].replace("*", ""))
                if not any(q is p for q in similar):
                    similar.append(p)  # kept as the very last resort, so the slot is never empty
                continue
            if not p.get("_edited") and edits < 7:
                # a strict AI editor scores the post (Reels: hook, clarity, sense, facts; photos: facts - the
                # headline must say exactly what the reports say) and gets weak or inaccurate ones rewritten
                p["_edited"], edits = True, edits + 1
                score, p = ai.edit_reel(p, facts_for(p, known), reel=choose_format(state) == "reel",
                                        long=bool(life_key and facts))  # life-story series: 25-30s script
                if score is not None and score < 8:
                    print(f"[main] editor: weak script ({score:.0f}/10) -> trying the next story first")
                    weak.append((score, p))
                    if score < MIN_SCRIPT:
                        repeats.append(p["headline"].replace("*", ""))  # the next request asks for another story
                    continue
            if ai.own_voice(p):  # 'I tried it' is a reporter's experience, never the page's
                print(f"[main] skipping {p['key']}: the page claims it did this itself ('{ai.own_voice(p)}...')")
                continue
            words = p["headline"] + " " + p["caption"] + " " + str(p.get("voiceover", ""))
            if norm(p.get("topic", "")).endswith(" facts"):  # encyclopedia facts are the PAST, never 'just' news
                fix_past_tense(p)
            if accuses(p):
                print(f"[main] skipping {p['key']}: states wrongdoing as fact ('{p['headline'][:60]}')")
                continue
            if p["key"] in done_keys or BLOCK_WORDS.search(p["headline"] + " " + p["caption"]) or RISKY.search(words):
                print(f"[main] skipping {p['key']}")
                continue
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
            if config.GIVEAWAY_ON:  # live counter on the poster and the Reel ('7,412 / 10,000 followers')
                if followers is None:
                    followers = meta.page_followers() or 0
                p["_followers"] = followers or None
            img = poster.make_poster(p, os.path.join(config.OUTPUT_DIR, f"{stamp}-{p['key']}.jpg"))
            p["_photos_used"] = list(poster.USED)  # which pictures this post shows (owner, 12-19: photo memory)
            p["_img"] = img
            if not p.get("_person"):  # owner's rule: the picture must show the person -> try the next story first
                print(f"[main] no real photo of {p.get('wiki_title') or 'a famous person'} for '{p['headline'][:50]}' "
                      f"-> trying the next story first")
                faceless.append(p)
                continue
        tags = [h for h in p["hashtags"] if h.lower() != "hypeatlas"]
        now_slot = current_slot(datetime.now(timezone.utc))
        hour = now_slot.hour if now_slot else None
        follow_hours, stars_hour = growth.ask_slots()
        # owner, 12-11: the follow line only in 2 posts a day (hour None = a test run between slots: shown)
        follow_line, part = (growth.follow_line(hour, p.get("wiki_title", "")) if hour is None or hour in follow_hours
                             else ""), 0
        if life_key and facts_topic and norm(p.get("topic", "")) == facts_topic:
            # a numbered series: people follow so they don't miss the next part (owner, 11-11: 10k followers)
            part = 1 + sum(1 for r in state["posted"] if r.get("life") and not r.get("dry_run"))
            p["_follow"] = f"part {part + 1} of his life story tomorrow"
            p["_life_part"] = part  # 'ELON'S LIFE • PART n' on top and a 25-30 second Reel
            if not p["caption"].startswith("📖"):
                p["caption"] = f"📖 Elon Musk's Life, Part {part}\n\n" + p["caption"].strip()
            follow_line = f"👉 Follow Hype Atlas so you don't miss Part {part + 1} tomorrow 🚀 #HypeAtlas"
        if config.GIVEAWAY_ON and not recovering(state) and (hour in growth.GIVEAWAY_SLOTS or hour is None):
            # the 10K giveaway in 3 posts a day, worded differently each time; the link once a day only, in the
            # first star Reel (3:05 PM ET): the same link in every caption and comment got the Page
            # spam-limited (code 368, 11-29); the other posts point to the pinned event
            link = (f"rules here: {config.GIVEAWAY_URL}" if hour == min(config.STAR_SLOTS_UTC)
                    else "see the pinned event on our Page")
            follow_line += "\n" + growth.pick(growth.GIVEAWAY_LINES, hour).format(link=link)
        if config.STARS_ON and not recovering(state) and (part or hour == stars_hour):
            # Stars are real money: a friendly ask in 1 post a day (owner, 12-11; and the life series), never the
            # same words
            follow_line += ("\n⭐ Enjoying Elon's Life series? Send Stars to support the next part!" if part
                            else "\n" + growth.pick(growth.STARS_LINES, hour))
        if hol:  # owner, 12-17: holiday greeting in the caption, the voice and the first hashtags
            follow_line = holiday.CAPTION_LINE[hol] + ("\n" + follow_line if follow_line.strip() else "")
            p["_greeting"] = holiday.GREETING[hol]
            tags = holiday.TAGS[hol] + [t for t in tags if t.lower() not in {x.lower() for x in holiday.TAGS[hol]}]
        follow_line = follow_line.strip()
        # owner, 12-11: each platform its own way. Facebook: 4 hashtags (owner: 3-5; Instagram-style stacks of 10-15
        # cut reach there); the page tag rides in the follow line, else it is one of the 4
        fb_tags = tags[:4] if "#HypeAtlas" in follow_line else tags[:3] + ["HypeAtlas"]  # owner: 3-5 in all
        caption = p["caption"].strip() + ("\n\n" + follow_line if follow_line else "") + "\n\n" + \
            " ".join("#" + h for h in fb_tags)
        ig_caption = growth.ig_caption(p["caption"], follow_line, tags)  # Instagram: max 5 hashtags, @handle
        if p.get("_credit"):  # photo licence requires attribution; kept off the poster, in the caption
            caption += "\n\n" + p["_credit"]
            ig_caption += "\n\n" + p["_credit"]
        with open(img.replace(".jpg", ".txt"), "w") as f:
            f.write(caption)
        print(f"\n--- POST: {p['headline']}\n{caption}\nimage: {img}\n")

        slot = current_slot(datetime.now(timezone.utc))
        record = {"key": p["key"], "topic": p.get("topic", ""), "headline": p["headline"],
                  "badge": p.get("badge", ""), "slot": f"{slot:%H}" if slot else "",
                  "face": p.get("wiki_title", "") if p.get("_person") else "",
                  "share_groups": p.get("share_groups", [])[:3],
                  "time": datetime.now(timezone.utc).isoformat(timespec="minutes"),
                  "hook": hook, "first_comment": p.get("first_comment", "")[:200]}  # what the page learns from
        if slot and slot.hour in config.TREND_SLOTS_UTC:  # 12-11 test: world's-top-story slots vs Elon slots
            record["trend"] = True
        if hol:  # holiday slot: which story was told, so it is never told twice
            record["holiday"] = hol_key or hol
        if life_key and facts_topic and norm(p.get("topic", "")) == facts_topic:
            record["life"], record["life_part"] = life_key, part  # this chapter is told: the next slot takes another
        if config.DRY_RUN:
            record["dry_run"] = True
            print("[main] DRY_RUN is on -> not uploading. Set DRY_RUN=false to go live.")
        fmt = choose_format(state)
        video = None
        if fmt in ("reel", "both") and p.get("_photo") is not None:
            p["_recent_covers"] = [r["cover_pic"] for r in state["posted"][-14:] if r.get("cover_pic")]
            poster.USED[:] = p.get("_photos_used", [])  # this post's poster photo; the Reel adds its scenes
            video = reel.make_reel(p, p["_photo"], img.replace(".jpg", ".mp4"))
            if p.get("_cover_hash"):  # which picture the cover used: the next covers use other ones
                record["cover_pic"] = p["_cover_hash"]
        record["format"] = "reel" if video and fmt == "reel" else ("both" if video and fmt == "both" else "photo")
        record["photos"] = list(dict.fromkeys((p.get("_photos_used") or []) + (poster.USED if video else [])))[:30]  # photo memory
        if video and p.get("_reel_credits"):  # extra photos used in the Reel need attribution too
            caption += "\n📷 Also: " + "; ".join(p["_reel_credits"])
            ig_caption += "\n📷 Also: " + "; ".join(p["_reel_credits"])
        print(f"[main] format: {record['format']}")
        res = {}
        if config.DRY_RUN:
            pass
        elif record["format"] == "reel":
            # each platform on its own: 11-23 Facebook blocked the Page (identity check, code 368) and the Instagram
            # Reels were lost too, because a Facebook failure turned the whole post into a photo
            try:
                if not config.POST_TO_FACEBOOK:
                    raise RuntimeError("Facebook paused (posting limit cooldown)" if fb_paused(state)
                                       else "Facebook warm-up (fewer Facebook posts for a few days)")
                record["facebook_reel"] = record["facebook"] = res["facebook"] = meta.retry(
                    meta.publish_reel, video, caption, what="Facebook Reel")
                meta.set_reel_cover(res["facebook"], p.get("_cover"))  # never raises
            except Exception as e:
                print(f"[main] Facebook Reel failed: {e}")
                record["facebook_error"] = str(e)[:300]
            if config.POST_TO_INSTAGRAM and config.IG_USER_ID:  # same Reel on Instagram
                try:
                    record["instagram"] = res["instagram"] = meta.retry(
                        meta.post_instagram_reel, video, ig_caption, p.get("_cover"), what="Instagram Reel")
                    print(f"[meta] Instagram Reel posted: {record['instagram']}")
                except Exception as e:
                    print(f"[meta] Instagram Reel failed: {e}")
            # same Reel as a YouTube Short, with YouTube's own title/description/tags. 12-14: also when Meta is down
            # (YouTube is not Meta); the Facebook/Instagram copy is then caught up later (save_pending)
            if youtube.configured():
                try:
                    record["youtube"] = youtube.upload_short(video, p, caption)
                except Exception as e:
                    print(f"[youtube] Short failed: {e}")
                    record["youtube_error"] = str(e)[:300]
            if not res:  # the Reel went nowhere -> fall back to the photo post
                print("[main] Reel failed on every platform -> posting the photo instead")
                record["format"] = "photo"
                res = meta.publish(img, caption, ig_caption)
                record.update(res)
        else:
            res = meta.publish(img, caption, ig_caption)
            record.update(res)
            if record["format"] == "both":
                try:
                    record["facebook_reel"] = meta.publish_reel(video, caption)
                except Exception as e:
                    print(f"[main] Reel failed: {e}")
        if res.get("facebook") and not config.DRY_RUN:  # cross-post to Threads when configured
            try:
                if record["format"] == "reel":
                    media, vid = meta.video_source(record["facebook"]), True
                else:
                    media, vid = meta.photo_public_url(res.get("facebook_photo_id") or res["facebook"]), False
                tid = growth.post_threads(media, growth.threads_text(p["headline"], p["caption"]), vid)
                if tid:
                    record["threads"] = tid
            except Exception as e:
                print(f"[threads] skipped: {e}")
        if config.FIRST_COMMENT and res.get("facebook") and fb_warmup_day(state) is None:  # no comment in warm-up
            comment = p.get("first_comment", "")
            if config.GIVEAWAY_ON and not recovering(state) and hour in growth.COMMENT_SLOTS:
                # the giveaway in the comments of 2 posts a day (the photos), worded differently, never a link:
                # the same text and link everywhere got the Page spam-limited (code 368, 11-29)
                comment = (comment + "\n\n" if comment else "") + growth.pick(growth.COMMENT_GIVEAWAY, hour)
            insights.first_comment(res["facebook"], comment)
        if config.FIRST_COMMENT and record.get("instagram"):  # 12-06: the same opinion question opens the
            insights.first_comment(record["instagram"], p.get("first_comment", ""))  # Instagram comments too
        if not config.DRY_RUN and not any(k in res for k in ("facebook", "instagram")):
            print("[main] Upload failed on both platforms.")
            save_pending(state, record, video or img, caption, ig_caption, p.get("_cover"))
            save_state(state)
            return 1
        if not config.DRY_RUN and not res.get("facebook") and config.POST_TO_FACEBOOK:
            record["caption"] = caption  # Facebook refused it: retry_facebook posts it again next hour
        state["posted"].append(record)
        note_fb_limit(state)  # refused by the posting limit: the break starts now, before any comment replies
        if not config.DRY_RUN:  # e-mail the owner the moment a platform fails (not the planned Facebook break)
            fb_err = record.get("facebook_error") or res.get("facebook_error") or ""
            # 12-06: a planned warm-up skip is not a failure either (it sent a false alarm e-mail)
            if fb_err and "Facebook paused" not in fb_err and "Facebook warm-up" not in fb_err:
                growth.alarm(state, "Facebook", fb_err)
            if config.POST_TO_INSTAGRAM and config.IG_USER_ID and not record.get("instagram"):
                growth.alarm(state, "Instagram", res.get("instagram_error") or "Instagram post failed (see the run log)")
            if record.get("youtube_error"):
                growth.alarm(state, "YouTube", record["youtube_error"])
        done_keys.add(p["key"])
        made += 1

    if made and not config.DRY_RUN:
        keep_spares(state, posts[i:], done_keys)
    save_state(state)
    print(f"== Done. {made} post(s) made.")
    engage(state)  # after posting, so comment replies never use up the AI quota the post needs
    return 0


if __name__ == "__main__":
    rc = 1
    try:
        rc = main()
    finally:  # owner's one-time promo Reels (bot/promo.py): after the normal post, never instead of it
        try:
            from . import promo
            promo.run(load_state(), save_state)
        except Exception as e:
            print(f"[promo] {e}")
    sys.exit(rc)
