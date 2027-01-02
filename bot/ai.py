"""Ask a free AI (Gemini, with optional Groq backup) to pick topics and write posts."""
import json
import os
import re
import time

import requests

from . import config

THEMES = ["red", "blue", "purple", "orange", "green", "dark", "pink", "teal"]


def build_prompt(candidates, already_posted, n, performance="", special="", compact=False):
    """compact=True (12-07): the short version for when the AI refuses the full prompt as too large - fewer news
    lines, shorter reports, a shorter 'already posted' list and page stats."""
    news_n, snip, facts_n, fact_len = (2, 200, 2, 500) if compact else (3, 300, 99, 1200)
    if compact:
        already_posted, performance = already_posted[-30:], performance[:1500]
    lines = []
    for i, c in enumerate(candidates, 1):
        star = " | FAMOUS FACE" if c.get("focus") else ""
        where = (" | buzz: " + "; ".join(c["trends"][:2])) if c.get("trends") else ""
        lines.append(f"{i}. TOPIC: {c['topic']} | power: {c.get('power', 0):,} | trending in: {c['country']}{star}{where}")
        for nw in c["news"][:news_n]:
            lines.append(f"   - {nw['title']} ({nw['source']}): {nw['snippet'][:900 if nw.get('source') == 'Wikipedia' and not compact else snip]}")
        for f in (c.get("facts") or [])[:facts_n]:  # the real reporting: numbers, quotes, dates from several outlets
            lines.append(f"   * REPORT ({f['source']}): {f['title']}: {f['snippet'][:fact_len]}")
    politics = ("Skip campaign politics (polls, debates, fundraising, local races). World-famous US leaders such as "
                "Donald Trump ARE allowed when the story is big news: report it neutrally and factually, no opinions, "
                "no party attacks, no election claims." if config.AVOID_POLITICS else "")
    from .trends import FOCUS, _TRENDING_PEOPLE
    return f"""You are the social media manager of a Facebook page and Instagram account called "{config.PAGE_NAME}".
Page focus: FAMOUS FACES - the people Americans recognise instantly and talk about: big tech & AI bosses
({', '.join(FOCUS[:12])}...), world-famous politicians like Trump, and A-list celebrities, athletes and creators.
People the world is looking up most TODAY: {', '.join(_TRENDING_PEOPLE[:15]) or 'n/a'}.
Audience: EVERY American adult aged 18-65 should want to watch, like, comment, share and follow (owner, 11-11);
today most viewers are 40-65, the page wants the 18-39s too. Write so all ages enjoy it:
- Plain, clear words everyone gets at first listen; no slang or memes that older viewers would not understand
  ('rizz', 'slay', 'lowkey', 'no cap'), but never dull or old-fashioned: fast, exciting, modern; say who someone is
  and what a product is in a few words (e.g. 'SpaceX, his rocket company').
- What pulls in every age: money (what it costs, who gains or loses billions, jobs, prices), what it means for
  ordinary people, cool future tech (robots, AI, rockets, self-driving cars), wild records and 'first ever'
  moments, rivalries and clashes, hard work and comeback stories.
- People comment when asked for their OPINION in a few words ('Genius or reckless?', 'Would you ride in a car with
  no driver?', 'Would you buy one?'), and share what they would show friends or family: a surprising fact, an
  inspiring story, or something mind-blowing.

Below are topics trending RIGHT NOW with related news headlines.
{chr(10).join(lines)}

{('WHAT WORKS ON THIS PAGE (learn from it, favour topics like the best ones):' + chr(10) + performance + chr(10) + chr(10)) if performance else ''}Topics already posted recently (do NOT repeat these or close variants): {', '.join(already_posted[-60:]) or 'none'}

{special}TASK: Choose the {n} topic(s) with the BIGGEST mass appeal and write one post for each.
Stories built around ONE famous face (a person people recognise instantly) get far more views than stories
about companies or markets: prefer them. Topics marked FAMOUS FACE involve such a person: pick those FIRST,
as long as the story is genuinely interesting (a big move, money, a clash, a surprising statement, a launch).
"buzz" shows where people are talking about it right now (X trends, Reddit top posts, most looked-up people):
the same story buzzing on several platforms is the strongest pick.
Topics are sorted strongest first. "power" = how many people are searching it, boosted when it trends
in several countries at once. Pick what the general public in the US, UK, Canada and Australia will
stop scrolling for, react to and share: big-name celebrities, major sports moments, huge movies/TV/music,
viral moments, major tech launches. Prefer high power and multi-country topics. Avoid niche or local
stories (small leagues, regional news, people most of the audience has never heard of, stars famous mainly
in India/Asia such as Bollywood or K-drama actors unless they are huge in the US/UK too).
Lines marked "* REPORT" are the actual news reports (several outlets, sometimes the full article): topics that have
them can be told with real detail, so prefer them when they are as big as the others.
RULES:
- The page is a news page: it never tried, tested, drove, bought, visited or asked anything itself. When a report says "I tried it", name who did ("A reviewer tried it", "A CNET reporter rode in one"); never write I, my or we as the page's own voice, in any field.
- Use ONLY facts stated in the headlines/snippets/reports above. Never invent numbers, quotes, scores or claims. If unsure, keep it general.
- If the reports describe something that happened years ago (history or background facts), write it in the past tense with its year (e.g. 'bought Twitter for $44B in 2022'). Never use 'just', 'now', 'breaking' or 'new' for it: the 12-09 post 'Elon Musk just purchased Twitter for $44B' looked like fresh news.
- The headline must say EXACTLY what the reports say, with the same strength - dramatic wording, never a different fact: 'offers buyouts to 60,000' is NOT 'fires 60,000'; 'plans' or 'wants' is NOT 'launches'; 'reportedly' or 'claims' must stay in; a rumour is never 'confirmed'; 'could' is never 'will'.
- If two snippets disagree (e.g. different rankings or numbers), leave that detail out.
- SKIP: deaths, tragedies, disasters with victims, crime/violence, shootings, war, medical claims, adult content, gambling. {politics}
- Prefer: big tech & AI news (OpenAI, Google, Meta, Nvidia, Microsoft, Apple...), famous billionaires and CEOs, new AI tools, world-famous US leaders, then big celebrity/viral stories.
- FACTS topics (topic ending in 'facts') tell the PAST, from an encyclopedia: past tense WITH the year ('In 2022 Musk bought Twitter for $44B'), never 'just', 'now', 'today', 'breaking' or 'finally' - a facts post must never look like today's news (12-09: 'Elon Musk just purchased Twitter' was 2022).
- Never state wrongdoing as a fact (faked, lied, fraud, stole, scammed, cheated, bribed): say who says it ('Musk admits he faked...', 'reportedly', 'accused of').
- FACEBOOK-SAFE WORDING: clashes, feuds and scandals are allowed (people love them), but word them safely: say who claims it ('Musk claims', 'according to reports'), never state an accusation as fact, no sexual, graphic or violent words, no profanity, insults or slurs, no medical or money-making promises.
- English only. Friendly, energetic, not clickbait-lying.

Return JSON exactly in this shape:
{{"posts": [{{
  "key": "short-lowercase-slug-of-topic",
  "topic": "topic name",
  "badge": "exactly one of: AI, TECH, POLITICS, BUSINESS, CELEBRITY, SPORTS, TV & FILM, MUSIC, GAMING, SHOPPING, VIRAL, SCIENCE",
  "first_comment": "one short question the page itself will comment under the post to spark replies, asking viewers of every age (18-65) for their opinion, answerable in ONE word so anyone replies in a second: a 'Yes or No' or 'this or that' choice (max 12 words, 1 emoji, e.g. 'Yes or No: would you ride in a Cybercab? 👇', 'Genius or reckless? 🤔', 'Would you buy one, yes or no? 🚗')",
  "share_groups": ["2-3 short Facebook group search terms where fans of this exact topic hang out, e.g. 'Manchester City fans', 'Premier League fans'"],
  "headline": "6-10 words in normal sentence case (NOT all caps). It is the poster title and the Reel title, so on its own it must say what happened and make people stop scrolling; written like the big viral news pages (Pubity, Pop Base). Use the PERSONALITY + MONEY + CLASH formula: lead with the famous person's name (not the company), then the most dramatic true angle - a big dollar figure, a rivalry or clash (X vs Y, slams, fires back, warns), a shock move or a surprising statement - and leave a little curiosity while still saying what happened (never invent or exaggerate). No emoji. Wrap the 1-3 most striking words in *asterisks* for a highlighter, e.g. 'Elon Musk just *fired back* at Sam Altman over OpenAI', 'Jensen Huang's fortune *jumps $20 billion* in one day'",
  "subtext": "max 14 words, one supporting line for the poster with the key fact",
  "cover": "the Reel's cover photo text, 3-6 words in ALL CAPS that create SUSPENSE so people stop and open the Reel: tease the most surprising TRUE detail but keep the answer for the Reel (a curiosity gap), always with a real name, number or thing from the story, e.g. 'ELON'S *$10 BILLION* MISTAKE?', 'TESLA OWNERS WON'T LIKE *THIS*', 'HE SAID *WHAT* ABOUT NASA?', 'SPACEX JUST BROKE *THIS* RECORD'. Never false, never a promise the Reel does not keep, never empty bait like 'YOU WON'T BELIEVE IT' (Facebook cuts the reach of misleading covers). Wrap the 1-2 key words in *asterisks*, no emoji",
  "wiki_title": "exact English Wikipedia article title of the ONE main famous PERSON in the story (e.g. 'Sam Altman', 'Jensen Huang', 'Donald Trump'). If the story is about a company or product, use its famous leader ONLY if the snippets name them. Empty string only if no famous person is involved. Stories with a famous face do much better, so prefer them.",
  "image_prompt": "one plain, concrete sentence describing a real moment a news photographer could have shot, that explains the story at a glance (everyday light and colors, real materials, nothing futuristic, glowing or exaggerated) - its actual subject matter (its sport, venue, objects, setting - e.g. tennis upset -> a tennis racket on a clay court under stadium lights; TV casting news -> a film set with a director's chair and cameras), with the main subject large in the upper half of the frame (no text, no real person's face, no logos)",
  "template": "one of viral, breaking, frame (viral = celebrity/entertainment/viral moments, breaking = news/sports/events, frame = tech/lifestyle/products)",
  "caption": "80-140 words. First line = strong hook with 1-2 emojis. Short paragraphs. Explain what happened using only given facts, in plain words, and say in one line what it means for ordinary Americans when the facts show it. End with ONE natural question asking for their opinion or experience. No engagement bait (Facebook cuts the reach of posts that say 'share this', 'tag a friend', 'like if', 'send this to a friend', 'comment YES').",
  "hashtags": ["5-8 hashtags without #, MOST SEARCHED FIRST: the famous name, then the company/product and the event exactly as people type them right now (trending words from the topics above when they fit, e.g. 'ElonMusk', 'Tesla', 'Cybertruck', 'SpaceX', 'Starship'), then one broad tag; add ONE word trending today (from the topics or most looked-up people above) ONLY when it is part of this story - an unrelated trending tag gets the post's reach cut; Facebook uses the first 4, Instagram the first 4"],
  "image_query": "2-4 words for a vibrant, eye-catching, professional stock photo that captures the excitement or emotion of the story, not a dull literal object (e.g. 'online shopping sale' not 'cardboard boxes', 'football stadium crowd' not 'football'). No person names.",
  "voiceover": "the Reel narration, read aloud by an energetic US news voice: 30-36 words (the Reel is 15-17 seconds), 4-5 SHORT punchy spoken sentences (max 10 words each, so the visuals can change often), built like the top viral news pages: (1) HOOK, max 8 words, said in the first 2 seconds: the single most shocking TRUE fact with the famous name - a big number, a clash or a wild move - so nobody scrolls past (e.g. 'Elon Musk is giving every American kid SpaceX stock.'); (2-3) the STORY in concrete facts from the reports - numbers, dates, who said what - so a viewer who knows nothing fully understands what happened; (4) the TWIST: the most surprising true detail or what it means for the viewer (e.g. 'That could cost him over 10 billion dollars.' or 'But nobody knows how it works yet.'); (5) the question. Every sentence must carry a concrete fact: NEVER vague filler like 'this is huge', 'people are talking', 'it could change everything', 'fans are excited'. Plain words, no emoji, no hashtags, no asterisks. End with ONE short direct question the viewer can answer in a word in the comments (e.g. 'Is he right?' or 'Would you buy one?'). Do NOT add a follow request (added automatically). Each sentence should name something REAL that can be SHOWN (another person, a product, a rocket, a place, a building, an event).",
  "scenes": [{{"line": "the exact words of ONE sentence or phrase of the voiceover, in order, together covering the whole voiceover (4-6 lines)", "wiki": "exact English Wikipedia article title of the REAL thing, other person, place or event this line is about, whose real photo should be shown (e.g. 'SpaceX Starship', 'Tesla Cybertruck', 'Greg Abbott', 'New Mexico', 'Super Bowl LX'); NOT the main famous person (their face is shown only once, at the start); empty string if the line names nothing showable", "query": "for video: 2-4 word stock video search that shows exactly what this line says, naming the REAL thing when there is one (e.g. 'Starship rocket launch', 'Tesla Cybertruck driving', 'Falcon 9 landing', 'humanoid robot walking', 'stock market screen'), never generic filler like 'car', 'city', 'factory', 'landscape', 'people walking'; no person names", "photo": "2-4 word search for a REAL photo of the exact thing this line names, as a backup (e.g. 'Tesla Roadster', 'Falcon 9 launch', 'Starlink dish', 'Tesla factory'); no person names"}}],
  "video_queries": ["2-3 searches (2-3 words each) for real stock VIDEO footage showing the story's action and mood, for fast cuts in a Reel, e.g. tennis upset -> 'tennis match', 'stadium crowd cheering'; app hack -> 'smartphone notification', 'shocked woman phone'. No person names."],
  "theme": "one of {THEMES}"
}}]}}
"""


