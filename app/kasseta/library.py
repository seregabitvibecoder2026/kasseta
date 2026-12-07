"""Медиатека: сканирование выбранных папок, теги (mutagen), обложки, плейлисты (M3U8). Всё — в песочнице."""
import os
import re
import sqlite3
import threading
import time
import unicodedata

import mutagen

EXTS = {".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".m4b", ".mp4", ".aac", ".alac", ".wav", ".wave",
        ".wv", ".ape", ".aif", ".aiff", ".aifc", ".dsf", ".dff", ".mpc", ".tta", ".wma", ".webm", ".mka", ".ac3",
        ".dts", ".spx", ".caf", ".amr", ".mod", ".xm", ".it", ".s3m", ".mp2", ".mpga", ".3gp", ".ofr", ".tak"}
COVER_NAMES = ("cover", "folder", "front", "album", "albumart", "обложка")
FIELDS = ("path", "folder", "mtime", "size", "title", "artist", "album", "albumartist", "genre", "year",
          "trackno", "discno", "duration", "codec", "bitrate", "samplerate", "bits", "channels", "added")
MAX_COVER = 12 * 1024 * 1024


def norm(s):
    return unicodedata.normalize("NFKC", s or "").casefold().strip()


def first(tags, *keys):
    for k in keys:
        try:
            v = tags.get(k)
        except (KeyError, ValueError, TypeError):
            v = None
        if v:
            v = v[0] if isinstance(v, list) else v
            v = str(v).strip()
            if v:
                return v[:300]
    return ""


def num(s):
    m = re.match(r"\s*(\d+)", s or "")
    return int(m.group(1)) if m else 0


def codec_name(mf, ext):
    t = type(mf).__name__.lower()
    info = getattr(mf, "info", None)
    c = str(getattr(info, "codec", "") or "").lower()
    if "flac" in t or c == "flac":
        return "FLAC"
    if c.startswith("alac"):
        return "ALAC"
    if c.startswith("mp4a") or t in ("mp4", "aac"):
        return "AAC"
    for key, name in (("opus", "Opus"), ("vorbis", "Vorbis"), ("mp3", "MP3"), ("wavpack", "WavPack"),
                      ("monkey", "APE"), ("dsf", "DSD"), ("dsdiff", "DSD"), ("aiff", "AIFF"), ("wave", "WAV"),
                      ("musepack", "MPC"), ("trueaudio", "TTA"), ("asf", "WMA"), ("speex", "Speex"),
                      ("optimfrog", "OFR"), ("ac3", "AC3"), ("tak", "TAK"), ("smf", "MIDI")):
        if key in t:
            return name
    return ext.lstrip(".").upper()


def read_tags(path):
    """Словарь полей трека. Плохой/незнакомый файл — по имени файла, длительность 0 (mpv всё равно сыграет)."""
    ext = os.path.splitext(path)[1].lower()
    d = {"title": "", "artist": "", "album": "", "albumartist": "", "genre": "", "year": 0, "trackno": 0,
         "discno": 0, "duration": 0.0, "codec": ext.lstrip(".").upper(), "bitrate": 0, "samplerate": 0, "bits": 0,
         "channels": 0}
    try:
        mf = mutagen.File(path, easy=True)
    except Exception:      # noqa: BLE001 — битые файлы не должны валить сканирование
        mf = None
    if mf is not None:
        info = getattr(mf, "info", None)
        d["duration"] = float(getattr(info, "length", 0) or 0)
        d["bitrate"] = int(getattr(info, "bitrate", 0) or 0) // 1000
        d["samplerate"] = int(getattr(info, "sample_rate", 0) or 0)
        d["bits"] = int(getattr(info, "bits_per_sample", 0) or 0)
        d["channels"] = int(getattr(info, "channels", 0) or 0)
        d["codec"] = codec_name(mf, ext)
        tags = mf.tags or {}
        d["title"] = first(tags, "title", "TITLE", "Title")
        d["artist"] = first(tags, "artist", "ARTIST", "Author", "performer")
        d["album"] = first(tags, "album", "ALBUM", "WM/AlbumTitle")
        d["albumartist"] = first(tags, "albumartist", "ALBUMARTIST", "album artist", "WM/AlbumArtist")
        d["genre"] = first(tags, "genre", "GENRE", "WM/Genre")
        d["year"] = num(first(tags, "date", "originaldate", "year", "DATE", "YEAR", "WM/Year"))
        d["trackno"] = num(first(tags, "tracknumber", "TRACKNUMBER", "WM/TrackNumber"))
        d["discno"] = num(first(tags, "discnumber", "DISCNUMBER", "WM/PartOfSet"))
    if not d["title"]:
        stem = os.path.splitext(os.path.basename(path))[0]
        stem = re.sub(r"^\s*\d{1,3}\s*[-._)]\s*", "", stem)          # «01 - Песня» → «Песня»
        if " - " in stem and not d["artist"]:
            d["artist"], d["title"] = [x.strip() for x in stem.split(" - ", 1)]
        else:
            d["title"] = stem
    if not d["artist"]:
        d["artist"] = d["albumartist"]
    return d


