#!/usr/bin/env python3
"""kasseta-netd - the only part of Kasseta that can reach the internet.

Runs as a system service under its own user (kasseta-net), so:
  * OpenSnitch lets out only this interpreter AND only this uid - the same python started by your
    desktop user gets nothing;
  * it uses the normal system network route (whatever VPN the system uses applies here too);
  * the peer must be a public address, otherwise the socket is closed before a byte is sent;
  * it cannot see home directories (ProtectHome) and hands files over the socket.

Sources (no accounts, no logins, no tokens): Internet Archive and Wikimedia Commons.
Protocol: one JSON line per connection; reply is a JSON line, download replies continue with frames.
The service exits after a short idle period (socket-activated, restarts on demand).
"""
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.parse


VERSION = "2.0"
HOSTS = {
    "ia": re.compile(r"^([a-z0-9-]+\.)*archive\.org$"),
    "commons": re.compile(r"^(commons|upload)\.wikimedia\.org$"),
}
UA = "Kasseta/2.0 (local music player)"
MAX_TRACK = 1024 * 1024 * 1024        # 24/192 live sets can be big
MAX_JSON = 16 * 1024 * 1024
MAX_COVER = 4 * 1024 * 1024
IA_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
IA_AUDIO = {"Flac": ("flac", 3), "24bit Flac": ("flac", 4), "VBR MP3": ("mp3", 1), "Ogg Vorbis": ("ogg", 2),
            "128Kbps MP3": ("mp3", 0), "64Kbps MP3": ("mp3", -1)}
IDLE_EXIT = int(os.environ.get("KASSETA_IDLE_EXIT", "120"))
BUSY = threading.BoundedSemaphore(4)
ACTIVE = [0, time.time()]
ACTIVE_LOCK = threading.Lock()

CTX = ssl.create_default_context()
CTX.minimum_version = ssl.TLSVersion.TLSv1_2


def log(*a):
    print(*a, file=sys.stderr, flush=True)


class Fail(Exception):
    """Error that can be shown to the user as is."""


def clean(s, n=300):
    if isinstance(s, list):
        s = s[0] if s else ""
    s = "" if s is None else str(s)
    return re.sub(r"[\x00-\x1f\x7f]", " ", s).strip()[:n]


# ----------------------------------------------------------------- HTTPS

class SafeConn(http.client.HTTPSConnection):
    def connect(self):
        http.client.HTTPConnection.connect(self)                 # plain TCP first
        peer = ipaddress.ip_address(self.sock.getpeername()[0].split("%")[0])
        if not peer.is_global:
            self.sock.close()
            raise Fail(f"{self.host} points to a non-public address {peer} - refused")
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


def open_url(url, allowed, redirects=5):
    for _ in range(redirects + 1):
        u = urllib.parse.urlsplit(url)
        host = (u.hostname or "").lower()
        if u.scheme != "https" or not allowed.match(host) or u.port not in (None, 443) or u.username:
            raise Fail(f"refusing to fetch {host or url[:60]}: not an allowed host")
        conn = SafeConn(host, 443, timeout=30, context=CTX)
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        conn.request("GET", path, headers={"User-Agent": UA, "Accept": "*/*"})
        r = conn.getresponse()
        if r.status in (301, 302, 303, 307, 308):
            loc = r.getheader("Location") or ""
            conn.close()
            url = urllib.parse.urljoin(url, loc)
            continue
        return conn, r
    raise Fail("too many redirects")


def get_bytes(url, allowed, limit):
    conn, r = open_url(url, allowed)
    try:
        data = r.read(limit + 1)
        if len(data) > limit:
            raise Fail("response too large")
        return r.status, data
    finally:
        conn.close()


def get_json(url, allowed):
    status, data = get_bytes(url, allowed, MAX_JSON)
    if status != 200:
        raise Fail(f"server answered HTTP {status}")
    try:
        return json.loads(data)
    except ValueError:
        raise Fail("server sent something that is not JSON")


# ----------------------------------------------------------------- Internet Archive