def _parse_json(text):
    """JSON from a model answer: strips ``` fences and any words around the outermost {...}."""
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text, strict=False)
    except ValueError:
        return json.loads(text[text.index("{"): text.rindex("}") + 1], strict=False)


def _parse(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        data = json.loads(text, strict=False)
    except ValueError:  # model wrote extra words around the JSON: keep the outermost {...}
        data = json.loads(text[text.index("{"): text.rindex("}") + 1], strict=False)
    if isinstance(data, list):  # some models return the posts list (or [{"posts": [...]}]) directly
        data = data[0] if len(data) == 1 and isinstance(data[0], dict) and "posts" in data[0] else {"posts": data}
    posts = data.get("posts", [])
    good = []
    for p in posts:
        if not all(p.get(k) for k in ("key", "headline", "caption")):
            continue
        p["hashtags"] = [h.strip().lstrip("#").replace(" ", "") for h in p.get("hashtags", []) if h.strip()][:8]
        p["caption"] = p["caption"].replace("*", "")  # Facebook shows asterisks literally
        p["caption"] = BAIT.sub("", p["caption"]).strip()  # engagement bait gets a post's reach cut
        p["theme"] = p.get("theme") if p.get("theme") in THEMES else "red"
        p["key"] = re.sub(r"[^a-z0-9-]+", "-", p["key"].lower()).strip("-")[:60]
        good.append(p)
    return good


# "share this / tag a friend / like if..." sentences: Facebook demotes engagement bait
BAIT = re.compile(r"[^.!?\n]*\b(send this to|share this|tag (a|your) friends?|like if|comment yes|smash (that|the) like)\b[^.!?\n]*[.!?]*[ \t]*(?:\S*[^\x00-\x7f]\S*)?", re.I)


GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
SKIP_WORDS = ("image", "tts", "audio", "live", "embed", "vision", "guard", "whisper", "native", "robotics")


def _version(name):
    m = re.search(r"(\d+(?:\.\d+)?)", name)
    return float(m.group(1)) if m else 0.0


_GEMINI = {"down": False, "models": None}  # once Gemini times out / is out of quota, skip it for the rest of the run


def _gemini_failed(e):
    if isinstance(e, requests.exceptions.Timeout) or "HTTP 429" in str(e):
        _GEMINI["down"] = True
        print("[ai] Gemini is slow or out of quota -> using the backups for the rest of this run")


def _gemini_models():
    """Configured models first, then whatever flash models this key can actually use (newest first)."""
    if _GEMINI["models"] is not None:
        return _GEMINI["models"]
    wanted = [config.GEMINI_MODEL] + config.GEMINI_FALLBACK_MODELS
    try:
        r = requests.get(f"{GEMINI_BASE}/models", params={"pageSize": 200},
                         headers={"x-goog-api-key": config.GEMINI_API_KEY}, timeout=30)
        found = [m["name"].split("/", 1)[1] for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        found = [m for m in found if "flash" in m and not any(w in m for w in SKIP_WORDS)
                 and "preview" not in m and "exp" not in m]
        found.sort(key=lambda m: ("lite" in m, -_version(m)))
        wanted += found
    except Exception as e:
        print(f"[ai] could not list Gemini models: {e}")
    wanted = [m for m in dict.fromkeys(wanted) if m]
    lite = [m for m in wanted if "lite" in m][:1]  # the light model has its own, bigger free quota: always the last try
    _GEMINI["models"] = [m for m in wanted if m not in lite][:3] + lite
    return _GEMINI["models"]


def _gemini(prompt):
    last, slow = None, False
    for m in list(_gemini_models()):
        if _GEMINI["down"]:
            break
        if slow and "lite" not in m:  # the big model hangs: straight to the light one
            continue
        try:
            r = requests.post(
                f"{GEMINI_BASE}/models/{m}:generateContent",
                headers={"x-goog-api-key": config.GEMINI_API_KEY, "Content-Type": "application/json"},
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"temperature": 0.8, "responseMimeType": "application/json"}},
                timeout=45,
            )
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
            parts = r.json()["candidates"][0]["content"]["parts"]
            print(f"[ai] Gemini model used: {m}")
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except Exception as e:
            print(f"[ai] Gemini {m} failed: {str(e)[:160]}")
            slow = slow or isinstance(e, requests.exceptions.Timeout)
            if slow and "lite" not in m:  # the rest of this run asks the light model only
                _GEMINI["models"] = [x for x in _gemini_models() if "lite" in x] or _GEMINI["models"]
            last = e
    # dry run 984: ONE slow answer switched Gemini off for the whole run; now only when its light model fails too
    _gemini_failed(last) if last else None
    raise RuntimeError(f"All Gemini models failed: {last}")


