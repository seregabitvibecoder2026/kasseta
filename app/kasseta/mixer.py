"""Local playlist generation.

Model mix (an optional local LLM service, entirely on this machine):
  1) the model gets a summary of the library - genres, artists, years (no file paths) - and the request,
     and answers JSON by schema: which artists/genres/words to use, years, language, a name;
  2) Kasseta scores every track against that plan and collects candidates;
  3) (careful mode) the model picks the requested number of candidates and orders them.
The model's answer is data only: names are matched against the library, numbers only from the shown list.
Without the model: "Similar Tracks" (artist/genre/years) and a plain word match.
"""
import random
import re
from collections import Counter

from PyQt6.QtCore import QObject, pyqtSignal

from .library import norm

CYR = re.compile(r"[а-яё]", re.I)
MAX_ARTISTS = 220
MAX_CANDIDATES = 90


def lang(t):
    s = (t.get("title") or "") + (t.get("artist") or "")
    return "ru" if CYR.search(s) else "en"


def clip(s, n):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def split_genres(g):
    return [x for x in (norm(p) for p in re.split(r"[;,/|]", g or "")) if x]


def passport(tracks):
    """Сводка медиатеки для нейронки: стабильная (одна и та же для разных запросов → кэш промпта)."""
    genres, artists, years = Counter(), Counter(), []
    for t in tracks:
        for g in split_genres(t.get("genre")):
            genres[g] += 1
        if t.get("artist"):
            artists[clip(t["artist"], 40)] += 1
        if t.get("year"):
            years.append(t["year"])
    ru = sum(1 for t in tracks if lang(t) == "ru")
    lines = [f"Tracks: {len(tracks)}; with Cyrillic titles: {ru}."]
    if years:
        lines.append(f"Years: {min(years)}-{max(years)}.")
    if genres:
        lines.append("Genres (track count): " + ", ".join(f"{g} ({n})" for g, n in genres.most_common(60)))
    else:
        lines.append("No genre tags.")
    top = artists.most_common(MAX_ARTISTS)
    lines.append("Artists (track count): " + "; ".join(f"{a} ({n})" for a, n in top))
    if len(artists) > MAX_ARTISTS:
        lines.append(f"...and {len(artists) - MAX_ARTISTS} more artists with 1-2 tracks.")
    return "\n".join(lines)


PLAN_SYSTEM = """You pick music ONLY from the user's local library, summarized below.
Turn the user's request into a selection plan:
- artists: artists from the summary that fit (spell them exactly as in the summary; may be empty);
- genres: genres from the summary (may be empty);
- keywords: words that may appear in track or album titles (any language);
- year_from / year_to: years (0 if it does not matter);
- language: "ru", "en" or "any";
- name: a short playlist name (2-5 words) in the language of the request;
- explain: one sentence on why.
Use what you know about these artists to judge which ones fit the mood.

Library summary:
{passport}"""

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "artists": {"type": "array", "items": {"type": "string"}, "maxItems": 40},
        "genres": {"type": "array", "items": {"type": "string"}, "maxItems": 15},
        "keywords": {"type": "array", "items": {"type": "string"}, "maxItems": 12},
        "year_from": {"type": "integer"},
        "year_to": {"type": "integer"},
        "language": {"type": "string", "enum": ["ru", "en", "any"]},
        "explain": {"type": "string"},
    },
    "required": ["name", "artists", "genres", "keywords", "year_from", "year_to", "language", "explain"],
}

ORDER_SYSTEM = """You are sequencing a playlist. From the candidate list pick exactly {n} tracks (or all of them
if there are fewer) that fit the request and put them in a good order: smooth changes of mood and tempo,
avoid the same artist twice in a row when possible. Use only numbers from the list."""


def order_schema(n):
    return {"type": "object", "properties": {"order": {"type": "array", "items": {"type": "integer"},
                                                       "maxItems": n}}, "required": ["order"]}


def matches(needle, hay):
    """Мягкое совпадение имён: «кизару» не найдёт «kizaru», но «Kizaru» найдёт «kizaru feat. Big Baby Tape»."""
    if not needle or not hay:
        return False
    return needle == hay or (len(needle) >= 3 and needle in hay) or (len(hay) >= 4 and hay in needle)


