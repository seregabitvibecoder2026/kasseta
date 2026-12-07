"""org.kasseta.Panel1 — what the Plasma panel widget talks to (same filtered D-Bus name as MPRIS).

Three calls, all JSON strings:
  State()               -> now playing, position, volume, spectrum levels
  Browse(kind, arg)     -> albums / album / search / queue / playlists
  Command(json)         -> play, pause, seek, play an album, show the window…
Everything coming in is validated here; track paths must be in the library."""
import json
import time

from PyQt6.QtCore import pyqtClassInfo, pyqtSlot
from PyQt6.QtDBus import QDBusAbstractAdaptor

from .covers import group_albums
from .library import norm

MAX_LIST = 400


def brief(t, **extra):
    return {"title": t.get("title") or "", "artist": t.get("artist") or "", "album": t.get("album") or "",
            "dur": round(t.get("duration") or 0), "path": t.get("path") or "", **extra}


@pyqtClassInfo("D-Bus Interface", "org.kasseta.Panel1")
class PanelAdaptor(QDBusAbstractAdaptor):
    def __init__(self, parent, win):
        super().__init__(parent)
        self.win = win
        self.search_results = []
        self.albums_cache = (None, [])

    # ------------------------------------------------------------- helpers
    def albums(self):
        tracks = self.win.library_tracks
        if self.albums_cache[0] is not tracks:
            self.albums_cache = (tracks, group_albums(tracks))
        return self.albums_cache[1]

    # ------------------------------------------------------------- D-Bus
    @pyqtSlot(result=str)
    def State(self):
        w = self.win
        w.panel_seen = time.time()
        t = w.current
        nxt = w.peek_next() if t else None
        st = {
            "v": 1, "active": bool(t), "playing": bool(t) and not w.engine.is_paused(),
            "title": (t or {}).get("title") or "", "artist": (t or {}).get("artist") or "",
            "album": (t or {}).get("album") or "", "path": (t or {}).get("path") or "",
            "pos": round(w.engine.time(), 2) if t else 0, "dur": round(w.duration or 0, 2),
            "vol": w.volume, "muted": w.muted, "shuffle": w.shuffle, "repeat": w.repeat,
            "cover": w.cover_rev if w.cover_saved else 0,
            "levels": w.engine.levels() if t else [], "vis": w.engine.vis,
            "next": brief(nxt) if nxt else None, "tracks": len(w.library_tracks),
            "window": w.isVisible(),
        }
        return json.dumps(st, ensure_ascii=False)

    @pyqtSlot(str, str, result=str)
    def Browse(self, kind, arg):
        w = self.win
        w.panel_seen = time.time()
        arg = (arg or "")[:200]
        if kind == "albums":
            words = norm(arg).split()
            out = []
            for a in self.albums():
                hay = norm(f"{a['title']} {a['artist']} {a['year'] or ''}")
                if all(x in hay for x in words):
                    w.thumbs.request(a)
                    out.append({"id": a["id"], "title": a["title"], "artist": a["artist"], "year": a["year"],
                                "n": len(a["tracks"]), "thumb": w.thumbs.has(a["id"])})
                    if len(out) >= MAX_LIST:
                        break
            return json.dumps(out, ensure_ascii=False)
        if kind == "album":
            a = next((x for x in self.albums() if x["id"] == arg), None)
            if not a:
                return "null"
            cur = (w.current or {}).get("path")
            return json.dumps({"id": a["id"], "title": a["title"], "artist": a["artist"], "year": a["year"],
                               "thumb": w.thumbs.has(a["id"]),
                               "tracks": [brief(t, i=i, now=t.get("path") == cur) for i, t in enumerate(a["tracks"])]},
                              ensure_ascii=False)
        if kind == "search":
            words = norm(arg).split()
            if not words:
                self.search_results = []
                return "[]"
            res = []
            for t in w.library_tracks:
                hay = norm(" ".join(str(t.get(k) or "") for k in ("title", "artist", "album", "albumartist", "genre")))
                if all(x in hay for x in words):
                    res.append(t)
                    if len(res) >= 200:
                        break
            self.search_results = res
            cur = (w.current or {}).get("path")
            return json.dumps([brief(t, i=i, now=t.get("path") == cur) for i, t in enumerate(res)], ensure_ascii=False)
        if kind == "queue":
            out = []
            if w.order:
                for k in range(max(0, w.pos), min(len(w.order), w.pos + 150)):
                    out.append(brief(w.queue[w.order[k]], q=k, now=k == w.pos))
            return json.dumps(out, ensure_ascii=False)
        if kind == "playlists":
            return json.dumps([{"name": n, "n": len(w.playlists.load(n))} for n in w.playlists.names()[:200]],
                              ensure_ascii=False)
        return "null"

    @pyqtSlot(str, result=str)
    def Command(self, raw):
        w = self.win
        w.panel_seen = time.time()
        try:
            c = json.loads(raw)
        except ValueError:
            return "bad"
        if not isinstance(c, dict):
            return "bad"
        op = c.get("c")
        num = c.get("v")
        isnum = isinstance(num, (int, float)) and not isinstance(num, bool)
        if op == "toggle":
            w.toggle_play()
        elif op == "next":
            w.next()
        elif op == "prev":
            w.prev()
        elif op == "seek" and isnum and w.current:
            w.engine.seek(max(0.0, min(float(num), w.duration or 0)))
            if w.mpris:
                w.mpris.seeked(float(num))
        elif op == "volume" and isnum:
            w.set_volume(int(num))
        elif op == "mute":
            w.toggle_mute()
        elif op == "shuffle":
            w.set_shuffle(not w.shuffle)
        elif op == "repeat":
            w.cycle_repeat()
        elif op == "shuffle_all":
            w.shuffle_all()
        elif op == "play_album" and isinstance(c.get("id"), str):
            a = next((x for x in self.albums() if x["id"] == c["id"]), None)
            i = c.get("i") if isinstance(c.get("i"), int) else 0
            if a:
                if c.get("ordered"):
                    w.set_shuffle(False)
                w.play_list(a["tracks"], max(0, min(i, len(a["tracks"]) - 1)))
        elif op == "play_search" and isinstance(c.get("i"), int):
            if 0 <= c["i"] < len(self.search_results):
                w.play_list(self.search_results, c["i"])
        elif op == "play_queue" and isinstance(c.get("q"), int):
            if 0 <= c["q"] < len(w.order):
                w.pos = c["q"]
                w.play_current()
        elif op == "play_playlist" and isinstance(c.get("name"), str):
            if c["name"] in w.playlists.names():
                w.play_playlist(c["name"])
        elif op == "vis":
            w.set_vis(bool(c.get("on")))
        elif op == "show":
            w.raise_window()
        elif op == "show_settings":
            w.raise_window()
            w.show_page("settings")
        elif op == "quit":
            w.quit()
        else:
            return "bad"
        return "ok"
