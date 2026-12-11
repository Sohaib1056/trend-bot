"""All settings come from environment variables (GitHub Secrets / Variables)."""
import os
from datetime import datetime


def _bool(name, default=False):
    v = os.getenv(name)
    if v is None or v.strip() == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name, default):
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


# --- Secrets ---
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()          # optional backup AI
FB_PAGE_ID = os.getenv("FB_PAGE_ID", "").strip()
FB_PAGE_TOKEN = os.getenv("FB_PAGE_TOKEN", "").strip()
YT_CHANNEL_ID = os.getenv("YT_CHANNEL_ID", "").strip() or "UCadKE2TAMzEY4rXYLqrZ1Vw"  # @HypeAtlasNew, for its public view counts
IG_USER_ID = os.getenv("IG_USER_ID", "").strip()
PEXELS_API_KEY = os.getenv("PEXELS_API_KEY", "").strip()      # optional background photos

# --- Settings (GitHub Variables) ---
PAGE_NAME = os.getenv("PAGE_NAME", "").strip() or "Trending Now"
NICHE = os.getenv("NICHE", "").strip() or "general viral & trending news, entertainment, sports, tech and lifestyle"
COUNTRIES = [c.strip().upper() for c in (os.getenv("COUNTRIES", "") or "US,GB,CA,AU").split(",") if c.strip()]
POSTS_PER_RUN = max(1, _int("POSTS_PER_RUN", 1))
# Posting slots (UTC hours). The workflow wakes up every hour; a scheduled run only posts
# inside a slot window and only once per slot, so GitHub's late/dropped cron runs are covered.
# New York winter time (EST, UTC-5) since 2026-11-01: 3,5,6,7 PM, 9,11 PM, midnight ET. When summer time starts again
# (2027-03-14) shift every slot back by -1 h (1,3,4,19,21,22,23 / photos 4,23 / star 19,21) and update cron-job.org.
POST_SLOTS_UTC = sorted({int(h) for h in (os.getenv("POST_SLOTS", "") or "0,2,4,5,20,22,23").split(",") if h.strip().isdigit()})
SLOT_WINDOW_HOURS = _int("SLOT_WINDOW_HOURS", 3)
DRY_RUN = _bool("DRY_RUN", True)            # True = make posters only, do NOT upload
POST_TO_FACEBOOK = _bool("POST_TO_FACEBOOK", True)
POST_TO_INSTAGRAM = _bool("POST_TO_INSTAGRAM", True)
POST_TO_YOUTUBE = _bool("POST_TO_YOUTUBE", True)  # Reels also as YouTube Shorts (needs the YT_* secrets)
# What each slot posts: "alternate" (Reel, photo, Reel, ...), "reel", "photo" or "both"
POST_FORMAT = (os.getenv("POST_FORMAT", "") or "slots").strip().lower()
# "slots": photo posts in these slots (7 PM and midnight New York), Reels in all others
PHOTO_SLOTS_UTC = {int(h) for h in (os.getenv("PHOTO_SLOTS", "") or "0,5").split(",") if h.strip().isdigit()}
# Elon-style "star" Reels: the best slot (3 PM ET) and a second one 2 hours later
STAR_SLOTS_UTC = {int(h) for h in (os.getenv("STAR_SLOTS", "") or "20,22").split(",") if h.strip().isdigit()}
# "trending" slots: the hottest MONEY / TECH topic, whoever it is about (e.g. TREND_SLOTS=4 = 11 PM New York).
# Owner, 11-11: a 7-day test in the weakest Reel slot (11:05 PM ET, median 584 views on Elon), compared with that
# slot's Elon history; after TREND_UNTIL it is an Elon slot again.
# Owner, 12-11: 2 of the 7 posts a day = the day's biggest story the whole world is watching (anyone, not only
# Elon): 6:05 PM and 11:05 PM New York, a 1-week test through Dec 18 ET, then compared with the Elon Reels.
TREND_UNTIL = datetime.fromisoformat(os.getenv("TREND_UNTIL", "") or "2026-12-19T05:00+00:00")
TREND_SLOTS_UTC = {int(h) for h in (os.getenv("TREND_SLOTS", "") or "23,4").split(",") if h.strip().isdigit()}
if datetime.now(TREND_UNTIL.tzinfo) >= TREND_UNTIL:
    TREND_SLOTS_UTC = set()