def score(t, plan):
    s = 0.0
    a = norm(t.get("artist")) + " / " + norm(t.get("albumartist"))
    if any(matches(x, a) for x in plan["artists"]):
        s += 4
    gs = split_genres(t.get("genre"))
    if gs and any(matches(pg, g) for pg in plan["genres"] for g in gs):
        s += 2.5
    text = norm(t.get("title")) + " " + norm(t.get("album"))
    s += min(2, sum(1 for k in plan["keywords"] if len(k) >= 3 and k in text))
    y = t.get("year") or 0
    if y and (plan["year_from"] or plan["year_to"]):
        lo, hi = plan["year_from"] or 0, plan["year_to"] or 9999
        s += 1 if lo <= y <= hi else -3
    if plan["language"] in ("ru", "en"):
        s += 0.8 if lang(t) == plan["language"] else -2.5
    return s


def diversify(tracks, per_artist=3, favour=()):
    """Не больше per_artist треков одного исполнителя (если его не просили отдельно) и не подряд."""
    cnt, out = Counter(), []
    for t in tracks:
        a = norm(t.get("artist"))
        lim = per_artist * 3 if any(matches(f, a) for f in favour) else per_artist
        if cnt[a] < lim:
            cnt[a] += 1
            out.append(t)
    res = []
    pool = out[:]
    while pool:
        for i, t in enumerate(pool):
            if not res or norm(res[-1].get("artist")) != norm(t.get("artist")) or i == len(pool) - 1:
                res.append(pool.pop(i))
                break
    return res


def pick(tracks, plan, count, rng=random):
    scored = [(score(t, plan) + rng.random() * 1.2, t) for t in tracks]
    good = [x for x in scored if x[0] > 1.0]
    good.sort(key=lambda x: -x[0])
    return [t for _, t in good], diversify([t for _, t in good], favour=plan["artists"])[:count]


def similar(seed, tracks, count=40, counts=None, rng=random):
    """Быстрый микс без нейронки: похожее на трек (исполнитель, жанр, годы, язык)."""
    sa, sg, sy, sl = norm(seed.get("artist")), set(split_genres(seed.get("genre"))), seed.get("year") or 0, lang(seed)
    out = []
    for t in tracks:
        if t["path"] == seed["path"]:
            continue
        s = rng.random() * 1.5
        if matches(sa, norm(t.get("artist"))):
            s += 3
        if sg and sg & set(split_genres(t.get("genre"))):
            s += 3
        if sy and t.get("year") and abs(t["year"] - sy) <= 5:
            s += 1
        s += 1 if lang(t) == sl else -1
        if counts:
            s += min(1.0, (counts.get(t["path"], 0)) / 10)
        out.append((s, t))
    out.sort(key=lambda x: -x[0])
    return [seed] + diversify([t for _, t in out[:count * 3]], per_artist=4)[:count - 1]


def words_mix(request, tracks, count):
    """Без нейронки: слова запроса ищем в исполнителях, жанрах, названиях."""
    ws = [w for w in re.findall(r"\w{3,}", norm(request)) if not w.isdigit()]
    stems = [w[:max(4, len(w) - 2)] for w in ws]
    plan = {"artists": ws, "genres": stems, "keywords": stems, "year_from": 0, "year_to": 0,
            "language": "ru" if any(x in norm(request) for x in ("русск", "russian")) else "any"}
    return pick(tracks, plan, count)[1]


