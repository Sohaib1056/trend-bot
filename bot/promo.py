"""One-time promo Reels (owner, 12-11): the owner's own company video, posted once on the Facebook Page and
Instagram right after the day's peak post, as an extra post (owner allowed 8 posts that day).

Runs after main() in every run (slot or hourly backup) and does nothing outside a promo's time window, so it can
never block or replace a normal post. Each platform is retried in later runs of the window if it failed.
"""
import os
from datetime import datetime, timezone

from . import config, meta

PROMOS = [
    {
        "key": "khalisghar-pink-salt-2026-12-11",
        # after the 3:05 PM New York post (20:05 UTC); runs until 11 PM New York if a run is missed
        "start": "2026-12-11T20:10+00:00",
        "end": "2026-12-12T04:00+00:00",
        "video": "promo/pink-salt-usa.mp4",
        "caption": (
            "🏔️ Pure Himalayan Pink Salt, from the mountains to your kitchen.\n\n"
            "KhalisGhar brings you pure natural pink salt, mined with care and packed clean, now for "
            "customers in the USA 🇺🇸\n\n"
            "📲 To order or for more info, WhatsApp us: +92 324 9620631\n\n"
            "#PinkSalt #HimalayanSalt #KhalisGhar #NaturalSalt"
        ),
    },
]


def run(state, save, now=None):
    """Post any promo whose time has come. Never raises."""
    now = now or datetime.now(timezone.utc)
    done = state.setdefault("promos", {})
    for promo in PROMOS:
        try:
            start, end = datetime.fromisoformat(promo["start"]), datetime.fromisoformat(promo["end"])
            if not (start <= now < end):
                continue
            rec = done.setdefault(promo["key"], {})
            video = promo["video"]
            if not os.path.exists(video):
                print(f"[promo] {promo['key']}: video {video} missing")
                continue
            if config.DRY_RUN:
                print(f"[promo] {promo['key']}: test run, not posted")
                continue
            if not rec.get("facebook") and config.POST_TO_FACEBOOK:
                try:
                    rec["facebook"] = meta.publish_reel(video, promo["caption"])
                    print(f"[promo] Facebook Reel posted: {rec['facebook']}")
                except Exception as e:
                    print(f"[promo] Facebook Reel failed (retried next run): {e}")
            if not rec.get("instagram") and config.POST_TO_INSTAGRAM and config.IG_USER_ID:
                try:
                    rec["instagram"] = meta.post_instagram_reel(video, promo["caption"])
                    print(f"[promo] Instagram Reel posted: {rec['instagram']}")
                except Exception as e:
                    print(f"[promo] Instagram Reel failed (retried next run): {e}")
            save(state)
        except Exception as e:
            print(f"[promo] {promo.get('key')}: {e}")
