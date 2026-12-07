"""Albums and their cover thumbnails.

Thumbnails are re-encoded by the player (inside the sandbox) to small square JPEGs in
~/.local/share/kasseta/thumbs/<album id>.jpg. The window's album grid and the panel widget both use them; the
widget only ever loads files named <16 hex chars>.jpg from that one folder."""
import hashlib
import os
import queue
import threading

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QImage

from .library import cover_bytes, norm

THUMB = 256


def album_key(t):
    album = t.get("album") or os.path.basename(os.path.dirname(t.get("path") or "")) or "Unknown album"
    artist = t.get("albumartist") or t.get("artist") or ""
    return album, artist


def album_id(album, artist):
    return hashlib.sha1(f"{norm(artist)}\0{norm(album)}".encode()).hexdigest()[:16]


def group_albums(tracks):
    """[{id, title, artist, year, tracks, duration}] sorted by artist, then year, then title."""
    albums = {}
    for t in tracks:
        title, artist = album_key(t)
        aid = album_id(title, artist)
        a = albums.get(aid)
        if a is None:
            a = albums[aid] = {"id": aid, "title": title, "artist": artist, "year": 0, "tracks": [], "duration": 0.0}
        a["tracks"].append(t)
        a["year"] = a["year"] or t.get("year") or 0
        a["duration"] += t.get("duration") or 0
    for a in albums.values():
        a["tracks"].sort(key=lambda t: (t.get("discno") or 0, t.get("trackno") or 0, norm(t.get("title"))))
        artists = {t.get("artist") for t in a["tracks"] if t.get("artist")}
        if not a["artist"]:
            a["artist"] = next(iter(artists)) if len(artists) == 1 else ("Various Artists" if artists else "")
    return sorted(albums.values(), key=lambda a: (norm(a["artist"]), a["year"] or 9999, norm(a["title"])))


class Thumbs(QObject):
    ready = pyqtSignal(str)          # album id

    def __init__(self, data_dir):
        super().__init__()
        self.dir = os.path.join(data_dir, "thumbs")
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        self.q = queue.Queue()
        self.pending = set()
        self.lock = threading.Lock()
        threading.Thread(target=self._work, daemon=True, name="thumbs").start()

    def path(self, aid):
        return os.path.join(self.dir, aid + ".jpg")

    def has(self, aid):
        return os.path.exists(self.path(aid))

    def known(self, aid):
        """True when we already tried (thumb exists or the album has no cover)."""
        return self.has(aid) or os.path.exists(os.path.join(self.dir, aid + ".none"))

    def request(self, album):
        aid = album["id"]
        with self.lock:
            if aid in self.pending or self.known(aid):
                return
            self.pending.add(aid)
        self.q.put((aid, [t["path"] for t in album["tracks"][:3]]))

    def forget(self, aid):
        for ext in (".jpg", ".none"):
            try:
                os.unlink(os.path.join(self.dir, aid + ext))
            except FileNotFoundError:
                pass

    def _work(self):
        while True:
            aid, paths = self.q.get()
            ok = False
            for p in paths:
                data = cover_bytes(p)
                if not data:
                    continue
                img = QImage.fromData(data)
                if img.isNull():
                    continue
                s = min(img.width(), img.height())
                img = img.copy((img.width() - s) // 2, (img.height() - s) // 2, s, s)
                img = img.scaled(THUMB, THUMB, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
                tmp = self.path(aid) + ".tmp"
                if img.convertToFormat(QImage.Format.Format_RGB32).save(tmp, "JPG", 88):
                    os.replace(tmp, self.path(aid))
                    ok = True
                    break
            if not ok:
                try:
                    open(os.path.join(self.dir, aid + ".none"), "w").close()
                except OSError:
                    pass
            with self.lock:
                self.pending.discard(aid)
            self.ready.emit(aid)