def parse_json(text):
    import json
    text = (text or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("the model did not answer with JSON")
    return json.loads(m.group(0))


class AiMix(QObject):
    progress = pyqtSignal(str)
    done = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, bridge, tracks, request, count, careful):
        super().__init__()
        self.bridge, self.tracks, self.request = bridge, tracks, request.strip()[:500]
        self.count, self.careful = max(5, min(100, count)), careful
        self.rid = None
        self.cancelled = False
        self.plan = None
        self.candidates = []

    def start(self):
        if not self.tracks:
            self.failed.emit("The library is empty. Add a music folder first.")
            return
        self.progress.emit("Summarizing the library…")
        msgs = [{"role": "system", "content": PLAN_SYSTEM.format(passport=passport(self.tracks))},
                {"role": "user", "content": f"Request: \"{self.request}\". Number of tracks: {self.count}."}]
        self.rid = self.bridge.request({"t": "llm", "messages": msgs, "schema": PLAN_SCHEMA, "max_tokens": 700,
                                        "temperature": 0.6}, self._plan_done, self._progress)

    def cancel(self):
        self.cancelled = True
        self.bridge.send({"t": "llm-cancel"})

    def _progress(self, msg):
        if not self.cancelled:
            self.progress.emit(msg.get("text") or "")

    def _plan_done(self, msg):
        if self.cancelled:
            return
        if not msg.get("ok"):
            self.failed.emit(msg.get("error") or "no answer from the model")
            return
        try:
            j = parse_json(msg.get("content"))
            known_genres = {g for t in self.tracks for g in split_genres(t.get("genre"))}
            plan = {
                "name": clip(str(j.get("name") or self.request), 60),
                "artists": [norm(str(a)) for a in (j.get("artists") or [])][:40],
                "genres": [g for g in (norm(str(x)) for x in (j.get("genres") or [])[:15])
                           if any(matches(g, k) for k in known_genres) or not known_genres],
                "keywords": [norm(str(k)) for k in (j.get("keywords") or [])][:12],
                "year_from": int(j.get("year_from") or 0) if str(j.get("year_from") or 0).lstrip("-").isdigit() else 0,
                "year_to": int(j.get("year_to") or 0) if str(j.get("year_to") or 0).lstrip("-").isdigit() else 0,
                "language": j.get("language") if j.get("language") in ("ru", "en") else "any",
                "explain": clip(str(j.get("explain") or ""), 300),
            }
        except (ValueError, TypeError, AttributeError) as ex:
            self.failed.emit(f"could not read the model's answer: {ex}")
            return
        self.plan = plan
        cands, chosen = pick(self.tracks, plan, self.count)
        if not cands:
            # План ничего не нашёл (например, теги пустые) — пусть нейронка выбирает из случайной выборки
            cands = random.sample(self.tracks, min(MAX_CANDIDATES, len(self.tracks)))
            chosen = []
            if not self.careful:
                self.careful = True
        if not self.careful or len(cands) <= self.count and chosen:
            self._finish(chosen or cands[:self.count])
            return
        self.candidates = diversify(cands, per_artist=6, favour=plan["artists"])[:MAX_CANDIDATES]
        lines = [f"{i}. {clip(t.get('artist'), 40)} — {clip(t.get('title'), 60)}"
                 f" ({', '.join(x for x in (clip(t.get('genre'), 30), str(t.get('year') or '')) if x) or '—'})"
                 for i, t in enumerate(self.candidates, 1)]
        self.progress.emit(f"{len(self.candidates)} candidates. The model is choosing the order…")
        msgs = [{"role": "system", "content": ORDER_SYSTEM.format(n=self.count)},
                {"role": "user", "content": f"Request: \"{self.request}\".\nCandidates:\n" + "\n".join(lines)}]
        self.rid = self.bridge.request({"t": "llm", "messages": msgs, "schema": order_schema(self.count),
                                        "max_tokens": 8 * self.count + 40, "temperature": 0.5},
                                       self._order_done, self._progress)

    def _order_done(self, msg):
        if self.cancelled:
            return
        chosen = []
        if msg.get("ok"):
            try:
                seen = set()
                for i in parse_json(msg.get("content")).get("order") or []:
                    if isinstance(i, int) and 1 <= i <= len(self.candidates) and i not in seen:
                        seen.add(i)
                        chosen.append(self.candidates[i - 1])
            except (ValueError, TypeError, AttributeError):
                chosen = []
        if not msg.get("ok") and self.plan:
            self.plan["explain"] = (f"Not ordered by the model ({msg.get('error')}); best matches used. "
                                    + self.plan["explain"]).strip()
        if len(chosen) < self.count:          # добрать из кандидатов, если нейронка дала меньше
            have = {t["path"] for t in chosen}
            chosen += [t for t in self.candidates if t["path"] not in have][:self.count - len(chosen)]
        self._finish(chosen[:self.count])

    def _finish(self, tracks):
        if not tracks:
            self.failed.emit("Nothing in the library matched. Try describing it differently.")
            return
        self.done.emit({"name": self.plan["name"] if self.plan else self.request, "tracks": tracks,
                        "explain": self.plan["explain"] if self.plan else ""})
