"""Holiday slots (owner, 12-17): the two former trending slots (6:05 PM and 11:05 PM New York) get holiday posts:
24-25 Dec Christmas, 26-30 Dec Elon Musk with a New Year touch, 31 Dec New Year's Eve, 1 Jan New Year's Day.
The other 5 slots stay as they are and the day keeps its 7 posts. Every holiday post is a TRUE story (fresh news
or a real Wikipedia story) told warmly, never invented; after 1 Jan the slots are normal again by themselves."""
import os
from datetime import datetime, timedelta, timezone

# New York posting day (slots 3 PM - 12 AM ET, so 04/05 UTC belong to the day before) -> theme
DAYS = {"2026-12-24": "christmas", "2026-12-25": "christmas",
        "2026-12-26": "elon_newyear", "2026-12-27": "elon_newyear", "2026-12-28": "elon_newyear",
        "2026-12-29": "elon_newyear", "2026-12-30": "elon_newyear",
        "2026-12-31": "nye", "2027-01-01": "newyear"}
SLOTS_UTC = {int(h) for h in (os.getenv("HOLIDAY_SLOTS", "") or "23,4").split(",") if h.strip().isdigit()}
FIRST, SECOND = 23, 4  # 6:05 PM and 11:05 PM New York

GREETING = {"christmas": "Merry Christmas from Hype Atlas!",
            "elon_newyear": "Happy New Year from Hype Atlas!",
            "nye": "Happy New Year from Hype Atlas!",
            "newyear": "Happy New Year from Hype Atlas!"}
CAPTION_LINE = {"christmas": "🎄 Merry Christmas from all of us at Hype Atlas!",
                "elon_newyear": "🎆 Happy New Year from all of us at Hype Atlas!",
                "nye": "🎆 Happy New Year 2027 from all of us at Hype Atlas!",
                "newyear": "🎆 Happy New Year 2027 from all of us at Hype Atlas!"}
TAGS = {"christmas": ["Christmas", "MerryChristmas"],
        "elon_newyear": ["HappyNewYear", "ElonMusk"],
        "nye": ["HappyNewYear", "NewYearsEve"],
        "newyear": ["HappyNewYear", "NewYear2027"]}

# true stories when there is no fresh holiday news: (key, Wikipedia article, what the story is)
CHRISTMAS_STORIES = [
    ("truce", "Christmas truce", "the 1914 Christmas truce, when enemy soldiers stopped World War I to meet, sing "
                                 "and play football"),
    ("norad", "NORAD Tracks Santa", "how a misprinted phone number in 1955 started NORAD's Santa tracker"),
    ("rockefeller", "Rockefeller Center Christmas Tree", "the story of the Rockefeller Center Christmas tree"),
    ("national-tree", "National Christmas Tree (United States)", "the story of America's National Christmas Tree"),
    ("jingle-bells", "Jingle Bells", "the surprising true story of the song Jingle Bells"),
    ("carol", "A Christmas Carol", "how Charles Dickens wrote A Christmas Carol"),
]
NEWS_QUERIES = {
    "christmas": ["NORAD Santa tracker", "Christmas Eve record travel", "Christmas heartwarming story",
                  "White House Christmas", "Christmas Day celebrations"],
    "nye": ["New Year's Eve Times Square ball drop", "New Year's Eve celebrations 2027"],
    "newyear": ["New Year 2027 fireworks celebrations", "Times Square ball drop 2027", "New Year's Day 2027"],
}
YEAR_STORIES = {  # 31 Dec / 1 Jan fallback articles
    "nye": [("times-square", "Times Square Ball", "the story of the Times Square New Year's Eve ball drop"),
            ("auld", "Auld Lang Syne", "why the world sings Auld Lang Syne at midnight")],
    "newyear": [("fireworks", "New Year's Eve", "how the world welcomes the new year, city by city"),
                ("rose", "Rose Parade", "the story of the New Year's Day Rose Parade")],
}
# 26-30 Dec, 6:05 PM: one New Year angle about Elon per day (never the same twice); 11:05 PM: his fresh news,
# with the New Year greeting
ELON_ANGLES = [
    ("elon-2026", "Elon Musk's biggest moments of 2026", ["Elon Musk 2026 year in review", "Elon Musk biggest 2026"]),
    ("elon-2027", "what Elon Musk says is coming in 2027", ["Elon Musk 2027", "Tesla 2027 plans", "SpaceX 2027"]),
    ("spacex-2026", "SpaceX's records and launches in 2026", ["SpaceX 2026 record launches", "Starship 2026"]),
    ("tesla-2026", "Tesla's biggest moments of 2026", ["Tesla 2026 year in review", "Tesla 2026 deliveries"]),
    ("elon-words", "Elon Musk's most talked-about words of 2026, quoted exactly from the reports",
     ["Elon Musk said 2026", "Elon Musk interview 2026"]),
]