_MISTRAL = {"models": None}


def _mistral(prompt, max_tokens=6000):
    """Mistral's free plan (owner, 2027-01-02): its biggest models, with a far larger allowance than Groq's."""
    key = os.getenv("MISTRAL_API_KEY", "").strip()
    head = {"Authorization": f"Bearer {key}"}
    if _MISTRAL["models"] is None:
        wanted = ["mistral-large-latest", "mistral-medium-latest"]
        try:
            r = requests.get("https://api.mistral.ai/v1/models", headers=head, timeout=30)
            have = {m["id"] for m in r.json().get("data", [])}
            wanted = [m for m in wanted if m in have] or wanted
        except Exception as e:
            print(f"[ai] could not list Mistral models: {e}")
        _MISTRAL["models"] = wanted
    last = None
    for m in _MISTRAL["models"]:
        for attempt in range(2):
            try:
                r = requests.post("https://api.mistral.ai/v1/chat/completions", headers=head, timeout=90,
                                  json={"model": m, "temperature": 0.7, "max_tokens": max_tokens,
                                        "response_format": {"type": "json_object"},
                                        "messages": [{"role": "user", "content": prompt + "\nReply with the JSON only."}]})
            except requests.exceptions.RequestException as e:
                last = f"Mistral {m}: {str(e)[:120]}"
                break
            if r.status_code == 200:
                print(f"[ai] Mistral model used: {m}")
                out = r.json()["choices"][0]["message"]["content"]
                return out if isinstance(out, str) else "".join(x.get("text", "") for x in out if isinstance(x, dict))
            last = f"Mistral {m} HTTP {r.status_code}: {r.text[:120]}"
            if r.status_code != 429 or attempt:
                break
            time.sleep(6)  # the free plan allows only a few requests at once
        print(f"[ai] {last}")
    raise RuntimeError(last)