def cover_bytes(path):
    """Обложка из тегов или cover.jpg/folder.jpg рядом. bytes или None."""
    try:
        mf = mutagen.File(path)
    except Exception:      # noqa: BLE001
        mf = None
    data = None
    if mf is not None:
        try:
            pics = getattr(mf, "pictures", None)
            if pics:
                data = sorted(pics, key=lambda p: p.type != 3)[0].data          # 3 = передняя обложка
            elif mf.tags is not None:
                tags = mf.tags
                if hasattr(tags, "getall"):                                     # ID3: APIC
                    apic = tags.getall("APIC")
                    if apic:
                        data = sorted(apic, key=lambda p: p.type != 3)[0].data
                if data is None and "covr" in tags:                             # MP4
                    data = bytes(tags["covr"][0])
                if data is None:
                    import base64
                    from mutagen.flac import Picture
                    for v in (tags.get("metadata_block_picture") or tags.get("METADATA_BLOCK_PICTURE") or []):
                        try:
                            data = Picture(base64.b64decode(v)).data
                            break
                        except Exception:      # noqa: BLE001
                            continue
                if data is None and hasattr(tags, "get") and "WM/Picture" in tags:   # WMA
                    raw = bytes(tags["WM/Picture"][0].value)
                    i = max(raw.find(b"\xff\xd8\xff"), raw.find(b"\x89PNG"))
                    data = raw[i:] if i >= 0 else None
        except Exception:      # noqa: BLE001
            data = None
    if data and len(data) <= MAX_COVER:
        return bytes(data)
    folder = os.path.dirname(path)
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for n in sorted(names, key=str.lower):
        stem, ext = os.path.splitext(n.lower())
        if ext in (".jpg", ".jpeg", ".png", ".webp") and stem in COVER_NAMES:
            p = os.path.join(folder, n)
            try:
                if os.path.getsize(p) <= MAX_COVER:
                    with open(p, "rb") as f:
                        return f.read()
            except OSError:
                pass
    return None


