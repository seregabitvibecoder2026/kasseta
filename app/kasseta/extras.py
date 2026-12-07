"""Tag editor, rename by template, library check and listening stats (imported lazily by ui.py)."""
import collections
import os
import random
import time

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QHBoxLayout,
                             QHeaderView, QLabel, QLineEdit, QMessageBox, QTreeWidget, QTreeWidgetItem,
                             QVBoxLayout)

from . import tagger
from .library import norm
from .ui import (LOSSLESS, Page, find_duplicates, fmt_format, fmt_long, folder_root, label, pbutton, plural, ticon)

AUDIO_EXTS_IMG = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")
TRACK_FIELDS = {"title": "title", "artist": "artist", "album": "album", "albumartist": "albumartist",
                "genre": "genre", "date": "year", "tracknumber": "trackno", "discnumber": "discno"}


def show_name(t):
    return f"{t.get('artist') or '?'} — {t.get('title') or os.path.basename(t['path'])}"


def check_writable(win, tracks, parent=None):
    """True when Kasseta may change these files; otherwise explain how to allow it."""
    ro = [t for t in tracks if not os.access(t["path"], os.W_OK)]
    if not ro:
        return True
    box = QMessageBox(QMessageBox.Icon.Information, "Files Are Read-Only",
                      f"Kasseta can't change {plural(len(ro), 'file')}: your music folders are read-only for it.",
                      parent=parent or win)
    box.setInformativeText("Turn on Settings → Files → “Allow editing tags and renaming files in my folders”. "
                           "Downloads in ~/Music/Kasseta are always editable.")
    go = box.addButton("Open Settings", QMessageBox.ButtonRole.AcceptRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.exec()
    if box.clickedButton() is go:
        win.show_page("settings")
    return False


def track_tree(headers):
    tv = QTreeWidget()
    tv.setHeaderLabels(headers)
    tv.setRootIsDecorated(False)
    tv.setUniformRowHeights(True)
    tv.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    tv.header().setStretchLastSection(True)
    return tv


# ----------------------------------------------------------------------- tags

class TagEditor(QDialog):
    def __init__(self, win, tracks):
        super().__init__(win)
        self.win, self.tracks = win, tracks
        multi = len(tracks) > 1
        self.setWindowTitle(f"Edit Tags — {plural(len(tracks), 'song')}" if multi else "Edit Tags")
        self.setMinimumWidth(460)
        v = QVBoxLayout(self)
        v.addWidget(label(os.path.basename(tracks[0]["path"]) if not multi else
                          "Fields you leave untouched stay as they are in every file.", "Subtle", wrap=True))
        form = QFormLayout()
        self.edits = {}
        for key, name in tagger.EDITABLE:
            e = QLineEdit()
            vals = {str(t.get(TRACK_FIELDS[key]) or "") for t in tracks}
            vals = {"" if x == "0" else x for x in vals}
            if len(vals) == 1:
                e.setText(vals.pop())
            else:
                e.setPlaceholderText("(different — keep)")
            if multi and key in ("title", "tracknumber"):
                e.setEnabled(False)
            e.setModified(False)
            form.addRow(name + ":", e)
            self.edits[key] = e
        v.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def save(self):
        changes = {k: e.text().strip() for k, e in self.edits.items() if e.isModified()}
        if not changes:
            return self.reject()
        failed = []
        for t in self.tracks:
            try:
                tagger.edit_tags(t["path"], changes)
                self.win.lib.add_file(t["path"], t.get("folder") or os.path.dirname(t["path"]))
            except Exception as ex:      # noqa: BLE001 - report, keep going
                failed.append(f"{os.path.basename(t['path'])}: {ex}")
        self.win.reload_library()
        if failed:
            QMessageBox.warning(self, "Edit Tags", f"{plural(len(failed), 'file')} could not be saved:\n\n"
                                + "\n".join(failed[:10]))
        else:
            self.win.notify(f"Tags saved for {plural(len(self.tracks), 'song')}.")
        self.accept()


# ----------------------------------------------------------------------- rename

TEMPLATE = "{albumartist}/{album}/{track} - {title}"


def target_path(t, tpl, root):
    vals = {"artist": t.get("artist") or "Unknown Artist",
            "albumartist": t.get("albumartist") or t.get("artist") or "Unknown Artist",
            "album": t.get("album") or "Singles", "title": t.get("title") or "Track",
            "year": str(t.get("year") or ""), "genre": t.get("genre") or "",
            "track": f"{t['trackno']:02d}" if t.get("trackno") else "",
            "disc": str(t.get("discno") or "")}
    parts = []
    for p in tpl.strip("/").split("/"):
        for k, val in vals.items():
            p = p.replace("{" + k + "}", val)
        p = tagger.safe(p).strip(" -_.·,")
        if p:
            parts.append(p)
    if not parts:
        return t["path"]
    return os.path.join(root, *parts) + os.path.splitext(t["path"])[1].lower()


class RenameDialog(QDialog):
    def __init__(self, win, tracks):
        super().__init__(win)
        self.win, self.tracks = win, tracks
        self.setWindowTitle(f"Rename Files — {plural(len(tracks), 'song')}")
        self.resize(820, 520)
        v = QVBoxLayout(self)
        v.addWidget(label("Files are moved inside the same music folder. Fields: {artist} {albumartist} {album} "
                          "{title} {year} {track} {disc} {genre}; “/” makes a subfolder.", "Subtle", wrap=True))
        row = QHBoxLayout()
        self.tpl = QLineEdit(TEMPLATE)
        self.tpl.textChanged.connect(self.preview)
        row.addWidget(QLabel("Template:"))
        row.addWidget(self.tpl, 1)
        v.addLayout(row)
        self.view = track_tree(["Now", "New"])
        self.view.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        v.addWidget(self.view, 1)
        self.info = label("", "Subtle")
        v.addWidget(self.info)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = bb.addButton("Rename", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.accepted.connect(self.apply)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.plan = []
        self.preview()

    def preview(self):
        roots = list(self.win.lib.folders)
        self.plan = []
        self.view.clear()
        for t in self.tracks:
            root = folder_root(t["path"], roots)
            if not root:
                continue
            new = target_path(t, self.tpl.text(), root)
            if new != t["path"]:
                self.plan.append((t, new))
            if self.view.topLevelItemCount() < 400:
                QTreeWidgetItem(self.view, [os.path.relpath(t["path"], root), os.path.relpath(new, root)
                                            if new != t["path"] else "(unchanged)"])
        self.info.setText(f"{plural(len(self.plan), 'file')} will be renamed." if self.plan else "Nothing to rename.")
        self.go.setEnabled(bool(self.plan))

    def apply(self):
        mapping, failed, old_dirs = {}, [], collections.defaultdict(list)
        roots = list(self.win.lib.folders)
        for t, new in self.plan:
            old = t["path"]
            try:
                if os.path.exists(new) and not os.path.samefile(old, new):     # samefile: case-only rename
                    new = tagger.unique_path(os.path.dirname(new), os.path.basename(new))
                os.makedirs(os.path.dirname(new), exist_ok=True)
                os.rename(old, new)
                mapping[old] = new
                old_dirs[os.path.dirname(old)].append(os.path.dirname(new))
            except OSError as ex:
                failed.append(f"{os.path.basename(old)}: {ex.strerror or ex}")
        # covers and other leftovers follow the songs when a folder has no music left; empty folders go away
        from .library import EXTS
        for d, news in old_dirs.items():
            try:
                left = os.listdir(d)
            except OSError:
                continue
            if any(os.path.splitext(n)[1].lower() in EXTS for n in left):
                continue
            dest = collections.Counter(news).most_common(1)[0][0]
            for n in left:
                src = os.path.join(d, n)
                if os.path.splitext(n)[1].lower() in AUDIO_EXTS_IMG and os.path.isfile(src) \
                        and not os.path.exists(os.path.join(dest, n)) and dest != d:
                    try:
                        os.rename(src, os.path.join(dest, n))
                    except OSError:
                        pass
            root = folder_root(d + "/", roots).rstrip("/")
            if not root:
                continue
            cur = d
            while cur.startswith(root + "/"):
                try:
                    os.rmdir(cur)
                except OSError:
                    break
                cur = os.path.dirname(cur)
        if mapping:
            self.win.files_moved(mapping)
        if failed:
            QMessageBox.warning(self, "Rename Files", f"{plural(len(failed), 'file')} could not be renamed:\n\n"
                                + "\n".join(failed[:10]))
        self.win.notify(f"Renamed {plural(len(mapping), 'file')}.")
        self.accept()


# ----------------------------------------------------------------------- library check

class LibraryCheck(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Check Library")
        self.resize(820, 560)
        v = QVBoxLayout(self)
        self.view = QTreeWidget()
        self.view.setHeaderLabels(["Song", "Format", "Path"])
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.view.setColumnWidth(0, 320)
        self.view.setColumnWidth(1, 110)
        self.view.itemDoubleClicked.connect(lambda it, _c: self.play(it))
        v.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.summary = label("", "Subtle")
        row.addWidget(self.summary, 1)
        for text, ic, fn in (("Edit Tags…", "document-edit", self.edit), ("Show in Folders", "folder", self.show_dir),
                             ("Move to Trash…", "edit-delete", self.delete)):
            b = pbutton(text, ic)
            b.clicked.connect(fn)
            row.addWidget(b)
        close = pbutton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        v.addLayout(row)
        self.fill()

    def fill(self):
        self.view.clear()
        tracks = self.win.library_tracks
        no_cover = []
        for a in self.win.albums:
            if self.win.thumbs.known(a["id"]) and not self.win.thumbs.has(a["id"]):
                no_cover += a["tracks"]
        dups = [t for _keep, d in find_duplicates(tracks) for t in d]
        cats = [
            ("Can't be read or zero length", "dialog-error",
             [t for t in tracks if not t.get("duration")]),
            ("Missing artist or album tag", "document-edit",
             [t for t in tracks if not t.get("artist") or not t.get("album")]),
            ("Extra copies of the same song", "edit-copy", dups),
            ("No cover art", "media-album-cover", no_cover),
            ("Low quality (lossy under 128 kbps)", "audio-volume-low",
             [t for t in tracks if t.get("bitrate") and t["bitrate"] < 128 and t.get("codec") not in LOSSLESS]),
        ]
        found = 0
        for name, ic, lst in cats:
            top = QTreeWidgetItem(self.view, [f"{name}  ({len(lst)})"])
            top.setIcon(0, ticon(ic))
            top.setFirstColumnSpanned(True)
            for t in lst[:2000]:
                it = QTreeWidgetItem(top, [show_name(t), fmt_format(t), t["path"]])
                it.setData(0, Qt.ItemDataRole.UserRole, t)
                it.setToolTip(2, t["path"])
            top.setDisabled(not lst)
            found += len(lst)
        self.summary.setText(f"{plural(len(tracks), 'song')} checked." + ("" if found else " All good."))

    def selected(self):
        out, seen = [], set()
        for it in self.view.selectedItems():
            items = [it.child(i) for i in range(it.childCount())] if it.childCount() else [it]
            for c in items:
                t = c.data(0, Qt.ItemDataRole.UserRole)
                if t and t["path"] not in seen:
                    seen.add(t["path"])
                    out.append(t)
        return out

    def play(self, it):
        t = it.data(0, Qt.ItemDataRole.UserRole)
        if t:
            self.win.play_list([t], 0)

    def edit(self):
        tr = self.selected()
        if tr and check_writable(self.win, tr, parent=self):
            TagEditor(self.win, tr).exec()
            self.fill()

    def show_dir(self):
        tr = self.selected()
        if tr:
            self.accept()
            self.win.open_folder(tr[0])

    def delete(self):
        tr = self.selected()
        if tr:
            self.win.delete_tracks(tr)
            self.accept()


# ----------------------------------------------------------------------- stats

class StatsPage(Page):
    def __init__(self, win):
        super().__init__("Stats")
        self.win = win
        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        self.tiles = {}
        for i, (key, name) in enumerate((("plays", "Songs played"), ("time", "Listening time"),
                                         ("month", "Last 30 days"), ("lib", "Library"))):
            box = QVBoxLayout()
            n = label("—", "SubHeading")
            box.addWidget(n)
            box.addWidget(label(name, "Subtle"))
            grid.addLayout(box, 0, i)
            self.tiles[key] = n
        grid.setColumnStretch(4, 1)
        self.lay.addLayout(grid)
        self.lay.addSpacing(14)
        lists = QHBoxLayout()
        lists.setSpacing(24)
        self.artists = track_tree(["Top artists · 30 days", "Plays"])
        self.songs = track_tree(["Top songs · all time", "Plays"])
        for tv in (self.artists, self.songs):
            tv.header().setStretchLastSection(False)
            tv.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            tv.setFrameShape(tv.Shape.NoFrame)
            tv.setObjectName("BrowseList")
            lists.addWidget(tv, 1)
        self.artists.itemDoubleClicked.connect(
            lambda it, _c: win.open_artist(it.data(0, Qt.ItemDataRole.UserRole)))
        self.songs.itemDoubleClicked.connect(lambda it, _c: win.play_list([it.data(0, Qt.ItemDataRole.UserRole)], 0))
        self.lay.addLayout(lists, 1)
        row = QHBoxLayout()
        self.btns = {}
        for key, text, ic in (("never", "Never Played", "media-playlist-shuffle"),
                              ("forgotten", "Forgotten (3+ months)", "media-playlist-shuffle"),
                              ("top", "Top 50", "media-playback-start")):
            b = pbutton(text, ic)
            b.clicked.connect(lambda _=False, k=key: self.play_set(k))
            row.addWidget(b)
            self.btns[key] = b
        row.addStretch(1)
        self.lay.addLayout(row)
        self.lay.addSpacing(14)
        self.sets = {}

    def refresh(self):
        w = self.win
        tracks = w.library_tracks
        by_path = {t["path"]: t for t in tracks}
        plays = w.lib.plays()
        now = time.time()
        total = sum(c for c, _ in plays.values())
        secs = sum(c * (by_path[p].get("duration") or 0) for p, (c, _) in plays.items() if p in by_path)
        log = w.lib.log_since(now - 30 * 86400)
        month_secs = sum(by_path[p].get("duration") or 0 for p, _ in log if p in by_path)
        self.tiles["plays"].setText(str(total))
        self.tiles["time"].setText(fmt_long(secs) or "0 min")
        self.tiles["month"].setText(f"{len(log)} · {fmt_long(month_secs) or '0 min'}")
        self.tiles["lib"].setText(f"{len(tracks)} · {fmt_long(sum(t.get('duration') or 0 for t in tracks))}")
        self.sub.setText("Counted when a song starts playing.")
        self.artists.clear()
        cnt, names = collections.Counter(), {}
        for p, _ in log:
            t = by_path.get(p)
            if t:
                k = norm(t.get("artist"))
                cnt[k] += 1
                names.setdefault(k, t)
        for k, n in cnt.most_common(30):
            it = QTreeWidgetItem(self.artists, [names[k].get("artist") or "Unknown Artist", str(n)])
            it.setData(0, Qt.ItemDataRole.UserRole, names[k])
            it.setTextAlignment(1, Qt.AlignmentFlag.AlignRight)
        self.songs.clear()
        top = sorted(((c, p) for p, (c, _) in plays.items() if p in by_path), reverse=True)[:50]
        for c, p in top:
            it = QTreeWidgetItem(self.songs, [show_name(by_path[p]), str(c)])
            it.setData(0, Qt.ItemDataRole.UserRole, by_path[p])
            it.setTextAlignment(1, Qt.AlignmentFlag.AlignRight)
        self.sets = {"never": [t for t in tracks if t["path"] not in plays],
                     "forgotten": [t for t in tracks if t["path"] in plays and plays[t["path"]][1] < now - 90 * 86400],
                     "top": [by_path[p] for _c, p in top]}
        for k, b in self.btns.items():
            b.setEnabled(bool(self.sets[k]))
            b.setText(b.text().split("  (")[0] + f"  ({len(self.sets[k])})")

    def play_set(self, key):
        tr = self.sets.get(key) or []
        if tr:
            shuffle = key != "top"
            self.win.set_shuffle(shuffle)
            self.win.play_list(tr, random.randrange(len(tr)) if shuffle else 0)
