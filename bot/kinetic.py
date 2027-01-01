"""Kinetic Reel style (owner, 2027-01-01: "future Reels should look like this demo").

Same story, voice, pictures and Hype Atlas colours as before; what changes is how the Reel moves:
  - the spoken words pop in one by one and build up into a big stacked line, the key words large and yellow
  - the person is cut out of the opening photo, with a big word or year standing behind them on the brand gradient
  - numbers count up; a 'fail' word turns the scene pink-orange; a gradient wipe joins some scenes; soft hits and whooshes
  - photos fill the whole 1080x1920 screen (no blurred bands)
Text stays above y=1330: Facebook covers the bottom of a Reel with the caption and buttons.
REEL_STYLE=classic brings the old look back, and any error here falls back to it by itself (reel.make_reel).
"""
import os
import re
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
        if big and m and float(m[2].replace(",", "") + (m[3] or "")) > 3:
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

    def sound(self, path):
        """Soft whooshes on the wipes and low hits on the key words (made here, no licence needed)."""
        import numpy as np
        sr = 44100
        o = np.zeros(int(self.duration * sr) + sr, np.float32)
        rng = np.random.default_rng(7)

        def put(at, s):
            k = max(0, int(at * sr))
            s = s[: max(0, len(o) - k)]
            o[k:k + len(s)] += s
        x = np.arange(int(.6 * sr)) / sr
        boom = .30 * np.sin(2 * np.pi * (48 * x + 9 * (1 - np.exp(-x * 18)))) * np.exp(-x * 8)
        y = np.arange(int(.4 * sr)) / sr / .4
        noise = np.convolve(rng.uniform(-1, 1, len(y)), np.ones(14) / 14, "same")
        whoosh = .28 * noise * np.sin(np.pi * y) ** 2
        for t in self.wipes:
            put(t - .2, whoosh)
        last = -9
        for _, end, words in self.screens:
            for w in words:
                if w.big and w.t - last > 1.2 and w.t < end:
                    put(w.t, boom)
                    last = w.t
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
        top = Image.alpha_composite(shade, reel._header_layer(self.post))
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
            frame.paste(top, (0, 0), top)
            if t < self.follow_at:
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