# Elon LIFE-STORY Reel slots (owner, 11-11): one dramatic chapter of the star's life per day, never repeated
# (trends.LIFE_CHAPTERS). 2 = 9:05 PM New York, an average slot (median 920 views).
LIFE_SLOTS_UTC = {int(h) for h in (os.getenv("LIFE_SLOTS", "") or "2").split(",") if h.strip().isdigit()}
# until this time every slot (Reels and photos) is about the star. Owner, 10-29: only Elon Musk "until I say stop",
# so no end date; set ALL_STAR_UNTIL (e.g. 2026-12-01T05:00+00:00) or change this line to end it.
ALL_STAR_UNTIL = datetime.fromisoformat(os.getenv("ALL_STAR_UNTIL", "") or "2100-01-01T00:00+00:00")
# Replies to comments: "off", "preview" (only print suggested replies in the log) or "on"
AUTO_REPLY = (os.getenv("AUTO_REPLY", "") or "preview").strip().lower()
FIRST_COMMENT = _bool("FIRST_COMMENT", True)  # page posts a question under each new post
# a short 'support us with Stars' line in captions: only while Stars is switched on for the Page (owner, 11-24:
# "already on"); set STARS_ON=false if Stars is ever turned off, else it confuses viewers
STARS_ON = _bool("STARS_ON", True)
# owner, 12-11: no '+ Follow' / 'Send Stars' labels on the Reels and no Stars pill on the photos any more (the first
# seconds of a Reel decide whether people keep watching); ON_SCREEN_ASKS=true brings them back
ON_SCREEN_ASKS = _bool("ON_SCREEN_ASKS", False)
# 10K giveaway (owner, 11-26): a pinned Facebook event, 10 followers win $100 if the page reaches 10,000 followers
# by Dec 26. While it runs every Reel's follow label, every photo and every caption point to the event. Off until
# the owner gives the event link (GIVEAWAY_URL); ends by itself after GIVEAWAY_UNTIL.
GIVEAWAY_URL = os.getenv("GIVEAWAY_URL", "").strip() or "https://www.facebook.com/events/1657575395838001/"
GIVEAWAY_UNTIL = datetime.fromisoformat(os.getenv("GIVEAWAY_UNTIL", "") or "2026-12-27T05:00+00:00")
# owner, 12-02: no giveaway mentions in posts any more ("follow & win" asks look like engagement bait to Facebook,
# and the Page kept hitting the posting limit). Set GIVEAWAY_PROMO=true to bring them back.
GIVEAWAY_ON = (_bool("GIVEAWAY_PROMO", False) and bool(GIVEAWAY_URL)
               and datetime.now(GIVEAWAY_UNTIL.tzinfo) < GIVEAWAY_UNTIL)
# Facebook warm-up after a posting-limit break (owner, 12-02): 3 Facebook posts a day, one more each day up to 7;
# no first comment and at most WARMUP_REPLIES replies a day meanwhile. Instagram and YouTube always get all 7.
# UTC slots, best first (12-03, median views of the last 30 days: 3:05 1673, 5:05 1629, 6:05 1277, 9:05 1197,
# 12:05 AM 1150, 7:05 959, 11:05 PM 856)
FB_WARMUP_ORDER = [20, 22, 2, 23, 5, 0, 4]
# owner, 12-03: "today 4 Facebook posts, at the times with the most views": New York dates whose warm-up gets
# at least this many Facebook posts (the best ones of FB_WARMUP_ORDER, never more than fb_cap)
FB_WARMUP_MIN = {"2026-12-03": 4, "2026-12-05": 4}  # 12-05 owner: "minimum 4, at the top times"
WARMUP_REPLIES = 40
# Facebook's posting allowance (12-03): since the 11-28 security reset Facebook refused the 7th post in 24 h both
# times (6 were fine), while 7 a day had worked for weeks before. So Facebook gets at most fb_cap posts in any
# 24 hours: it starts at FB_CAP_START, goes up by one after 7 days without a refusal (to FB_CAP_MAX) and down to
# (posts at the refusal - 1) when Facebook refuses. Instagram and YouTube always get all 7.
FB_CAP_START, FB_CAP_MIN, FB_CAP_MAX = 5, 3, 7
FB_CAP_STEP_DAYS = 1  # owner, 12-06: one more Facebook post a day while Facebook refuses nothing (was 7 days)
# owner, 12-02: "today's last post must go to Facebook too": the slot (UTC start, YYYY-MM-DDTHH) that tries
# Facebook even during a break or the warm-up; a refusal there simply starts a new 24 h break
FB_FORCE_SLOT = os.getenv("FB_FORCE_SLOT", "").strip() or "2026-12-02T05"
AVOID_POLITICS = _bool("AVOID_POLITICS", True)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip() or "gemini-flash-latest"
GEMINI_FALLBACK_MODELS = []  # others are discovered automatically (see ai._gemini_models)
GROQ_MODEL = os.getenv("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b"
GRAPH_VERSION = os.getenv("GRAPH_VERSION", "").strip() or "v23.0"

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_FILE = os.path.join(BASE_DIR, "state", "posted.json")
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
FONT_DIR = os.path.join(BASE_DIR, "assets", "fonts")
