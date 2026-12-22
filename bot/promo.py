"""One-time promo Reels (owner, 12-11): the owner's own company video, posted once on the Facebook Page and
Instagram right after the day's peak post, as an extra post (owner allowed 8 posts that day).

Runs after main() in every run (slot or hourly backup) and does nothing outside a promo's time window, so it can
never block or replace a normal post. Each platform is retried in later runs of the window if it failed.
"""
import os
import time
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
    {
        "key": "khalisghar-importers-2026-12-17",
        # owner, 12-17: brand Reel for IMPORTERS, right after the 9:05 PM New York post (02:05 UTC, the page's
        # best slot now); the 11:05 PM / 12:05 AM runs post it if that run is missed. 8 posts that day (owner OK).
        "start": "2026-12-18T02:00+00:00",
        "end": "2026-12-18T06:00+00:00",
        "video": "promo/khalisghar-importers.mp4",
        "caption": (
            "🏔️ Importers & distributors in the USA: looking for a reliable supplier of Himalayan Pink Salt?\n\n"
            "KhalisGhar exports 100% natural Himalayan pink salt, mined in Pakistan's Salt Range and packed clean "
            "for export.\n\n"
            "✅ Bulk & wholesale orders\n"
            "✅ Fine, coarse & chunk grades\n"
            "✅ Retail jars, bulk bags or your own private label\n"
            "✅ Export-ready packing & shipping to the USA\n\n"
            "📲 For price list, samples & orders, WhatsApp: +92 324 9620631\n"
            "Send us your product, quantity & city, and we'll reply with a quote.\n\n"
            "#HimalayanPinkSalt #PinkSaltSupplier #WholesaleSalt #PrivateLabel #KhalisGhar"
        ),
    },
    {
        "key": "khalisghar-salt-importers-2026-12-22",
        # owner, 12-22: salt-importers Reel, right after the first Reel of the night (3:05 PM New York = 20:05 UTC);
        # later runs until 11 PM New York post it if that run is missed. 8 posts that day (owner OK).
        "start": "2026-12-22T20:10+00:00",
        "end": "2026-12-23T04:00+00:00",
        "video": "promo/khalisghar-salt-importers.mp4",
        # owner, 12-22: post it 10 minutes after the 20:00 UTC slot's post (waits inside the run, max 15 min)
        "after_slot": "20", "delay_min": 10,
        "caption": (
            "🧂 Salt importers & distributors in the USA: looking for a trusted salt supplier from Pakistan?\n\n"
            "KhalisGhar exports Himalayan pink salt, rock salt and other natural & edible salts, mined in "
            "Pakistan's Salt Range and packed clean for export.\n\n"
            "✅ Bulk & wholesale orders\n"
            "✅ Fine, coarse & chunk grades\n"
            "✅ Retail jars, bulk bags or your own private label\n"
            "✅ Export-ready packing & shipping to the USA\n\n"
            "📲 For price list, samples & orders, WhatsApp: +92 324 9620631\n"
            "Send us the salt type, quantity & city, and we'll reply with a quote.\n\n"
            "#SaltImporters #SaltSupplier #HimalayanPinkSalt #RockSalt #WholesaleSalt #BulkSalt "
            "#SaltExporter #PrivateLabel #KhalisGhar"
        ),
    },
]


def _wait_for_delay(state, promo, start, now):
    """True when it is time (waits up to 15 min inside the run); False = a later run will post it."""
    from datetime import timedelta
    for p in reversed(state.get("posted", [])):
        if p.get("slot") == promo["after_slot"]:
            t = datetime.fromisoformat(p["time"])
            if start - timedelta(hours=1) <= t < start + timedelta(hours=3):
                target = t + timedelta(minutes=promo.get("delay_min", 10))
                wait = (target - datetime.now(timezone.utc)).total_seconds()
                if wait > 15 * 60:
                    return False
                if wait > 0 and not config.DRY_RUN:
                    print(f"[promo] waiting {int(wait)} s")
                    time.sleep(wait)
                return True
    return True  # the slot's post is missing: do not hold the promo back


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
            if promo.get("after_slot") and not (rec.get("facebook") and rec.get("instagram")):
                if not _wait_for_delay(state, promo, start, now):
                    continue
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