def posting_day(t):
    return (t - timedelta(hours=6)).date().isoformat()


def theme(slot):
    """The holiday theme of this slot (a datetime at the slot start, UTC), or ''."""
    if slot is None or slot.hour not in SLOTS_UTC:
        return ""
    return DAYS.get(posting_day(slot), "")


def elon_angle(slot, state):
    """26-30 Dec: today's New Year angle about Elon (6:05 PM slot only), never one already posted."""
    if theme(slot) != "elon_newyear" or slot.hour != FIRST:
        return None
    told = {str(p.get("holiday")).split(":")[-1] for p in state.get("posted", []) if not p.get("dry_run")}
    day = sorted(d for d, t in DAYS.items() if t == "elon_newyear").index(posting_day(slot))
    order = ELON_ANGLES[day:] + ELON_ANGLES[:day]
    return next((a for a in order if a[0] not in told), None)


def story(slot, state):
    """24-25 Dec, 31 Dec, 1 Jan: a holiday story the page has not told yet: (key, article, what) or None."""
    th = theme(slot)
    pool = CHRISTMAS_STORIES if th == "christmas" else YEAR_STORIES.get(th, [])
    told = {str(p.get("holiday")).split(":")[-1] for p in state.get("posted", []) if not p.get("dry_run")}
    start = (slot.toordinal() * 2 + (slot.hour == SECOND)) % max(1, len(pool))
    order = pool[start:] + pool[:start]
    return next((s for s in order if s[0] not in told), None)


def prompt(th, slot, what=""):
    """The AI instruction for a holiday slot."""
    tone = ("Tone: warm, joyful, uplifting, family-friendly; a feel-good story people want to share with family on "
            "the holiday. Use ONLY true facts from the reports or the Wikipedia text: never invent a person, a quote, "
            "a number or a scene. Nothing sad, political or scary. End the voiceover with a short warm question.\n")
    if th == "christmas":
        return ("CHRISTMAS SLOT: today is Christmas in America. This post MUST be a beautiful, true Christmas story: "
                "today's fresh Christmas news if a listed topic is about Christmas (NORAD's Santa tracker, record "
                f"holiday travel, a heartwarming Christmas story), else {what}. " + tone +
                "badge 'CHRISTMAS'. wiki_title = the Wikipedia article of the story (e.g. 'Christmas truce').\n\n")
    if th == "nye" and slot.hour == FIRST:
        return ("NEW YEAR'S EVE SLOT (6 PM in New York): this post MUST be '2026 in review': the biggest, most "
                "talked-about moments of 2026 from the reports (famous people, tech, space, sport, entertainment; "
                "no wars, deaths or politics), as a fast countdown. " + tone +
                "badge 'NEW YEAR'. wiki_title = the article of the most famous person or event in it.\n\n")
    if th == "nye":
        return ("NEW YEAR'S EVE SLOT (11 PM in New York, one hour before midnight): this post MUST be about tonight's "
                "New Year celebration: the Times Square ball drop and the countdown to 2027, from the fresh reports, "
                f"else {what}. Excited, joyful: everyone is counting down. " + tone +
                "badge 'NEW YEAR'. wiki_title = 'Times Square Ball' or the article of the story.\n\n")
    if th == "newyear":
        return ("NEW YEAR'S DAY SLOT: this post MUST be about how the world welcomed 2027: the biggest New Year "
                f"celebrations, fireworks and ball drop from the fresh reports, else {what}. " + tone +
                "badge 'NEW YEAR'. wiki_title = the article of the place or event.\n\n")
    return ""


ELON_TOUCH = ("NEW YEAR TOUCH: it is the last week of 2026. Tell this Elon Musk story with a New Year feel where it "
              "fits the facts (e.g. 'to close out 2026', 'heading into 2027'), never inventing anything.\n\n")


def elon_prompt(angle):
    return (f"NEW YEAR ELON SLOT: it is the last week of 2026. This post MUST be about {angle[1]}, a New Year look "
            f"at Elon Musk: use ONLY facts, dates, numbers and real quotes from the reports and the Wikipedia text "
            f"(quotes word for word, never invented). Set topic exactly 'Elon Musk {angle[0]}'. wiki_title 'Elon Musk'. "
            f"Exciting, positive, a countdown of the biggest moments works well. Nothing political. End the voiceover "
            f"with a short question about 2027.\n\n")