def _groq_models():
    wanted = [config.GROQ_MODEL]
    try:
        r = requests.get("https://api.groq.com/openai/v1/models",
                         headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"}, timeout=30)
        found = [m["id"] for m in r.json().get("data", []) if m.get("active", True)]
        # only big general chat models (the list also has speech, guard and tiny models)
        good = ("gpt-oss-120b", "llama-3.3-70b", "kimi-k2", "qwen3", "llama-4-maverick", "deepseek")  # no 20b: weak scripts
        found = [m for m in found if any(k in m.lower() for k in good) and not any(w in m.lower() for w in SKIP_WORDS)]
        found.sort(key=lambda m: next(i for i, k in enumerate(good) if k in m.lower()))
        wanted += found
    except Exception as e:
        print(f"[ai] could not list Groq models: {e}")
    return list(dict.fromkeys(wanted))[:4]


def _groq_fix(text, max_tokens):
    """12-07: Groq's free tier counts the prompt PLUS the max_tokens asked for against its per-minute limit, so a
    6000-token answer budget made big prompts fail with HTTP 413 ('Limit 8000, Requested 9500'; runs #710/#713).
    Returns a smaller answer budget that fits, a short wait for a 429 ('try again in 7.5s'), or None."""
    m = re.search(r"Limit (\d+), Requested (\d+)", text)
    if m and "tokens" in text:
        smaller = max_tokens - (int(m.group(2)) - int(m.group(1))) - 200
        return ("tokens", smaller) if smaller >= 1500 else None  # under 1500: not even one post fits
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", text)
    if m:
        wait = int(m.group(1) or 0) * 60 + float(m.group(2))
        return ("wait", wait + 1) if wait <= 20 else None
    return None


def _groq(prompt, max_tokens=6000):
    last = None
    for m in _groq_models():
        strict, fixes = True, 0
        while True:
            body = {"model": m, "temperature": 0.7, "max_tokens": max_tokens,
                    "messages": [{"role": "user", "content": prompt + ("" if strict else "\nReply with the JSON only.")}]}
            if strict:
                body["response_format"] = {"type": "json_object"}
            r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                              headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"}, json=body, timeout=90)
            if r.status_code == 200:
                print(f"[ai] Groq model used: {m}{'' if strict else ' (plain mode)'}")
                return r.json()["choices"][0]["message"]["content"]
            last = f"Groq {m} HTTP {r.status_code}: {r.text[:160]}"
            print(f"[ai] {last}")
            if strict and "json_validate_failed" in r.text:  # strict JSON mode rejected a long answer: plain mode
                strict = False
                continue
            fix = _groq_fix(r.text, max_tokens) if r.status_code in (413, 429) and fixes < 2 else None
            if not fix:
                break
            fixes += 1
            if fix[0] == "tokens":
                max_tokens = fix[1]
                print(f"[ai] Groq {m}: asking for a shorter answer ({max_tokens} tokens) so the request fits")
            else:
                print(f"[ai] Groq {m}: per-minute limit, waiting {fix[1]:.0f} s")
                time.sleep(fix[1])
    raise RuntimeError(last)


_LIGHT = []  # the small Groq models that work, found once per run


def _light_models():
    """Small, fast Groq chat models, smallest first. Groq retires models (llama-3.1-8b-instant stopped working on
    11-27 and replies, duplicate checks and YouTube titles failed), so the list comes from Groq itself."""
    if not _LIGHT:
        small = ("8b-instant", "llama-3.1-8b", "gpt-oss-20b", "llama-4-scout", "qwen3-32b", "llama-3.3-70b")
        try:
            r = requests.get("https://api.groq.com/openai/v1/models",
                             headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"}, timeout=30)
            found = [m["id"] for m in r.json().get("data", []) if m.get("active", True)]
            _LIGHT.extend(sorted((m for m in found if any(k in m.lower() for k in small)),
                                 key=lambda m: next(i for i, k in enumerate(small) if k in m.lower())))
        except Exception as e:
            print(f"[ai] could not list Groq models: {e}")
        if not _LIGHT:
            _LIGHT.extend(["llama-3.1-8b-instant", "openai/gpt-oss-20b"])
    return _LIGHT[:3]


def _light(prompt):
    """Small, fast Groq model with its own (much bigger) rate limit: for short jobs like comment replies,
    so they never use up the quota the posts need."""
    if not config.GROQ_API_KEY:
        raise RuntimeError("no Groq key")
    last = None
    for m in _light_models():
        r = requests.post("https://api.groq.com/openai/v1/chat/completions", timeout=60,
                          headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"},
                          json={"model": m, "temperature": 0.7, "max_tokens": 2000,
                                "response_format": {"type": "json_object"},
                                "messages": [{"role": "user", "content": prompt}]})
        if r.status_code == 200:
            return r.json()["choices"][0]["message"]["content"]
        last = f"Groq light {m} HTTP {r.status_code}: {r.text[:120]}"
    raise RuntimeError(last)


def _cloudflare_text(prompt):
    """Last backup writer: Cloudflare Workers AI (free daily allowance, separate from Gemini and Groq)."""
    acc, tok = os.getenv("CF_ACCOUNT_ID", "").strip(), os.getenv("CF_API_TOKEN", "").strip()
    if not acc or not tok:
        raise RuntimeError("no Cloudflare keys")
    r = requests.post(f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/meta/llama-3.3-70b-instruct-fp8-fast",
                      headers={"Authorization": f"Bearer {tok}"}, timeout=120,
                      json={"messages": [{"role": "user", "content": prompt + "\nReply with the JSON only."}],
                            "max_tokens": 6000, "temperature": 0.7})
    if r.status_code != 200:
        raise RuntimeError(f"Cloudflare HTTP {r.status_code}: {r.text[:120]}")
    out = (r.json().get("result") or {}).get("response")
    if isinstance(out, (dict, list)):
        out = json.dumps(out)
    print("[ai] Cloudflare model used: llama-3.3-70b")
    return out or ""


def _writers(job="write"):
    """The big writers in order (GitHub Models was retired on 2026-07-30). New posts: Gemini first. Rewriting: Mistral
    first, Gemini's small daily quota is for new posts. Scoring: Groq first, so nobody marks their own script."""
    on = {_gemini: config.GEMINI_API_KEY, _mistral: os.getenv("MISTRAL_API_KEY", "").strip(), _groq: config.GROQ_API_KEY,
          _cloudflare_text: os.getenv("CF_ACCOUNT_ID") and os.getenv("CF_API_TOKEN")}
    order = {"write": (_gemini, _mistral, _groq, _cloudflare_text), "rewrite": (_mistral, _gemini, _groq, _cloudflare_text),
             "score": (_groq, _mistral, _gemini, _cloudflare_text)}[job]
    return [e for e in order if on[e]]


def write_posts(candidates, already_posted, n, performance="", special=""):
    engines = _writers()
    if not engines:
        raise RuntimeError("No AI key found. Add GEMINI_API_KEY (or GROQ_API_KEY) in GitHub Secrets.")
    for attempt in range(2):
        if attempt:  # every engine busy (per-minute limits): wait for the limits to reset, then once more
            print("[ai] all AI engines busy -> waiting 65 s and trying again")
            time.sleep(65)
        # if a long answer fails, ask for a single post; then a SHORTER prompt (fewer topics), because Groq
        # refuses big requests with HTTP 413 (runs #710/#713 on 12-06 crashed that way when Cloudflare was used up)
        # last try: the compact prompt (4 topics, short reports) - a dict, so no try is made twice
        tries = {(n, len(candidates), False): candidates, (1, len(candidates), False): candidates,
                 (1, min(4, len(candidates)), True): candidates[:4]}
        for (size, _, compact), cands in tries.items():
            prompt = build_prompt(cands, already_posted, size, performance, special, compact)
            for engine in engines:
                try:
                    posts = _parse(engine(prompt))
                    if posts:
                        return posts[:size]
                except Exception as e:
                    print(f"[ai] {engine.__name__} error: {str(e)[:200]}")
    raise RuntimeError("AI could not write any post.")


_EMOTION = {"last": None}


def judge_image(img, headline, broll=False, ai=False, story="", thing=""):
    """Judge a photo (see _judge_image). Also keeps how expressive the person's face is in img.info["emotion"]
    (0-10, from the same answer, no extra call), so the Reel cover can take the most striking face."""
    _EMOTION["last"] = None
    res = _judge_image(img, headline, broll, ai, story, thing)
    if res is not None and _EMOTION["last"] is not None:
        try:
            img.info["emotion"] = _EMOTION["last"]
        except Exception:
            pass
    return res


def _judge_image(img, headline, broll=False, ai=False, story="", thing=""):
    """Ask Gemini (vision) how well a background photo fits the headline and how good it looks.
    broll=True: a stock video frame used as B-roll, judged on theme and mood, not on showing the exact story.
    ai=True: an AI-generated picture, which must also pass for a real photo.
    story: the picture is ONE scene of a Reel about this; headline is then the spoken line. Without it the judge saw only
    'I tried it; it felt impressive' and threw out every real Cybercab photo for having no face (dry run 973).
    thing: the Wikipedia article the photo comes from.
    Returns (relevance 0-10, quality 0-10, face_y 0-1 or None), or None if no judge is available."""
    if not config.GEMINI_API_KEY and not config.GROQ_API_KEY:
        return None
    import base64, io
    small = img.copy()
    small.thumbnail((768, 768))
    buf = io.BytesIO()
    small.convert("RGB").save(buf, "JPEG", quality=85)
    if story:
        task = (f'This picture fills the screen for two seconds in a news Reel about: "{story}".\n'
                f'The voice then says: "{headline}". It is ONE of several scenes, so it does NOT need a person or a face.\n'
                + (f'The photo comes from the Wikipedia article "{thing}".\n' if thing else "") +
                "relevance: 0-10, does it clearly show the real product, vehicle, machine, place, person or event that the "
                "story or this line is about? 8-10 = shows it clearly. Give 0-3 when a viewer would wonder what it has to "
                "do with the story, when it shows a different product or person, when it is mainly words, a logo, a title "
                "card or abstract graphics, when it is a cartoon, drawing, animation or green screen, or when it is only sky, "
                "water, clouds or empty scenery. Give at most 4 to a stock model who just poses, thinks or looks at a "
                "phone.\n")
    elif broll:
        task = (f'A frame of stock video footage that a viral news page may use as B-roll in a Reel about: "{headline}".\n'
                "Stock footage never shows the real people or the exact event; judge it like a video editor.\n"
                "relevance: 0-10, does it fit the story's theme, setting and mood (e.g. any campus crowd for a student "
                "story, any stadium for a football story)? Give 0-3 only if it is unrelated, misleading or shows a "
                "different well-known person.\n")
    else:
        task = (f'A Facebook news page will use this photo as the background of a poster with the headline: "{headline}".\n'
                "Score it like a strict photo editor of a big viral news page.\n"
                "relevance: 0-10, does the photo clearly match the story (its person, sport, place, product or event)?\n")
    if ai:
        task += ("This picture was made by AI. Look for what gives it away: waxy skin, wrong hands or faces, melted or "
                 "impossible objects, garbled letters, a glossy 3D-render or painted look, unreal light or colors. If a "
                 "normal viewer would notice it is not a real photo, quality must be 4 or less.\n")
    prompt = (task +
              "quality: 0-10, is it sharp, well lit, professional and eye-catching (not blurry, dull, amateur or cluttered)?\n"
              "face_y: vertical position of the centre of the main person's face, from 0.0 (top edge of the photo) "
              "to 1.0 (bottom edge), or -1 if no face is clearly visible. Only a real living person in front of the camera "
              "counts: -1 for a book cover, poster, phone screen, drawing, statue, wax figure, mask or silhouette.\n"
              "emotion: 0-10, how strong and readable the main person's facial expression is (surprise, anger, big "
              "smile, intense stare = high; neutral, eyes closed, face tiny or turned away = low; 0 if no face).\n"
              'Reply JSON only: {"relevance": n, "quality": n, "face_y": n, "emotion": n, "why": "few words"}')
    b64 = base64.b64encode(buf.getvalue()).decode()
    for m in (_gemini_models()[:2] if config.GEMINI_API_KEY else []):
        if _GEMINI["down"]:
            break
        try:
            r = requests.post(f"{GEMINI_BASE}/models/{m}:generateContent",
                              headers={"x-goog-api-key": config.GEMINI_API_KEY, "Content-Type": "application/json"},
                              json={"contents": [{"parts": [
                                  {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
                                  {"text": prompt}]}],
                                    "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}},
                              timeout=25)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            parts = r.json()["candidates"][0]["content"]["parts"]
            data = json.loads("".join(p.get("text", "") for p in parts if not p.get("thought")))
            return _score(data)
        except Exception as e:
            print(f"[judge] {m} failed: {str(e)[:120]}")
            _gemini_failed(e)
    res = _groq_judge(b64, prompt)
    if res is None and not _CF_JUDGE["down"]:
        # 12-07: up to ~100 judged images per Reel used up Cloudflare's free 10,000 daily neurons by mid-day (the
        # voice and backup writer then had none). A 384 px picture costs about a quarter of the 768 px one and is
        # still plenty to tell whether a photo fits.
        tiny = img.copy()
        tiny.thumbnail((384, 384))
        buf = io.BytesIO()
        tiny.convert("RGB").save(buf, "JPEG", quality=80)
        res = _cloudflare_judge(base64.b64encode(buf.getvalue()).decode(), prompt)
    return res


_CF_JUDGE = {"down": False}  # Cloudflare's daily quota used up: no more vision calls this run
_GROQ_VISION = []  # the Groq vision models, looked up once per run


def _score(data):
    if isinstance(data, list):
        data = data[0]
    print(f"[judge] relevance {data.get('relevance')}/10, quality {data.get('quality')}/10, "
          f"face {data.get('face_y')} - {data.get('why', '')}")
    try:
        _EMOTION["last"] = float(data.get("emotion"))
    except (TypeError, ValueError):
        pass
    try:
        face = float(data.get("face_y"))
        face = face if 0 <= face <= 1 else None
    except (TypeError, ValueError):
        face = None
    return float(data.get("relevance", 0)), float(data.get("quality", 0)), face


def _groq_judge(b64, prompt):
    """Backup judge when Gemini is busy (503): a Groq vision model (Llama 4)."""
    if not config.GROQ_API_KEY:
        return None
    if not _GROQ_VISION:  # looked up once per run (it was asked before every single picture)
        try:
            r = requests.get("https://api.groq.com/openai/v1/models",
                             headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"}, timeout=30)
            _GROQ_VISION.extend(m["id"] for m in r.json().get("data", [])
                                if any(k in m["id"].lower() for k in ("llama-4", "vision", "scout", "maverick", "-vl")))
        except Exception as e:
            print(f"[judge] could not list Groq models: {str(e)[:100]}")
        print(f"[judge] Groq vision models: {', '.join(_GROQ_VISION) or 'none -> Groq cannot judge pictures'}")
        _GROQ_VISION.append(None)  # marks 'looked up'
    models = [m for m in _GROQ_VISION if m]
    for m in models[:2]:
        try:
            r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                              headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"}, timeout=60,
                              json={"model": m, "temperature": 0, "response_format": {"type": "json_object"},
                                    "messages": [{"role": "user", "content": [
                                        {"type": "text", "text": prompt},
                                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]}]})
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:150]}")
            return _score(json.loads(r.json()["choices"][0]["message"]["content"]))
        except Exception as e:
            print(f"[judge] Groq {m} failed: {e}")
    return None


def _cloudflare_judge(b64, prompt):
    """Second backup judge: Llama 4 Scout (vision) on Cloudflare Workers AI (same free account as the images)."""
    import os
    acc, tok = os.getenv("CF_ACCOUNT_ID", "").strip(), os.getenv("CF_API_TOKEN", "").strip()
    if not acc or not tok:
        return None
    try:
        r = requests.post(
            f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/meta/llama-4-scout-17b-16e-instruct",
            headers={"Authorization": f"Bearer {tok}"}, timeout=90,
            json={"temperature": 0, "max_tokens": 200, "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]}]})
        res = (r.json().get("result") or {}).get("response")
        if r.status_code != 200 or res is None:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:150]}")
        if isinstance(res, str):
            res = json.loads(re.search(r"\{.*\}", res, re.S).group(0))
        return _score(res)
    except Exception as e:
        print(f"[judge] Cloudflare vision failed: {str(e)[:160]}")
        if "daily free allocation" in str(e) or "HTTP 429" in str(e):
            _CF_JUDGE["down"] = True
            print("[judge] Cloudflare quota used up -> no Cloudflare judge for the rest of this run")
        return None


def same_story(headline, recent):
    """Is this the same story as one the page already posted, even in other words ('teases next-gen Roadster' =
    'unveils flying Tesla car')? Asks the small AI. Returns the old headline, or '' (also when the AI is busy)."""
    if not recent:
        return ""
    lines = "\n".join(f"{i}. {h}" for i, h in enumerate(recent, 1))
    prompt = (f'NEW headline: "{headline}"\n\nHeadlines already posted:\n{lines}\n\n'
              "Is the NEW headline about the SAME news event, the same product/announcement, or the same storyline as "
              "one of the posted ones, even if worded differently or from another side (a reaction to it, a "
              "follow-up, the other person in the same clash - e.g. 'Putin calls Musk a genius over Starlink' and "
              "'SpaceX retreats as Putin criticizes Musk' are the same)? Clearly different events about the same "
              "person are NOT the same. "
              'Reply JSON: {"same": 0} if none, or {"same": n} with the number of the matching headline.')
    try:
        n = int(_parse_json(_light(prompt)).get("same", 0) or 0)
    except Exception as e:
        print(f"[ai] same-story check skipped: {str(e)[:100]}")
        return ""
    return recent[n - 1] if 1 <= n <= len(recent) else ""


def _ask(prompt, job="rewrite"):
    """One JSON answer from the big writers (see _writers), or None when all are busy."""
    for engine in _writers(job):
        try:  # a score is short: asking Groq for less room keeps it inside its per-minute limit
            data = _parse_json(engine(prompt, 2500) if job == "score" and engine in (_groq, _mistral) else engine(prompt))
            data = data[0] if isinstance(data, list) and data else data
            if isinstance(data, dict):
                return data
        except Exception as e:
            print(f"[editor] {engine.__name__} error: {str(e)[:150]}")
    return None


def _first_sentence(text):
    return re.split(r"(?<=[.!?])\s+", str(text).strip(), maxsplit=1)[0]


def _swap_hook(post, hook):
    """Another opening sentence for the script; the scene list must keep the exact words of the narration."""
    old, scenes = _first_sentence(post["voiceover"]), post.get("scenes") or []
    if not hook or hook == old or (scenes and str(scenes[0].get("line", "")).strip() != old):
        return post
    new = dict(post, voiceover=hook + post["voiceover"].strip()[len(old):])
    if scenes:
        new["scenes"] = [dict(scenes[0], line=hook)] + scenes[1:]
    return new


def _best_hook(post, hooks, facts):
    """Three openings are written for every rewritten script; the editor picks the one that stops a scroller."""
    first = _first_sentence(post["voiceover"])
    hooks = [first] + [h for h in (str(h).strip() for h in hooks if isinstance(h, str)) if h != first
                       and 3 <= len(h.split()) <= 12 and h[-1:] in ".!?"][:3]
    if len(hooks) < 2:
        return post
    data = _ask("You are the strict editor of a viral US news page. These are openings for the same 15-second Reel:\n"
                + "\n".join(f"{i}. {h}" for i, h in enumerate(hooks, 1))
                + f"\n\nThe rest of the script: {post['voiceover'].strip()[len(first):]}\n\nFACTS (the only true information):\n{facts}\n\n"
                "Pick the ONE that best stops a scroller within 2 seconds (famous name, big number, clash), says nothing the "
                'FACTS do not say, and leads into the rest. Reply JSON only: {"best": number}', "score")
    try:
        pick = hooks[int(data["best"]) - 1] if 1 <= int(data["best"]) <= len(hooks) else first
    except (TypeError, ValueError, KeyError):
        return post
    print(f"[editor] best of {len(hooks)} openings: {pick}")
    return _swap_hook(post, pick)


_QUOTED = re.compile(r'["\u201c][^"\u201c\u201d]*["\u201d]|(?<!\w)[\'\u2018][^\'\u2018\u2019]{3,}[\'\u2019](?!\w)')
_OWN_VOICE = re.compile(r"(?<!War )(?<!Phase )(?<!Part )\bI(?:['\u2019](?:m|ve|d|ll))?\s+[a-z]|\b[Mm]y\s+[a-z]|"
                        r"\b[Ww]e(?:['\u2019]ve)?\s+(?:just\s+)?(?:tried|tested|drove|rode|visited|asked|bought|spoke|interviewed)\b")


def own_voice(post):
    """The page speaking as if it did something itself ('I tried it'), outside quotes: that is a reporter's experience
    and false in the page's mouth (dry run 973). Returns the words found, or ''."""
    for k in ("headline", "voiceover", "caption"):
        m = _OWN_VOICE.search(_QUOTED.sub(" ", str(post.get(k) or "").replace("*", "")))
        if m:
            return m.group(0)
    return ""


def _review(post, facts, reel=True, long=False):
    length = "28-second life-story Reel script" if long else "15-second Reel script"
    prompt = (f"You are the strict editor of a viral US news page (like Pubity or Pop Base). Score this "
              f"{length if reel else 'photo post'}.\n\nFACTS (the only true information):\n{facts}\n\n"
              f"POST:\nheadline: {post['headline'].replace('*', '')}\n"
              f"narration: {post.get('voiceover', '')}\ncaption: {post.get('caption', '')}\n\n"
              "Score 0-10 each, be harsh (8 = as good as the best viral pages):\n"
              "hook: does the first spoken sentence (also shown as subtitles) make a scroller STOP within 2 seconds (a shocking true "
              "fact, a big number, a clash, a famous name)? Give 6 or less when it is vague or slow to the point "
              "(e.g. 'Big news about Elon Musk today.') or names no concrete product, dollar figure or clash in its "
              "first 8 words; this page's hits opened like 'Elon Musk lost $450 billion in two days.'\n"
              "clarity: would any viewer aged 18-65 who never heard of this story fully understand what happened and "
              "why it matters, at first listen (plain words, no slang, who/what explained)?\n"
              "sense: does every sentence make sense, follow from the one before, and carry a real fact (no vague "
              "filler like 'this is huge' or 'people are talking')?\n"
              "facts: does the headline, narration and caption say EXACTLY what the FACTS say, with the same strength? "
              "Give 0-4 for any invented or changed fact: 'offers buyouts' written as 'fires', 'plans' as 'launches', "
              "a claim or rumour stated as confirmed, 'could' as 'will', wrong numbers or names. A specific claim the "
              "FACTS do not state counts as invented even when it sounds likely ('played a match' written as 'scored a "
              "goal'): never more than 4 then.\n"
              'Reply JSON only: {"hook": n, "clarity": n, "sense": n, "facts": n, '
              '"problems": "exactly what is weak, in one or two sentences"}')
    data = _ask(prompt, "score")
    if not isinstance(data, dict):
        return None, ""
    try:  # photo posts: only the facts count (the narration is not used)
        score = min(float(data.get(k, 0)) for k in (("hook", "clarity", "sense", "facts") if reel else ("facts",)))
    except (TypeError, ValueError):
        return None, ""
    said = own_voice(post)
    if said:
        score = min(score, 3)
        data["problems"] = (f"It says '{said}...' as if the page did this itself: name the reporter or reviewer who did. "
                            + str(data.get("problems", "")))
    print(f"[editor] {score:.0f}/10 (hook {data.get('hook')}, clarity {data.get('clarity')}, sense {data.get('sense')}, "
          f"facts {data.get('facts')}) - {data.get('problems', '')}")
    return score, str(data.get("problems", ""))


def edit_reel(post, facts, reel=True, long=False):
    """A strict AI editor scores the post (Reels: hook, clarity, sense, facts; photos: facts) and has it rewritten,
    up to twice, when it is weak or not accurate. long = a 25-30 second life-story Reel (60-72 words). Returns (score
    0-10, post); score None means no editor was available, so the post is used as it is."""
    score, problems = _review(post, facts, reel, long)
    for _ in range(2):
        if score is None or score >= 8:
            break
        new = _rewrite(post, problems, facts, long)
        if new is None:
            break
        if reel:
            hooks = new.pop("_hooks", [])
            new = _best_hook(new, hooks, facts)
        new.pop("_hooks", None)
        print(f"[editor] rewritten: {new['headline']} | {new['voiceover']}")
        score2, problems2 = _review(new, facts, reel, long)
        if score2 is None:
            return score, new
        if score2 >= score:
            score, post, problems = score2, new, problems2
    return score, post


def _rewrite(post, problems, facts, long=False):
    """The script written again so it fixes the editor's problems, or None when no writer answered."""
    keys = ("headline", "voiceover", "scenes", "first_comment", "caption")
    old = json.dumps({k: post.get(k) for k in keys}, ensure_ascii=False)
    prompt = (f"You write Reels for a viral US news page (like Pubity or Pop Base). The editor rejected this "
              f"{'28-second life-story' if long else '15-second'} Reel script:\n{old}\n\nEDITOR: {problems}\n\nFACTS (the only true information):\n{facts}\n\n"
              "Rewrite it so it fixes every problem. Rules:\n"
              "- headline: 6-10 words, sentence case, famous name first, the most shocking TRUE angle, it must say "
              "what happened on its own; wrap the 1-3 most striking words in *asterisks*.\n"
              + ("- voiceover: 60-72 words, 7-9 short sentences (max 10 words each): " if long else
                 "- voiceover: 30-36 words, 4-5 short sentences (max 10 words each): ") +
              "HOOK (max 8 words, the most "
              "shocking true fact with the name, naming the concrete product, dollar figure or clash; never a slow "
              "opener like 'Big news today'), the STORY in concrete facts (numbers, dates, who said what), the "
              "TWIST (the most surprising true detail or what it means for the viewer), then ONE short question. "
              "Every sentence carries a real fact; no vague filler; no follow request; plain words, no emoji.\n"
              + ("- scenes: 8-10" if long else "- scenes: 4-6") + " items covering the new voiceover in order, each {\"line\": exact words of the "
              "voiceover, \"wiki\": exact English Wikipedia article title of the real thing, other person, place or "
              "event the line is about (not the main person; empty if none), \"query\": 2-4 word stock video search naming the real thing (e.g. 'Starship rocket launch'), never generic filler, "
              "showing exactly that line, \"photo\": 2-4 word search for a real photo of the thing named}; no "
              "person names in query or photo.\n"
              "- Audience: every American adult aged 18-65 (most viewers today are 40-65): plain, clear words, no "
              "slang, but exciting and modern; the question asks for their opinion or experience in a few words.\n"
              "- first_comment: one short opinion question answerable in ONE word, a 'Yes or No' or 'this or that' "
              "choice (max 12 words, 1 emoji), e.g. 'Yes or No: would you ride in a Cybercab? 👇'.\n"
              "- caption: 80-140 words, first line a strong hook with 1-2 emojis, short paragraphs, only the FACTS, "
              "ends with ONE natural question; no engagement bait ('share this', 'tag a friend', 'like if').\n"
              "- Never write I, my or we as the page's own voice: when the FACTS say 'I tried it', name who did ('A "
              "reviewer tried it').\n"
              "- Use ONLY the FACTS, with the same strength: 'offers buyouts' is not 'fires', 'plans' is not "
              "'launches', claims stay claims, 'could' is not 'will'. Facebook-safe wording.\n"
              'Reply JSON only with the keys "headline", "voiceover", "scenes", "first_comment", "caption", and "hooks": 3 '
              "other opening sentences for the voiceover (max 8 words each, each a different true angle: the number, "
              "the clash, the surprise).")
    data = _ask(prompt)
    if not isinstance(data, dict) or not str(data.get("voiceover", "")).strip() or not str(data.get("headline", "")).strip():
        print("[editor] rewrite failed -> keeping the first version")
        return None
    new = dict(post, _hooks=data["hooks"] if isinstance(data.get("hooks"), list) else [])
    new["headline"], new["voiceover"] = str(data["headline"]).strip(), str(data["voiceover"]).strip()
    scenes = [s for s in (data.get("scenes") or []) if isinstance(s, dict) and str(s.get("line", "")).strip()]
    new["scenes"] = scenes if len(scenes) >= 2 else []
    if str(data.get("first_comment", "")).strip():
        new["first_comment"] = str(data["first_comment"]).strip()
    if len(str(data.get("caption", "")).split()) >= 40:  # same clean-up as a freshly written post
        new["caption"] = BAIT.sub("", str(data["caption"]).replace("*", "")).strip()
    return new
