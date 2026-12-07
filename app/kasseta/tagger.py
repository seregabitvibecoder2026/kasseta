"""Tags, file name and folder for a downloaded track (runs inside the player sandbox)."""
import base64
import os
import re
import unicodedata

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError


def safe(s, n=120):
    s = unicodedata.normalize("NFC", str(s or ""))
    s = re.sub(r"[\x00-\x1f/\\:*?\"<>|]", " ", s)
    return re.sub(r"\s+", " ", s).strip().strip(".")[:n]


def folder_for(root, meta):
    """~/Music/Kasseta/<Artist>/<Album> (created if needed)."""
    artist = safe(meta.get("artist")) or "Unknown Artist"
    album = safe(meta.get("album")) or "Singles"
    path = os.path.join(root, artist, album)
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def file_name(meta, ext):
    title = safe(meta.get("title")) or "Track"
    no = int(meta.get("track_no") or 0)
    return f"{no:02d} {title}.{ext}" if no else f"{title}.{ext}"


def unique_path(folder, name):
    stem, ext = os.path.splitext(name)
    p, i = os.path.join(folder, name), 2
    while os.path.exists(p):
        p = os.path.join(folder, f"{stem} ({i}){ext}")
        i += 1
    return p


def write_tags(path, meta, cover=None):
    """Basic tags for every format mutagen can write; cover art for FLAC, Ogg and MP3."""
    f = mutagen.File(path, easy=True)
    if f is None:
        return
    if f.tags is None:
        f.add_tags()
    for key, val in (("title", meta.get("title")), ("artist", meta.get("artist")), ("album", meta.get("album")),
                     ("date", str(meta.get("year") or "")), ("tracknumber", str(meta.get("track_no") or ""))):
        if val:
            try:
                f[key] = str(val)
            except (KeyError, ValueError, TypeError):
                pass
    f.save()
    if not cover:
        return
    mime = "image/png" if cover[:4] == b"\x89PNG" else "image/jpeg"
    ext = os.path.splitext(path)[1].lower()
    if ext == ".flac":
        fl = FLAC(path)
        pic = Picture()
        pic.type, pic.mime, pic.data = 3, mime, cover
        fl.clear_pictures()
        fl.add_picture(pic)
        fl.save()
    elif ext in (".ogg", ".oga", ".opus"):
        og = mutagen.File(path)
        pic = Picture()
        pic.type, pic.mime, pic.data = 3, mime, cover
        og["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
        og.save()
    elif ext == ".mp3":
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover))
        tags.save(path)


EDITABLE = (("title", "Title"), ("artist", "Artist"), ("album", "Album"), ("albumartist", "Album Artist"),
            ("genre", "Genre"), ("date", "Year"), ("tracknumber", "Track"), ("discnumber", "Disc"))


def edit_tags(path, changes):
    """Write the changed fields (empty value = remove the tag). Raises on files mutagen cannot write."""
    f = mutagen.File(path, easy=True)
    if f is None:
        raise ValueError("format not supported for tag editing")
    if f.tags is None:
        f.add_tags()
    for key, val in changes.items():
        try:
            if val:
                f[key] = str(val)[:300]
            elif key in f:
                del f[key]
        except (KeyError, ValueError, TypeError):
            pass                          # this format has no such tag
    f.save()