class Library:
    def __init__(self, data_dir, folders):
        self.path = os.path.join(data_dir, "library.db")
        self.folders = [f for f in folders if os.path.isdir(f)]
        self.missing = [f for f in folders if not os.path.isdir(f)]
        self.lock = threading.Lock()
        self.db = self.connect()
        self.db.execute("CREATE TABLE IF NOT EXISTS tracks (path TEXT PRIMARY KEY, folder TEXT, mtime REAL, "
                        "size INTEGER, title TEXT, artist TEXT, album TEXT, albumartist TEXT, genre TEXT, "
                        "year INTEGER, trackno INTEGER, discno INTEGER, duration REAL, codec TEXT, bitrate INTEGER, "
                        "samplerate INTEGER, bits INTEGER, channels INTEGER, added REAL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS plays (path TEXT PRIMARY KEY, count INTEGER, last REAL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS plays_log (path TEXT, ts REAL)")
        self.db.commit()

    def connect(self):
        db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def all(self):
        """Треки только из выбранных сейчас папок (остальное — в базе, но не показываем)."""
        with self.lock:
            rows = self.db.execute("SELECT * FROM tracks ORDER BY artist COLLATE NOCASE, album COLLATE NOCASE, "
                                   "discno, trackno, title COLLATE NOCASE").fetchall()
        roots = tuple(f.rstrip("/") + "/" for f in self.folders)
        return [dict(r) for r in rows if r["path"].startswith(roots)]

    def get(self, path):
        with self.lock:
            r = self.db.execute("SELECT * FROM tracks WHERE path=?", (path,)).fetchone()
        return dict(r) if r else None

    def scan(self, progress=None, stop=None):
        """Обойти папки, перечитать новые/изменённые файлы. Возвращает (сколько всего, сколько новых)."""
        db = self.connect()
        known = {r["path"]: (r["mtime"], r["size"]) for r in db.execute("SELECT path, mtime, size FROM tracks")}
        seen, todo = set(), []
        for root in self.folders:
            stack = [root]
            while stack:
                d = stack.pop()
                try:
                    it = list(os.scandir(d))
                except OSError:
                    continue
                for e in it:
                    if e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file() and os.path.splitext(e.name)[1].lower() in EXTS:
                            st = e.stat()
                            seen.add(e.path)
                            if known.get(e.path) != (st.st_mtime, st.st_size):
                                todo.append((e.path, root, st))
                    except OSError:
                        continue
        for i, (p, root, st) in enumerate(todo):
            if stop and stop():
                break
            d = read_tags(p)
            d.update(path=p, folder=root, mtime=st.st_mtime, size=st.st_size, added=time.time())
            with self.lock:
                db.execute(f"INSERT OR REPLACE INTO tracks ({','.join(FIELDS)}) VALUES ({','.join('?' * len(FIELDS))})",
                           [d[k] for k in FIELDS])
            if progress and (i % 25 == 0 or i == len(todo) - 1):
                db.commit()
                progress(i + 1, len(todo))
        roots = tuple(f.rstrip("/") + "/" for f in self.folders)
        gone = [p for p in known if p.startswith(roots) and p not in seen]
        with self.lock:
            db.executemany("DELETE FROM tracks WHERE path=?", [(p,) for p in gone])
            db.commit()
        db.close()
        return len(seen), len(todo)

    def add_file(self, path, folder):
        d = read_tags(path)
        st = os.stat(path)
        d.update(path=path, folder=folder, mtime=st.st_mtime, size=st.st_size, added=time.time())
        with self.lock:
            self.db.execute(f"INSERT OR REPLACE INTO tracks ({','.join(FIELDS)}) VALUES "
                            f"({','.join('?' * len(FIELDS))})", [d[k] for k in FIELDS])
            self.db.commit()
        return d

    def remove(self, paths):
        with self.lock:
            self.db.executemany("DELETE FROM tracks WHERE path=?", [(x,) for x in paths])
            self.db.commit()

    def played(self, path):
        with self.lock:
            self.db.execute("INSERT INTO plays (path, count, last) VALUES (?, 1, ?) ON CONFLICT(path) DO UPDATE "
                            "SET count = count + 1, last = excluded.last", (path, time.time()))
            self.db.execute("INSERT INTO plays_log (path, ts) VALUES (?, ?)", (path, time.time()))
            self.db.commit()

    def plays(self):
        """path -> (count, last time)"""
        with self.lock:
            return {r["path"]: (r["count"], r["last"]) for r in self.db.execute("SELECT path, count, last FROM plays")}

    def log_since(self, ts):
        with self.lock:
            return [(r["path"], r["ts"]) for r in
                    self.db.execute("SELECT path, ts FROM plays_log WHERE ts >= ?", (ts,))]

    def rename(self, mapping):
        """Files were moved: keep their rows, play counts and history."""
        with self.lock:
            for old, new in mapping.items():
                self.db.execute("DELETE FROM tracks WHERE path=?", (new,))
                self.db.execute("UPDATE tracks SET path=? WHERE path=?", (new, old))
                self.db.execute("DELETE FROM plays WHERE path=?", (new,))
                self.db.execute("UPDATE plays SET path=? WHERE path=?", (new, old))
                self.db.execute("UPDATE plays_log SET path=? WHERE path=?", (new, old))
            self.db.commit()

    def play_counts(self):
        with self.lock:
            return {r["path"]: r["count"] for r in self.db.execute("SELECT path, count FROM plays")}


# ----------------------------------------------------------------- плейлисты

def safe_name(name):
    name = re.sub(r"[\x00-\x1f/\\]", " ", name or "").strip().strip(".")[:80]
    return name or "Playlist"


class Playlists:
    def __init__(self, data_dir):
        self.dir = os.path.join(data_dir, "playlists")
        os.makedirs(self.dir, mode=0o700, exist_ok=True)

    def names(self):
        try:
            files = [f for f in os.listdir(self.dir) if f.endswith(".m3u8")]
        except OSError:
            return []
        files.sort(key=lambda f: -os.path.getmtime(os.path.join(self.dir, f)))
        return [f[:-5] for f in files]

    def file(self, name):
        return os.path.join(self.dir, safe_name(name) + ".m3u8")

    def load(self, name):
        try:
            with open(self.file(name), encoding="utf-8") as f:
                return [ln.strip() for ln in f if ln.strip() and not ln.startswith("#") and ln.startswith("/")]
        except OSError:
            return []

    def save(self, name, paths):
        name = safe_name(name)
        tmp = self.file(name) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n")
            for p in paths:
                if "\n" not in p:
                    f.write(p + "\n")
        os.replace(tmp, self.file(name))
        return name

    def unique(self, name):
        name, base, i = safe_name(name), safe_name(name), 2
        while os.path.exists(self.file(name)):
            name = f"{base} {i}"
            i += 1
        return name

    def delete(self, name):
        try:
            os.unlink(self.file(name))
        except FileNotFoundError:
            pass

    def rename(self, old, new):
        new = self.unique(new)
        os.replace(self.file(old), self.file(new))
        return new