def ia_search(text, page):
    words = re.sub(r'[():"\\\[\]{}^~*?!&|+-]', " ", text).split()
    if not words:
        raise Fail("empty query")
    q = f"({' '.join(words[:8])}) AND mediatype:audio AND NOT collection:podcasts"
    params = [("q", q), ("rows", "50"), ("page", str(page + 1)), ("output", "json"), ("sort[]", "downloads desc")]
    params += [("fl[]", f) for f in ("identifier", "title", "creator", "year", "date", "format")]
    j = get_json("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(params), HOSTS["ia"])
    out = []
    for d in (j.get("response") or {}).get("docs") or []:
        ident = str(d.get("identifier") or "")
        fmts = d.get("format") or []
        if not IA_ID.match(ident) or not any(f in IA_AUDIO for f in fmts):
            continue
        out.append({"source": "ia", "kind": "release", "id": ident, "title": clean(d.get("title")),
                    "artist": clean(d.get("creator"), 120),
                    "year": int(str(d.get("year") or d.get("date") or "0")[:4]) if str(d.get("year") or d.get("date") or "")[:4].isdigit() else 0,
                    "lossless": any(f in ("Flac", "24bit Flac") for f in fmts)})
    return out, int((j.get("response") or {}).get("numFound") or len(out))


def ia_length(v):
    v = str(v or "")
    try:
        if ":" in v:
            parts = [float(x) for x in v.split(":")]
            return int(sum(p * 60 ** i for i, p in enumerate(reversed(parts))))
        return int(float(v))
    except ValueError:
        return 0


def ia_tracks(ident, quality):
    if not IA_ID.match(ident):
        raise Fail("bad item id")
    j = get_json(f"https://archive.org/metadata/{urllib.parse.quote(ident)}", HOSTS["ia"])
    meta = j.get("metadata") or {}
    groups = {}
    for f in j.get("files") or []:
        fmt, name = f.get("format"), str(f.get("name") or "")
        if fmt not in IA_AUDIO or ".." in name.split("/") or name.startswith("/") or "\x00" in name:
            continue
        stem = os.path.splitext(name)[0]
        groups.setdefault(stem, []).append(f)
    album, artist = clean(meta.get("title")), clean(meta.get("creator"), 120)
    year = str(meta.get("date") or meta.get("year") or "")[:4]
    out = []
    for stem, files in groups.items():
        rank = (lambda f: IA_AUDIO[f["format"]][1]) if quality == "lossless" else \
               (lambda f: (IA_AUDIO[f["format"]][0] == "mp3", IA_AUDIO[f["format"]][1]))
        best = max(files, key=rank)
        title = next((clean(f.get("title")) for f in files if f.get("title")), "") or \
            re.sub(r"^[\d\s._-]+", "", os.path.basename(stem)) or os.path.basename(stem)
        track = next((clean(f.get("track"), 10) for f in files if f.get("track")), "")
        dur = max((ia_length(f.get("length")) for f in files), default=0)
        ext = IA_AUDIO[best["format"]][0]
        out.append({"source": "ia", "kind": "track", "id": f"{ident}/{best['name']}", "title": title,
                    "artist": clean(next((f.get("creator") for f in files if f.get("creator")), None), 120) or artist,
                    "album": album, "year": int(year) if year.isdigit() else 0,
                    "track_no": int(re.match(r"\d*", track).group() or 0), "duration": dur,
                    "format": "FLAC" if ext == "flac" else ext.upper(), "size": int(best.get("size") or 0)})
    numbered = all(t["track_no"] for t in out)
    out.sort(key=lambda t: (t["track_no"] if numbered else 0, [int(x) if x.isdigit() else x.lower()
                                                               for x in re.split(r"(\d+)", t["id"])]))
    return out, {"license": clean(meta.get("licenseurl"), 200)}


def ia_url(track_id):
    ident, _, name = track_id.partition("/")
    if not IA_ID.match(ident) or not name or ".." in name.split("/") or name.startswith("/") or "\x00" in name:
        raise Fail("bad track id")
    return f"https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(name)}"


# ----------------------------------------------------------------- Wikimedia Commons

WM_API = "https://commons.wikimedia.org/w/api.php"
WM_EXT = {"ogg", "oga", "opus", "flac", "mp3", "wav"}


def strip_html(v):
    s = re.sub(r"<[^>]+>", " ", str(v or "")).replace("&amp;", "&").replace("&quot;", '"').replace("&#039;", "'")
    s = re.split(r"\s(?:►|-|–|\|)\s*https?://|\shttps?://", s)[0]          # credits often end with a link
    return clean(re.sub(r"https?://\S+", "", s), 120).strip(" ,;-")


def wm_info(page):
    ii = (page.get("imageinfo") or [{}])[0]
    url = str(ii.get("url") or "")
    ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower().lstrip(".")
    if ext not in WM_EXT or not str(ii.get("mime") or "").startswith(("audio/", "application/ogg")):
        return None
    md = ii.get("extmetadata") or {}
    val = lambda k: strip_html((md.get(k) or {}).get("value"))
    name = re.sub(r"^File:", "", str(page.get("title") or ""))
    title = val("ObjectName") or os.path.splitext(name)[0]
    date = re.search(r"\b(1[5-9]|20)\d\d\b", val("DateTimeOriginal"))
    return {"source": "commons", "kind": "track", "id": f"wm:{int(page.get('pageid') or 0)}", "title": clean(title),
            "artist": val("Artist"), "album": "Wikimedia Commons", "year": int(date.group()) if date else 0,
            "duration": 0, "track_no": 0, "format": "FLAC" if ext == "flac" else ext.upper(),
            "license": val("LicenseShortName"), "size": int(ii.get("size") or 0)}


def wm_query(params):
    base = {"action": "query", "format": "json", "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
            "iiextmetadatafilter": "Artist|LicenseShortName|DateTimeOriginal|ObjectName"}
    j = get_json(WM_API + "?" + urllib.parse.urlencode({**base, **params}), HOSTS["commons"])
    return list(((j.get("query") or {}).get("pages") or {}).values())


def wm_search(text, page):
    pages = wm_query({"generator": "search", "gsrsearch": f"{text} filetype:audio", "gsrnamespace": "6",
                      "gsrlimit": "40", "gsroffset": str(page * 40)})
    pages.sort(key=lambda p: p.get("index", 0))
    out = [x for x in (wm_info(p) for p in pages) if x]
    return out, len(out)


def wm_url(track_id):
    m = re.fullmatch(r"wm:(\d{1,12})", track_id)
    if not m:
        raise Fail("bad track id")
    pages = wm_query({"pageids": m.group(1)})
    info = wm_info(pages[0]) if pages else None
    if not info:
        raise Fail("file not found")
    return str(pages[0]["imageinfo"][0]["url"])


# ----------------------------------------------------------------- operations

def op_status(req):
    return {"ok": True, "version": VERSION, "sources": ["ia", "commons"]}


def op_search(req):
    text, page, src = clean(req.get("text"), 200), req.get("page", 0), req.get("source")
    if not text or not isinstance(page, int) or not 0 <= page <= 50:
        raise Fail("empty query")
    if src == "ia":
        res, total = ia_search(text, page)
    elif src == "commons":
        res, total = wm_search(text, page)
    else:
        raise Fail("unknown source")
    return {"ok": True, "results": res[:60], "total": total}


def op_tracks(req):
    tracks, extra = ia_tracks(str(req.get("id") or ""), "lossless" if req.get("quality") == "lossless" else "lossy")
    return {"ok": True, "tracks": tracks[:400], **extra}


def op_cover(req):
    src, ident = req.get("source"), str(req.get("id") or "")
    if src != "ia" or not IA_ID.match(ident):
        raise Fail("no cover")
    status, data = get_bytes(f"https://archive.org/services/img/{urllib.parse.quote(ident)}", HOSTS["ia"], MAX_COVER)
    if status != 200 or not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
        raise Fail("no cover")
    import base64
    return {"ok": True, "image": base64.b64encode(data).decode("ascii")}


def send_frame(conn, kind, payload=b""):
    """Frame: 1 byte type (D data, E error JSON, Z end) + 4 bytes length + payload."""
    conn.sendall(kind + struct.pack(">I", len(payload)) + payload)


def op_download(req, conn, state):
    src, tid = req.get("source"), str(req.get("id") or "")
    quality = "lossless" if req.get("quality") == "lossless" else "lossy"
    if src == "ia":
        url, allowed = ia_url(tid), HOSTS["ia"]
    elif src == "commons":
        url, allowed = wm_url(tid), HOSTS["commons"]
    else:
        raise Fail("unknown source")
    ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower().lstrip(".")
    if ext not in WM_EXT:
        raise Fail("not an audio file")
    yconn, r = open_url(url, allowed)
    try:
        if r.status != 200:
            raise Fail(f"file: HTTP {r.status}")
        size = int(r.getheader("Content-Length") or -1)
        if size > MAX_TRACK:
            raise Fail("file too large")
        conn.sendall(json.dumps({"ok": True, "ext": ext, "size": size}).encode() + b"\n")
        state["head"] = True
        got = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            got += len(chunk)
            if got > MAX_TRACK:
                raise Fail("file too large")
            send_frame(conn, b"D", chunk)
        if size >= 0 and got != size:
            raise Fail("download incomplete")
        send_frame(conn, b"Z")
        log(f"download: ok {src} {ext} {got // 1024} KiB")
    finally:
        yconn.close()


OPS = {"status": op_status, "search": op_search, "tracks": op_tracks, "cover": op_cover}


# ----------------------------------------------------------------- server

def read_line(conn, limit=16384):
    buf = b""
    while not buf.endswith(b"\n"):
        chunk = conn.recv(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > limit:
            raise Fail("request too long")
    return buf


def handle(conn):
    state = {"head": False}
    with ACTIVE_LOCK:
        ACTIVE[0] += 1
    with conn:
        try:
            conn.settimeout(10)
            try:
                req = json.loads(read_line(conn) or b"{}")
            except ValueError:
                raise Fail("bad request")
            if not isinstance(req, dict):
                raise Fail("bad request")
            op = req.get("op")
            conn.settimeout(180)
            if not BUSY.acquire(timeout=600):
                raise Fail("service busy, try again")
            try:
                if op == "download":
                    op_download(req, conn, state)
                    return
                fn = OPS.get(op)
                if not fn:
                    raise Fail("unknown command")
                resp = fn(req)
            finally:
                BUSY.release()
        except Fail as ex:
            resp = {"ok": False, "error": str(ex)}
        except (OSError, http.client.HTTPException, ssl.SSLError) as ex:
            resp = {"ok": False, "error": f"network: {type(ex).__name__}: {clean(ex, 200)}"}
        except Exception as ex:          # noqa: BLE001 - one bad request must not kill the service
            log(f"error: {type(ex).__name__}: {ex}")
            resp = {"ok": False, "error": "internal error in kasseta-netd"}
        finally:
            with ACTIVE_LOCK:
                ACTIVE[0] -= 1
                ACTIVE[1] = time.time()
        try:
            if state["head"]:
                send_frame(conn, b"E", json.dumps(resp).encode())
            else:
                conn.sendall(json.dumps(resp, ensure_ascii=False).encode() + b"\n")
        except OSError:
            pass


def listener():
    if os.environ.get("LISTEN_FDS") == "1" and os.environ.get("LISTEN_PID") == str(os.getpid()):
        return socket.socket(fileno=3), True          # socket from systemd (kasseta-netd.socket)
    path = os.environ.get("KASSETA_NETD_SOCKET")      # for manual testing
    if not path:
        sys.exit("start via systemd (kasseta-netd.socket) or set KASSETA_NETD_SOCKET")
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(path)
    os.chmod(path, 0o600)
    s.listen(16)
    return s, False


def main():
    os.umask(0o077)
    srv, activated = listener()
    srv.settimeout(10)
    log(f"kasseta-netd {VERSION}: ready")
    while True:
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            with ACTIVE_LOCK:
                idle = ACTIVE[0] == 0 and time.time() - ACTIVE[1] > IDLE_EXIT
            if activated and idle:
                log("idle - exiting (systemd starts me again on the next request)")
                return
            continue
        conn.settimeout(None)
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
