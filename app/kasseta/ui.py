"""Kasseta main window: a quiet library browser. Day-to-day playback lives in the Plasma panel widget."""
import base64
import collections
import json
import os
import random
import shutil
import threading
import time

from PyQt6.QtCore import (QAbstractTableModel, QByteArray, QModelIndex, QObject, QRect, QRectF, QSize,
                          QSortFilterProxyModel, Qt, QThread, QTimer, pyqtSignal)
from PyQt6.QtGui import (QColor, QFont, QFontMetrics, QIcon, QImage, QKeySequence, QPainter, QPainterPath, QPalette,
                         QPixmap, QShortcut)
from PyQt6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView,
                             QInputDialog, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMainWindow,
                             QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider,
                             QSpinBox, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionSlider, QTableView,
                             QToolButton,
                             QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import icons, mixer, tagger
from .covers import Thumbs, album_id, album_key, group_albums
from .engine import Engine
from .library import Library, Playlists, cover_bytes, norm

DATA = os.environ.get("KASSETA_DATA") or os.path.expanduser("~/.local/share/kasseta")
DOWNLOADS = os.environ.get("KASSETA_DOWNLOADS") or os.path.expanduser("~/Music/Kasseta")
INCOMING = os.environ.get("KASSETA_INCOMING") or os.path.join(DOWNLOADS, ".incoming")
STATE = os.path.join(DATA, "state.json")
COVER_FILE = os.path.join(DATA, "now-playing-cover.jpg")
RESTART = 75
LOSSLESS = {"FLAC", "ALAC", "WAV", "AIFF", "APE", "WavPack", "DSD", "TTA", "TAK", "OFR"}
SOURCES = [("ia", "Internet Archive"), ("commons", "Wikimedia Commons")]

# theme icon name -> fallback from our own small set (used only if the icon theme lacks it)
ICONS = {
    "media-playback-start": "play", "media-playback-pause": "pause", "media-skip-forward": "next",
    "media-skip-backward": "prev", "media-playlist-shuffle": "shuffle", "media-playlist-repeat": "repeat",
    "media-playlist-repeat-song": "repeat1", "audio-volume-high": "volume", "audio-volume-muted": "mute",
    "folder-music": "music", "view-media-playlist": "list", "download": "download", "folder": "folder",
    "list-add": "plus", "list-remove": "x", "view-refresh": "refresh", "network-connect": "cloud",
    "network-disconnect": "cloud-off", "edit-delete": "trash", "document-edit": "edit", "view-media-track": "music",
    "media-playlist-append": "queue", "edit-find": "search", "process-stop": "x", "document-save": "check",
    "go-previous": "prev", "configure": "edit", "drive-harddisk": "disc", "media-album-cover": "disc",
    "view-media-artist": "music", "folder-open": "folder", "view-statistics": "list", "bookmarks": "list",
    "bookmark-new": "plus", "dialog-error": "x", "edit-copy": "list", "tools": "edit", "media-playlist-play": "queue",
}
_fallback_color = ["#fcfcfc"]


def ticon(name):
    ic = QIcon.fromTheme(name)
    if ic.isNull() and name in ICONS:
        ic = icons.icon(ICONS[name], _fallback_color[0], 22)
    return ic


def fmt_time(sec):
    sec = int(sec or 0)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def fmt_long(sec):
    sec = int(sec or 0)
    return f"{sec // 3600} h {sec % 3600 // 60} min" if sec >= 3600 else f"{sec // 60} min"


def fmt_format(t):
    c = t.get("codec") or t.get("format") or ""
    if c in LOSSLESS and t.get("bits") and t.get("samplerate"):
        return f"{c} {t['bits']}/{t['samplerate'] / 1000:g}"
    if c == "DSD" and t.get("samplerate"):
        return f"DSD {t['samplerate'] / 1e6:.1f} MHz"
    if t.get("bitrate"):
        return f"{c} {t['bitrate']}k"
    return c


def fmt_size(n):
    if n >= 1e9:
        return f"{n / 1e9:.1f} GB"
    return f"{n / 1e6:.0f} MB" if n >= 1e6 else (f"{n / 1e3:.0f} kB" if n else "")


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def label(text="", obj=None, wrap=False):
    lb = QLabel(text)
    if obj:
        lb.setObjectName(obj)
    lb.setWordWrap(wrap)
    return lb


def tbutton(icon_name, text=None, tip=None, checkable=False, size=16):
    b = QToolButton()
    b.setIcon(ticon(icon_name))
    b.setIconSize(QSize(size, size))
    b.setAutoRaise(True)
    b.setCheckable(checkable)
    if text:
        b.setText(text)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    b.setToolTip(tip or text or "")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def pbutton(text, icon_name=None, default=False):
    b = QPushButton(text)
    if icon_name:
        b.setIcon(ticon(icon_name))
    b.setDefault(default)
    b.setAutoDefault(default)
    return b


def rounded(pm, size, dpr, radius, bg):
    """Square cover with rounded corners; no cover = soft tile with a faint note."""
    s = int(size * dpr)
    out = QPixmap(s, s)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, s, s), radius * dpr, radius * dpr)
    p.setClipPath(path)
    p.fillRect(0, 0, s, s, bg)
    if pm is not None and not pm.isNull():
        sc = pm.scaled(s, s, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        p.drawPixmap((s - sc.width()) // 2, (s - sc.height()) // 2, sc)
    else:
        ic = ticon("view-media-track").pixmap(QSize(max(8, s // 3), max(8, s // 3)))
        p.setOpacity(0.25)
        p.drawPixmap((s - ic.width()) // 2, (s - ic.height()) // 2, ic)
    p.end()
    out.setDevicePixelRatio(dpr)
    return out


class ElidedLabel(QLabel):
    """One line, '…' at the end instead of being cut off or pushing the layout wider."""

    def __init__(self, text="", obj=None):
        super().__init__()
        if obj:
            self.setObjectName(obj)
        self._full = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(20)
        self.setText(text)

    def setText(self, text):
        self._full = text or ""
        self.setToolTip(self._full if len(self._full) > 40 else "")
        self._elide()

    def text(self):
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def _elide(self):
        super().setText(QFontMetrics(self.font()).elidedText(self._full, Qt.TextElideMode.ElideRight,
                                                                  max(10, self.width())))


class Toast(QLabel):
    """Short message floating above the bottom of the content area (instead of a status bar)."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self.timer = QTimer(self, singleShot=True, timeout=self.hide)

    def show_text(self, text, ms=3500):
        self.setText(text)
        par = self.parentWidget()
        w = min(520, par.width() - 40)
        self.setFixedWidth(w)
        self.adjustSize()
        self.move((par.width() - w) // 2, par.height() - self.height() - 18)
        self.raise_()
        self.show()
        self.timer.start(ms)


COUNT_ROLE = Qt.ItemDataRole.UserRole + 1     # small grey number at the right edge of a sidebar/browser row


class SideDelegate(QStyledItemDelegate):
    """Sidebar row: the highlight is painted strictly inside the row (the stylesheet ::item padding made Breeze
    draw it bigger than the row, so the blue box covered the neighbours)."""
    ICON = 18

    @staticmethod
    def row_height(fm):
        return max(SideDelegate.ICON, fm.height()) + 14

    def sizeHint(self, option, index):
        return QSize(max(40, option.rect.width()), self.row_height(option.fontMetrics))

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect).adjusted(0.5, 1.5, -0.5, -1.5)
        pal = option.palette
        sel = option.state & QStyle.StateFlag.State_Selected
        hover = option.state & QStyle.StateFlag.State_MouseOver
        if sel or hover:
            c = QColor(pal.color(QPalette.ColorRole.Highlight) if sel else pal.color(QPalette.ColorRole.WindowText))
            c.setAlphaF(0.30 if sel else 0.07)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, 6, 6)
        x = option.rect.x() + 8
        ic = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(ic, QIcon) and not ic.isNull():
            s = self.ICON if option.rect.height() >= self.ICON + 8 else 16
            p.drawPixmap(x, option.rect.y() + (option.rect.height() - s) // 2, ic.pixmap(QSize(s, s)))
            x += s + 8
        right = option.rect.right() - 6
        count = index.data(COUNT_ROLE)
        if count:
            cw = option.fontMetrics.horizontalAdvance(str(count))
            p.setPen(pal.color(QPalette.ColorRole.PlaceholderText))
            p.drawText(QRect(right - cw, option.rect.y(), cw, option.rect.height()),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), str(count))
            right -= cw + 8
        p.setPen(pal.color(QPalette.ColorRole.WindowText))
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        tr = QRect(x, option.rect.y(), right - x, option.rect.height())
        p.drawText(tr, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                   option.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, tr.width()))
        p.restore()


class SeekSlider(QSlider):
    """A click anywhere on the bar jumps there (a plain QSlider only steps a page towards the click)."""

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            st = self.style()
            handle = st.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self)
            pos = e.position().toPoint()
            if not handle.contains(pos):
                groove = st.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove,
                                           self)
                span = max(1, groove.width() - handle.width())
                x = pos.x() - groove.x() - handle.width() // 2
                self.setValue(QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), x, span,
                                                             opt.upsideDown))
        super().mousePressEvent(e)


# ======================================================================= track tables

COLS = ["Title", "Artist", "Album", "Year", "Format", "Length"]
RIGHT = ("Year", "Length", "Size", "#")


QUEUE_DIGITS = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"


class TrackModel(QAbstractTableModel):
    MARKS = {}                       # path -> place in the play queue (shared by every table)
    ALL = []

    def __init__(self, cols=COLS):
        super().__init__()
        TrackModel.ALL.append(self)
        self.cols = cols
        self.rows = []
        self.playing = None
        self.bold = QFont()
        self.bold.setBold(True)
        self.play_icon = ticon("media-playback-start")

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def set_playing(self, path):
        self.playing = path
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.cols) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.cols)

    def headerData(self, s, o, role=Qt.ItemDataRole.DisplayRole):
        if o != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.cols[s]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            right = self.cols[s] in RIGHT
            return int((Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft) |
                       Qt.AlignmentFlag.AlignVCenter)
        return None

    @staticmethod
    def value(t, col, sort=False):
        if col in ("Title", "Artist", "Album"):
            v = t.get(col.lower()) or ""
            return norm(v) if sort else v
        if col == "#":
            n = t.get("trackno") or 0
            return n if sort else (str(n) if n else "")
        if col == "Year":
            return (t.get("year") or 0) if sort else (str(t["year"]) if t.get("year") else "")
        if col == "Format":
            return fmt_format(t)
        if col == "Length":
            return (t.get("duration") or 0) if sort else (fmt_time(t["duration"]) if t.get("duration") else "")
        if col == "Size":
            return (t.get("size") or 0) if sort else fmt_size(t.get("size") or 0)
        if col == "License":
            return t.get("license") or ""
        return ""

    def data(self, idx, role=Qt.ItemDataRole.DisplayRole):
        if not idx.isValid() or idx.row() >= len(self.rows):
            return None
        t, col = self.rows[idx.row()], self.cols[idx.column()]
        playing = self.playing is not None and t.get("path") == self.playing
        if role == Qt.ItemDataRole.DisplayRole:
            n = self.MARKS.get(t.get("path")) if col == "Title" else None
            if n:
                return f"{QUEUE_DIGITS[n - 1] if n <= 20 else f'({n})'} {self.value(t, col)}"
            return self.value(t, col)
        if role == Qt.ItemDataRole.UserRole:
            return self.value(t, col, sort=True)
        if role == Qt.ItemDataRole.DecorationRole and col == "Title" and playing:
            return self.play_icon
        if role == Qt.ItemDataRole.FontRole and playing:
            return self.bold
        if role == Qt.ItemDataRole.ForegroundRole and col in ("Format", "Year", "Length", "#", "Size") and not playing:
            return QApplication.palette().color(QPalette.ColorRole.PlaceholderText)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            right = col in RIGHT
            return int((Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft) |
                       Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and col == "Title":
            return t.get("path") or (f"{t.get('license')}" if t.get("license") else None)
        return None


class FilterProxy(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.words = []
        self.setSortRole(Qt.ItemDataRole.UserRole)

    def set_text(self, text):
        self.words = norm(text).split()
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        if not self.words:
            return True
        t = self.sourceModel().rows[row]
        hay = norm(" ".join(str(t.get(k) or "") for k in ("title", "artist", "album", "albumartist", "genre", "year")))
        return all(w in hay for w in self.words)


class TrackTable(QTableView):
    activated_track = pyqtSignal(int)          # row in the source model
    menu_requested = pyqtSignal(list, object)
    delete_requested = pyqtSignal(list)

    def __init__(self, model, sortable=True, stretch="Title"):
        super().__init__()
        self.src = model
        self.proxy = FilterProxy()
        self.proxy.setSourceModel(model)
        self.setModel(self.proxy)
        self.setSortingEnabled(sortable)
        if sortable:
            self.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.verticalHeader().setDefaultSectionSize(self.fontMetrics().height() + 14)
        h = self.horizontalHeader()
        h.setHighlightSections(False)
        h.setSectionsMovable(False)
        h.setMinimumSectionSize(32)
        fm = self.fontMetrics()
        fixed = {"#": fm.horizontalAdvance("000") + 16, "Year": fm.horizontalAdvance("00000") + 18,
                 "Format": fm.horizontalAdvance("FLAC 24/192") + 22, "Length": fm.horizontalAdvance("00:00:00") + 18,
                 "Size": fm.horizontalAdvance("0000 MB") + 18}
        self.flex = []
        for i, c in enumerate(model.cols):
            if c in fixed:
                h.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
                self.setColumnWidth(i, fixed[c])
            else:
                h.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
                self.flex.append(i)
        self.stretch_col = model.cols.index(stretch) if stretch in model.cols else None
        self.doubleClicked.connect(lambda i: self.activated_track.emit(self.to_src(i)))
        self.customContextMenuRequested.connect(self._menu)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not self.flex:
            return
        fixed = sum(self.columnWidth(c) for c in range(len(self.src.cols)) if c not in self.flex)
        free = max(120, self.viewport().width() - fixed)
        weights = {c: (1.5 if c == self.stretch_col else 1.0) for c in self.flex}
        total, used = sum(weights.values()), 0
        for c in self.flex[:-1]:
            w = int(free * weights[c] / total)
            self.setColumnWidth(c, w)
            used += w
        self.setColumnWidth(self.flex[-1], free - used)

    def to_src(self, idx):
        return self.proxy.mapToSource(idx).row()

    def visible_rows(self):
        return [self.to_src(self.proxy.index(r, 0)) for r in range(self.proxy.rowCount())]

    def selected_rows(self):
        return sorted({self.to_src(i) for i in self.selectionModel().selectedRows()})

    def _menu(self, pos):
        rows = self.selected_rows()
        if rows:
            self.menu_requested.emit(rows, self.viewport().mapToGlobal(pos))

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self.activated_track.emit(self.to_src(self.currentIndex()))
            return
        if e.key() == Qt.Key.Key_Delete and self.selected_rows():
            self.delete_requested.emit(self.selected_rows())
            return
        super().keyPressEvent(e)


class EmptyState(QWidget):
    """Centered icon + heading + text + optional buttons (instead of an empty table)."""

    def __init__(self, icon_name, title, text, buttons=()):
        super().__init__()
        v = QVBoxLayout(self)
        v.addStretch(2)
        ic = QLabel()
        ic.setPixmap(ticon(icon_name).pixmap(QSize(56, 56)))
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setObjectName("EmptyIcon")
        v.addWidget(ic)
        v.addSpacing(6)
        self.title = label(title, "EmptyTitle")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.title)
        self.text = label(text, "Subtle", wrap=True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.text)
        if buttons:
            v.addSpacing(10)
            row = QHBoxLayout()
            row.addStretch(1)
            for b in buttons:
                row.addWidget(b)
            row.addStretch(1)
            v.addLayout(row)
        v.addStretch(3)


# ======================================================================= duplicates

def quality_rank(t):
    """Higher = better copy to keep."""
    c = t.get("codec") or ""
    return (c in LOSSLESS, t.get("bits") or 0, t.get("samplerate") or 0, t.get("bitrate") or 0,
            not os.path.splitext(os.path.basename(t.get("path") or ""))[0].endswith(tuple(f" ({i})" for i in range(2, 30))),
            t.get("size") or 0, -(t.get("added") or 0))


def same_song(a, b, check_album=True):
    if norm(a.get("title") or "") != norm(b.get("title") or "") or not norm(a.get("title") or ""):
        return False
    if norm(a.get("artist") or "") != norm(b.get("artist") or ""):
        return False
    if check_album and a.get("album") and b.get("album") and norm(a["album"]) != norm(b["album"]):
        return False
    da, db = a.get("duration") or 0, b.get("duration") or 0
    return not (da and db and abs(da - db) > 2.5)


def find_duplicates(tracks):
    """[(keep, [extra copies])]: same title, artist and album, length within 2.5 s."""
    groups = collections.defaultdict(list)
    for t in tracks:
        if norm(t.get("title") or ""):
            groups[(norm(t.get("artist") or ""), norm(t.get("title") or ""))].append(t)
    out = []
    for lst in groups.values():
        if len(lst) < 2:
            continue
        lst = sorted(lst, key=quality_rank, reverse=True)
        while lst:
            keep, rest = lst[0], lst[1:]
            dupes = [t for t in rest if same_song(keep, t)]
            if dupes:
                out.append((keep, dupes))
            lst = [t for t in rest if t not in dupes]
    return out


# ======================================================================= background work

class ScanWorker(QObject):
    progress = pyqtSignal(int, int)
    finished = pyqtSignal(int, int)

    def __init__(self, lib):
        super().__init__()
        self.lib = lib
        self.stop = False

    def run(self):
        total, new = self.lib.scan(lambda i, n: self.progress.emit(i, n), lambda: self.stop)
        self.finished.emit(total, new)


class CoverLoader(QObject):
    loaded = pyqtSignal(str, bytes)

    def load(self, path):
        threading.Thread(target=lambda: self.loaded.emit(path, cover_bytes(path) or b""), daemon=True).start()


# ======================================================================= pages

class Page(QWidget):
    def __init__(self, title):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(24, 18, 24, 0)
        self.lay.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.back = None
        self.title = ElidedLabel(title, "Heading")
        head.addWidget(self.title, 1)
        self.tools = QHBoxLayout()
        self.tools.setSpacing(2)
        head.addLayout(self.tools)
        self.head = head
        self.lay.addLayout(head)
        self.sub = ElidedLabel("", "Subtle")
        self.lay.addWidget(self.sub)
        self.lay.addSpacing(10)


class TracksPage(Page):
    """Songs, playlists, album tracks and mix results."""

    def __init__(self, win, title, searchable=True, cols=COLS, empty=None):
        super().__init__(title)
        self.win = win
        self.model = TrackModel(cols)
        self.play_btn = tbutton("media-playback-start", "Play")
        self.shuffle_btn = tbutton("media-playlist-shuffle", "Shuffle")
        self.play_btn.clicked.connect(lambda: self.play(0, shuffle=False))
        self.shuffle_btn.clicked.connect(lambda: self.play(None, shuffle=True))
        self.tools.addWidget(self.play_btn)
        self.tools.addWidget(self.shuffle_btn)
        self.search = None
        if searchable:
            self.search = QLineEdit()
            self.search.setPlaceholderText("Search")
            self.search.setClearButtonEnabled(True)
            self.search.addAction(ticon("edit-find"), QLineEdit.ActionPosition.LeadingPosition)
            self.search.setFixedWidth(220)
            self.tools.addSpacing(8)
            self.tools.addWidget(self.search)
        self.table = TrackTable(self.model, sortable=searchable)
        if self.search:
            self.search.textChanged.connect(self.table.proxy.set_text)
        self.table.activated_track.connect(self.activate)
        self.table.menu_requested.connect(lambda rows, pos: win.track_menu(self, rows, pos))
        self.table.delete_requested.connect(lambda rows: win.delete_tracks([self.model.rows[r] for r in rows]))
        self.del_btn = tbutton("edit-delete", "Delete", tip="Delete the selected songs (the files go to the Trash)")
        self.del_btn.setEnabled(False)
        self.del_btn.clicked.connect(self.delete_selected)
        self.tools.insertWidget(2, self.del_btn)
        self.table.selectionModel().selectionChanged.connect(
            lambda *_: self.del_btn.setEnabled(bool(self.table.selected_rows())))
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.empty = empty or EmptyState("view-media-track", "Nothing here", "")
        self.stack.addWidget(self.empty)
        self.lay.addWidget(self.stack, 1)

    def set_tracks(self, tracks, sub=None):
        self.model.set_rows(tracks)
        self.del_btn.setEnabled(False)
        self.model.set_playing(self.win.current["path"] if self.win.current else None)
        dur = sum(t.get("duration") or 0 for t in tracks)
        self.sub.setText(sub if sub is not None else (f"{plural(len(tracks), 'song')} · {fmt_long(dur)}"
                                                      if tracks else ""))
        for w in (self.play_btn, self.shuffle_btn):
            w.setEnabled(bool(tracks))
        if self.search:
            self.search.setEnabled(bool(tracks))
        self.stack.setCurrentIndex(0 if tracks else 1)

    def delete_selected(self):
        rows = self.table.selected_rows()
        if rows:
            self.win.delete_tracks([self.model.rows[r] for r in rows])

    def activate(self, src_row):
        order = self.table.visible_rows()
        self.win.play_list([self.model.rows[i] for i in order], order.index(src_row) if src_row in order else 0)

    def play(self, start, shuffle):
        tracks = [self.model.rows[i] for i in self.table.visible_rows()]
        if tracks:
            self.win.set_shuffle(shuffle)
            self.win.play_list(tracks, random.randrange(len(tracks)) if start is None else start)


# ----------------------------------------------------------------------- albums

class AlbumDelegate(QStyledItemDelegate):
    PAD = 10

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cover = 160             # set by AlbumGrid so the columns fill the width evenly

    def sizeHint(self, option, index):
        fm = option.fontMetrics
        return QSize(self.cover + 2 * self.PAD, self.cover + 2 * self.PAD + fm.height() * 2 + 10)

    def paint(self, p, option, index):
        a = index.data(Qt.ItemDataRole.UserRole)
        if not a:
            return
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = option.rect
        pal = option.palette
        hover = option.state & QStyle.StateFlag.State_MouseOver
        sel = option.state & QStyle.StateFlag.State_Selected
        if sel or hover:
            c = QColor(pal.color(QPalette.ColorRole.Highlight))
            c.setAlphaF(0.22 if sel else 0.10)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            cv = self.cover
            p.drawRoundedRect(QRectF(r.x() + (r.width() - cv) / 2 - 7, r.y() + 3, cv + 14, r.height() - 6), 8, 8)
        cv = self.cover
        x, y = r.x() + (r.width() - cv) // 2, r.y() + self.PAD
        p.drawPixmap(x, y, self.win.album_pixmap(a, cv))
        fm = option.fontMetrics
        ty = y + cv + 8
        f = QFont(option.font)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(pal.color(QPalette.ColorRole.Text))
        p.drawText(QRect(x, ty, cv, fm.height()), int(Qt.AlignmentFlag.AlignLeft),
                   QFontMetrics(f).elidedText(a["title"], Qt.TextElideMode.ElideRight, cv))
        p.setFont(option.font)
        p.setPen(pal.color(QPalette.ColorRole.PlaceholderText))
        sub = a["artist"] + (f" · {a['year']}" if a.get("year") else "")
        p.drawText(QRect(x, ty + fm.height() + 2, cv, fm.height()), int(Qt.AlignmentFlag.AlignLeft),
                   fm.elidedText(sub, Qt.TextElideMode.ElideRight, cv))
        p.restore()


class AlbumGrid(QListWidget):
    """Icon grid whose columns always fill the width (no ragged gap on the right)."""
    MIN, MAX = 150, 190

    def __init__(self, delegate):
        super().__init__()
        self.dlg = delegate
        self.setItemDelegate(delegate)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.relayout()

    def relayout(self):
        # reserve the scrollbar even when it is hidden, or the last column wraps once it appears
        sb = self.verticalScrollBar()
        w = self.viewport().width() - 4 - (0 if sb.isVisible() else self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent))
        pad = AlbumDelegate.PAD
        cols = max(1, w // (self.MIN + 2 * pad))
        cell = w // cols
        self.dlg.cover = max(96, min(self.MAX, cell - 2 * pad))
        h = self.dlg.cover + 2 * pad + self.fontMetrics().height() * 2 + 10
        if self.gridSize() != QSize(cell, h):
            self.setGridSize(QSize(cell, h))


class AlbumsPage(Page):
    def __init__(self, win, empty):
        super().__init__("Albums")
        self.win = win
        self.albums = []
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(ticon("edit-find"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(self.filter)
        shuffle = tbutton("media-playlist-shuffle", "Shuffle All")
        shuffle.clicked.connect(win.shuffle_all)
        self.tools.addWidget(shuffle)
        self.tools.addSpacing(8)
        self.tools.addWidget(self.search)
        self.delegate = AlbumDelegate(win)
        self.grid = AlbumGrid(self.delegate)
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setFrameShape(QFrame.Shape.NoFrame)
        self.grid.setMouseTracking(True)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.grid.verticalScrollBar().setSingleStep(24)
        self.grid.setSpacing(0)
        self.grid.setObjectName("AlbumGrid")
        self.grid.itemActivated.connect(lambda it: win.open_album(it.data(Qt.ItemDataRole.UserRole)["id"]))
        self.grid.itemClicked.connect(lambda it: win.open_album(it.data(Qt.ItemDataRole.UserRole)["id"]))
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self.menu)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.grid)
        self.stack.addWidget(empty)
        self.lay.addWidget(self.stack, 1)

    def set_albums(self, albums):
        self.albums = albums
        self.grid.clear()
        for a in albums:
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.UserRole, a)
            it.setToolTip(f"{a['title']}\n{a['artist']}")
            self.grid.addItem(it)
        n = len(albums)
        tracks = sum(len(a["tracks"]) for a in albums)
        self.sub.setText(f"{plural(n, 'album')} · {plural(tracks, 'song')}" if n else "")
        self.search.setEnabled(bool(n))
        self.stack.setCurrentIndex(0 if n else 1)
        self.filter(self.search.text())

    def filter(self, text):
        words = norm(text).split()
        for i in range(self.grid.count()):
            it = self.grid.item(i)
            a = it.data(Qt.ItemDataRole.UserRole)
            hay = norm(f"{a['title']} {a['artist']} {a['year'] or ''}")
            it.setHidden(not all(w in hay for w in words))

    def menu(self, pos):
        it = self.grid.itemAt(pos)
        if not it:
            return
        a = it.data(Qt.ItemDataRole.UserRole)
        m = QMenu(self)
        m.addAction(ticon("media-playback-start"), "Play", lambda: self.win.play_album(a["id"]))
        m.addAction(ticon("media-playlist-shuffle"), "Shuffle", lambda: self.win.play_album(a["id"], shuffle=True))
        m.addAction(ticon("media-playlist-append"), "Play Next", lambda: self.win.play_next(a["tracks"]))
        m.addSeparator()
        m.addAction(ticon("edit-delete"), "Delete Album from Disk…",
                    lambda: self.win.delete_tracks(a["tracks"], what=f"Move the album “{a['title']}” to the Trash?"))
        m.exec(self.grid.viewport().mapToGlobal(pos))


class AlbumPage(TracksPage):
    def __init__(self, win):
        super().__init__(win, "", searchable=False, cols=["#", "Title", "Artist", "Format", "Length"])
        self.album = None
        self.back = tbutton("go-previous", tip="Back to Albums", size=18)
        self.back.clicked.connect(lambda: win.show_page("albums"))
        self.head.insertWidget(0, self.back)
        # cover next to the title block
        top = QHBoxLayout()
        top.setSpacing(18)
        self.cover = QLabel()
        self.cover.setFixedSize(132, 132)
        top.addWidget(self.cover)
        box = QWidget()
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        self.lay.removeItem(self.head)
        self.head.setParent(None)
        self.lay.removeWidget(self.sub)
        col.addLayout(self.head)
        col.addWidget(self.sub)
        self.meta = ElidedLabel("", "Subtle")
        col.addWidget(self.meta)
        top.addWidget(box, 1, Qt.AlignmentFlag.AlignVCenter)
        self.lay.insertLayout(0, top)

    def show_album(self, a):
        self.album = a
        self.title.setText(a["title"])
        self.set_tracks(a["tracks"], sub=a["artist"])
        fmts = sorted({fmt_format(t).split(" ")[0] for t in a["tracks"] if fmt_format(t)})
        self.meta.setText(" · ".join(x for x in (str(a["year"]) if a["year"] else "",
                                                 plural(len(a["tracks"]), "song"), fmt_long(a["duration"]),
                                                 ", ".join(fmts[:3])) if x))
        self.cover.setPixmap(self.win.album_pixmap(a, 132))


# ----------------------------------------------------------------------- artists & folders

UNKNOWN_ARTIST = "Unknown Artist"
_NUM = __import__("re").compile(r"(\d+)")


def natural(s):
    """'CD2' before 'CD10', case-insensitive."""
    return [int(x) if x.isdigit() else x for x in _NUM.split(norm(s))]


def artist_sort(name):
    n = norm(name)
    return n[4:] if n.startswith("the ") else n


def group_artists(tracks):
    """One entry per track artist (spelling variants merged); songs ordered album by album, oldest first."""
    groups = {}
    for t in tracks:
        name = (t.get("artist") or "").strip()
        g = groups.setdefault(norm(name), {"names": collections.Counter(), "tracks": []})
        g["names"][name] += 1
        g["tracks"].append(t)
    out = []
    for key, g in groups.items():
        years = {}
        for t in g["tracks"]:
            a = norm(t.get("album"))
            if t.get("year"):
                years[a] = min(years.get(a, 9999), t["year"])
        g["tracks"].sort(key=lambda t: (years.get(norm(t.get("album")), 9999), norm(t.get("album")),
                                        t.get("discno") or 0, t.get("trackno") or 0, norm(t.get("title"))))
        name = g["names"].most_common(1)[0][0] or UNKNOWN_ARTIST
        out.append({"key": key, "name": name, "tracks": g["tracks"],
                    "albums": len({norm(t.get("album")) for t in g["tracks"] if t.get("album")})})
    out.sort(key=lambda a: (not a["key"], artist_sort(a["name"])))
    return out


def folder_root(path, roots):
    best = ""
    for r in roots:
        r = r.rstrip("/")
        if path.startswith(r + "/") and len(r) > len(best):
            best = r
    return best


class BrowsePage(Page):
    """Artists or Folders: a list/tree on the left, the chosen artist's or folder's songs on the right.
    Play/Shuffle on the right plays exactly that artist or folder."""

    def __init__(self, win, mode):
        super().__init__("Artists" if mode == "artists" else "Folders")
        self.win, self.mode = win, mode
        self.tracks, self.groups = [], {}
        self.sel = None              # artist key or folder path
        self.dirty = True
        self.compact = None
        self.split = split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 12, 0)
        ll.setSpacing(6)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Filter artists" if mode == "artists" else "Filter folders")
        self.find.setClearButtonEnabled(True)
        self.find.addAction(ticon("edit-find"), QLineEdit.ActionPosition.LeadingPosition)
        self.find.textChanged.connect(self.filter)
        ll.addWidget(self.find)
        if mode == "artists":
            self.view = QListWidget()
            self.view.itemSelectionChanged.connect(self.picked)
            self.view.itemActivated.connect(lambda it: self.play_key(it.data(Qt.ItemDataRole.UserRole)))
        else:
            self.view = QTreeWidget()
            self.view.setHeaderHidden(True)
            self.view.setIndentation(14)
            self.view.setAnimated(False)
            self.view.itemSelectionChanged.connect(self.picked)
            self.view.itemActivated.connect(lambda it, _c=0: self.play_key(it.data(0, Qt.ItemDataRole.UserRole)))
        self.view.setObjectName("BrowseList")
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setMouseTracking(True)
        self.view.setIconSize(QSize(16, 16))
        self.view.setItemDelegate(SideDelegate(self.view))
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.menu)
        ll.addWidget(self.view, 1)
        split.addWidget(left)

        cols = ["Title", "Album", "Year", "Format", "Length"] if mode == "artists" else \
            ["Title", "Artist", "Album", "Format", "Length"]
        self.right = TracksPage(win, "", cols=cols, empty=EmptyState(
            "view-media-artist" if mode == "artists" else "folder-music",
            "Pick an artist" if mode == "artists" else "Pick a folder",
            "Its songs show up here; Play and Shuffle play only them."))
        self.right.lay.setContentsMargins(12, 0, 0, 0)
        self.right.title.setObjectName("SubHeading")
        self.right.search.hide()          # the filter on the left is enough; keeps room for the name
        if mode == "folders":
            self.subfolders = tbutton("folder-open", checkable=True,
                                      tip="Include subfolders: also show and play the songs inside them")
            self.subfolders.setChecked(True)
            self.subfolders.toggled.connect(lambda _: self.show_selection())
            self.right.tools.insertWidget(0, self.subfolders)
        split.addWidget(self.right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([250, 700])
        self.stack = QStackedWidget()
        self.stack.addWidget(split)
        add = pbutton("Add Folder…", "list-add", default=True)
        add.clicked.connect(lambda: (win.show_page("settings"), win.settings_page.add()))
        self.stack.addWidget(EmptyState("folder-music", "No music yet",
                                        "Add a folder from your home or from another drive.", [add]))
        self.lay.addWidget(self.stack, 1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        compact = self.width() < 820
        if compact == self.compact:
            return
        self.compact = compact
        style = Qt.ToolButtonStyle.ToolButtonIconOnly if compact else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        for b in (self.right.play_btn, self.right.shuffle_btn, self.right.del_btn):
            b.setToolButtonStyle(style)
        cols = self.right.model.cols
        if "Format" in cols:
            self.right.table.setColumnHidden(cols.index("Format"), compact)
        left = 200 if compact else 250
        self.split.setSizes([left, max(300, self.width() - left)])

    # -- data
    def set_tracks(self, tracks):
        self.tracks = tracks
        self.dirty = True
        if self.isVisible():
            self.ensure()

    def ensure(self):
        if not self.dirty:
            return
        self.dirty = False
        self.view.blockSignals(True)
        self.view.clear()
        self.groups = {}
        if self.mode == "artists":
            self.build_artists()
        else:
            self.build_folders()
        self.view.blockSignals(False)
        self.stack.setCurrentIndex(0 if self.tracks else 1)
        self.filter(self.find.text())
        if not self.select(self.sel):
            self.sel = None
            self.show_selection()

    def build_artists(self):
        artists = group_artists(self.tracks)
        for a in artists:
            it = QListWidgetItem(ticon("view-media-artist"), a["name"])
            it.setData(Qt.ItemDataRole.UserRole, a["key"])
            it.setData(COUNT_ROLE, len(a["tracks"]))
            it.setToolTip(f"{a['name']}\n{plural(len(a['tracks']), 'song')}"
                          + (f" · {plural(a['albums'], 'album')}" if a["albums"] else ""))
            self.view.addItem(it)
            self.groups[a["key"]] = a
        self.sub.setText(f"{plural(len(artists), 'artist')} · {plural(len(self.tracks), 'song')}"
                         if artists else "")

    def build_folders(self):
        roots = list(self.win.lib.folders)
        tree = {}                     # dir path -> {"dirs": set(child paths), "files": [tracks], "count": n}

        def node(p):
            return tree.setdefault(p, {"dirs": set(), "files": [], "count": 0})

        for t in self.tracks:
            root = folder_root(t["path"], roots)
            if not root:
                continue
            d = os.path.dirname(t["path"])
            node(d)["files"].append(t)
            while True:
                node(d)["count"] += 1
                if d == root or len(d) <= len(root):
                    break
                parent = os.path.dirname(d)
                node(parent)["dirs"].add(d)
                d = parent

        def add(parent_item, path, text):
            n = tree[path]
            it = QTreeWidgetItem([text])
            it.setIcon(0, ticon("folder"))
            it.setData(0, Qt.ItemDataRole.UserRole, path)
            it.setData(0, COUNT_ROLE, n["count"])
            it.setToolTip(0, path)
            (parent_item.addChild if parent_item else self.view.addTopLevelItem)(it)
            for c in sorted(n["dirs"], key=lambda p: natural(os.path.basename(p))):
                add(it, c, os.path.basename(c))
            return it

        names = collections.Counter(os.path.basename(r.rstrip("/")) for r in roots)
        for r in roots:
            r = r.rstrip("/") or "/"
            base = os.path.basename(r) or r
            text = base if names[base] < 2 else f"{base} ({os.path.basename(os.path.dirname(r))})"
            if r in tree:
                add(None, r, text).setExpanded(True)
        for r in self.win.lib.missing:
            it = QTreeWidgetItem([(os.path.basename(r.rstrip("/")) or r) + " — not connected"])
            it.setIcon(0, ticon("drive-harddisk"))
            it.setToolTip(0, f"{r}\nNot available right now: connect or mount the drive (Settings → Drives)")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.view.addTopLevelItem(it)
        self.groups = tree
        self.sub.setText(f"{plural(len(roots), 'folder')} · {plural(len(self.tracks), 'song')}"
                         if self.tracks else "")

    def songs(self, key, recursive=True):
        if self.mode == "artists":
            a = self.groups.get(key)
            return list(a["tracks"]) if a else []
        if key not in self.groups:
            return []
        if not recursive:
            files = self.groups[key]["files"]
        else:
            pre = key.rstrip("/") + "/"
            files = [t for t in self.tracks if t["path"].startswith(pre)]
        return sorted(files, key=lambda t: natural(t["path"]))

    # -- selection
    def item_key(self, it):
        return it.data(Qt.ItemDataRole.UserRole) if self.mode == "artists" else it.data(0, Qt.ItemDataRole.UserRole)

    def items(self):
        if self.mode == "artists":
            return [self.view.item(i) for i in range(self.view.count())]
        out, stack = [], [self.view.topLevelItem(i) for i in range(self.view.topLevelItemCount())]
        while stack:
            it = stack.pop(0)
            out.append(it)
            stack[0:0] = [it.child(i) for i in range(it.childCount())]
        return out

    def select(self, key):
        if key is None:
            return False
        for it in self.items():
            if self.item_key(it) == key:
                self.view.setCurrentItem(it)
                it.setSelected(True)
                self.view.scrollToItem(it)
                if self.mode == "folders":
                    p = it.parent()
                    while p:
                        p.setExpanded(True)
                        p = p.parent()
                self.show_selection()
                return True
        return False

    def picked(self):
        sel = self.view.selectedItems()
        if sel:
            self.sel = self.item_key(sel[0])
            self.show_selection()

    def show_selection(self):
        key = self.sel
        rec = self.mode == "artists" or self.subfolders.isChecked()
        tracks = self.songs(key, rec) if key is not None else []
        if self.mode == "artists":
            a = self.groups.get(key)
            self.right.title.setText(a["name"] if a else "")
        else:
            self.right.title.setText(os.path.basename(key.rstrip("/")) if key else "")
        self.right.set_tracks(tracks)
        if key is not None and self.mode == "folders":
            root = folder_root(key + "/", self.win.lib.folders)
            where = os.path.relpath(key, os.path.dirname(root)) if root else key
            where = where.replace(os.sep, " › ")
            self.right.sub.setText(f"{where} · {self.right.sub.text()}" if tracks else where)

    def filter(self, text):
        words = norm(text).split()
        if self.mode == "artists":
            for it in self.items():
                it.setHidden(not all(w in norm(it.text()) for w in words))
            return

        def walk(it):
            own = all(w in norm(it.text(0)) for w in words)
            child = False
            for i in range(it.childCount()):
                child = walk(it.child(i)) or child
            # a matching folder keeps its whole subtree visible
            if own and words:
                for d in self.items_under(it):
                    d.setHidden(False)
            it.setHidden(not (own or child))
            if words and child:
                it.setExpanded(True)
            return own or child

        for i in range(self.view.topLevelItemCount()):
            walk(self.view.topLevelItem(i))

    @staticmethod
    def items_under(it):
        out, stack = [], [it.child(i) for i in range(it.childCount())]
        while stack:
            c = stack.pop()
            out.append(c)
            stack += [c.child(i) for i in range(c.childCount())]
        return out

    # -- actions
    def play_key(self, key, shuffle=False):
        tracks = self.songs(key, self.mode == "artists" or self.subfolders.isChecked())
        if tracks:
            self.win.set_shuffle(shuffle)
            self.win.play_list(tracks, random.randrange(len(tracks)) if shuffle else 0)

    def menu(self, pos):
        it = self.view.itemAt(pos)
        if not it or self.item_key(it) is None:
            return
        key = self.item_key(it)
        tracks = self.songs(key, self.mode == "artists" or self.subfolders.isChecked())
        m = QMenu(self)
        m.addAction(ticon("media-playback-start"), "Play", lambda: self.play_key(key))
        m.addAction(ticon("media-playlist-shuffle"), "Shuffle", lambda: self.play_key(key, shuffle=True))
        m.addAction(ticon("media-playlist-append"), "Play Next", lambda: self.win.play_next(tracks))
        sub = m.addMenu(ticon("view-media-playlist"), "Add to Playlist")
        sub.addAction(ticon("list-add"), "New Playlist…", lambda: self.win.new_playlist(tracks))
        names = self.win.playlists.names()
        if names:
            sub.addSeparator()
        for n in names[:30]:
            sub.addAction(n, lambda n=n: self.win.add_to_playlist(n, tracks))
        m.exec(self.view.viewport().mapToGlobal(pos))


# ----------------------------------------------------------------------- mix

class MixPage(Page):
    def __init__(self, win):
        super().__init__("Mix")
        self.win = win
        self.job = None
        self.result = None
        self.t0 = 0.0
        self.sub.setText("A playlist from your library, made on this computer.")
        form = QHBoxLayout()
        self.prompt = QLineEdit()
        self.prompt.setPlaceholderText("Describe it, e.g. “late night drive, mostly instrumental”")
        self.prompt.setClearButtonEnabled(True)
        self.prompt.returnPressed.connect(self.generate)
        form.addWidget(self.prompt, 1)
        self.count = QSpinBox()
        self.count.setRange(5, 100)
        self.count.setValue(25)
        self.count.setSuffix(" songs")
        form.addWidget(self.count)
        self.quick = pbutton("Quick Mix")
        self.quick.setToolTip("Match the words against artists, genres and titles. No model, instant.")
        self.quick.clicked.connect(self.words_mix)
        form.addWidget(self.quick)
        self.go = pbutton("Generate", default=True)
        self.go.clicked.connect(self.generate)
        form.addWidget(self.go)
        self.lay.addLayout(form)
        row = QHBoxLayout()
        self.careful = QCheckBox("Let the model order the songs (slower)")
        self.careful.setChecked(True)
        row.addWidget(self.careful)
        row.addStretch(1)
        self.model_label = label("", "Subtle")
        row.addWidget(self.model_label)
        self.lay.addLayout(row)
        st = QHBoxLayout()
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setMaximumWidth(120)
        self.busy.setTextVisible(False)
        self.busy.hide()
        st.addWidget(self.busy)
        self.status = label("", "Subtle", wrap=True)
        st.addWidget(self.status, 1)
        self.cancel = pbutton("Cancel", "process-stop")
        self.cancel.clicked.connect(self.stop)
        self.cancel.hide()
        st.addWidget(self.cancel)
        self.lay.addLayout(st)
        self.lay.addSpacing(6)
        empty = EmptyState("media-playlist-shuffle", "No mix yet",
                           "Describe a mood above, or right-click any song and choose “Similar Songs”.")
        self.page = TracksPage(win, "", searchable=False, empty=empty)
        self.page.lay.setContentsMargins(0, 0, 0, 0)
        self.page.title.setObjectName("Section")
        self.save_btn = tbutton("document-save", "Save as Playlist…")
        self.save_btn.clicked.connect(self.save)
        self.save_btn.setEnabled(False)
        self.page.tools.addWidget(self.save_btn)
        self.page.set_tracks([])
        self.show_tools(False)
        self.lay.addWidget(self.page, 1)

    def show_tools(self, on):
        for w in (self.page.play_btn, self.page.shuffle_btn, self.save_btn, self.page.title, self.page.sub):
            w.setVisible(on)

    def refresh_model(self):
        on = os.environ.get("KASSETA_VOICE") == "1"
        self.model_label.setText("Model: local service" if on else "No local model service: only Quick Mix")
        self.go.setEnabled(on)
        self.careful.setEnabled(on)

    def set_busy(self, on, text=""):
        self.busy.setVisible(on)
        self.cancel.setVisible(on)
        self.go.setEnabled(not on and os.environ.get("KASSETA_VOICE") == "1")
        self.status.setStyleSheet("")
        self.status.setText(text)

    def generate(self):
        req = self.prompt.text().strip()
        if not req or not self.go.isEnabled():
            self.prompt.setFocus()
            return
        self.job = mixer.AiMix(self.win.bridge, self.win.library_tracks, req, self.count.value(),
                               self.careful.isChecked())
        self.job.progress.connect(self.status.setText)
        self.job.done.connect(self.show_result)
        self.job.failed.connect(self.failed)
        self.set_busy(True, "Asking the local model…")
        self.t0 = time.time()
        self.job.start()

    def stop(self):
        if self.job:
            self.job.cancel()
            self.job = None
        self.set_busy(False, "Cancelled.")

    def failed(self, err):
        self.set_busy(False)
        self.status.setText(f"Failed: {err}")
        self.status.setStyleSheet(f"color: {self.win.theme.negative.name()};")
        self.job = None

    def show_result(self, res):
        took = time.time() - self.t0
        self.set_busy(False, " ".join(x for x in ((f"Done in {took:.0f} s." if took >= 1 else ""),
                                                   res.get("explain") or "") if x))
        self.job = None
        self.result = res
        self.page.title.setText(res["name"])
        self.page.set_tracks(res["tracks"])
        self.show_tools(bool(res["tracks"]))
        self.save_btn.setEnabled(bool(res["tracks"]))

    def words_mix(self):
        req = self.prompt.text().strip()
        tracks = mixer.words_mix(req, self.win.library_tracks, self.count.value()) if req else []
        if not tracks:
            self.status.setText("Nothing matched those words." if req else "Type a few words first.")
            return
        self.show_named(req[:48], tracks)

    def show_named(self, name, tracks):
        self.t0 = time.time()
        self.show_result({"name": name, "tracks": tracks, "explain": ""})

    def save(self):
        if not self.result:
            return
        name, ok = QInputDialog.getText(self, "Save Playlist", "Name:", text=self.result["name"])
        if not ok or not name.strip():
            return
        name = self.win.playlists.unique(name)
        self.win.playlists.save(name, [t["path"] for t in self.result["tracks"]])
        self.win.refresh_playlists()
        self.win.notify(f"Saved playlist “{name}”.")


# ----------------------------------------------------------------------- get music

class GetMusicPage(Page):
    """Search and download from sources that need no account."""

    def __init__(self, win):
        super().__init__("Get Music")
        self.win = win
        self.release = None
        self.results = []
        self.tracks = []
        self.sub.setText("Internet Archive and Wikimedia Commons. No accounts.")
        self.stack = QStackedWidget()
        self.lay.addWidget(self.stack, 1)

        self.go_online = pbutton("Go Online", "network-connect", default=True)
        self.go_online.clicked.connect(lambda: win.request_online(True))
        self.off = EmptyState("network-disconnect", "Kasseta is offline",
                              "Searching and downloading go through a separate network service.",
                              [self.go_online])
        self.stack.addWidget(self.off)

        on = QWidget()
        v = QVBoxLayout(on)
        v.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.source = QComboBox()
        for key, name in SOURCES:
            self.source.addItem(name, key)
        self.quality = QComboBox()
        self.quality.addItem("Prefer lossless", "lossless")
        self.quality.addItem("Prefer smaller files", "lossy")
        self.query = QLineEdit()
        self.query.setPlaceholderText("Artist, album, piece…")
        self.query.setClearButtonEnabled(True)
        self.query.returnPressed.connect(self.search)
        go = pbutton("Search", "edit-find", default=True)
        go.clicked.connect(self.search)
        bar.addWidget(self.source)
        bar.addWidget(self.query, 1)
        bar.addWidget(self.quality)
        bar.addWidget(go)
        v.addLayout(bar)
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        self.res_model = TrackModel(["Title", "Artist", "Year", "Format"])
        self.res_table = TrackTable(self.res_model, sortable=False)
        self.res_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.res_table.selectionModel().currentRowChanged.connect(lambda cur, _p: self.open_result(cur))
        self.res_table.activated_track.connect(self.result_activated)
        split.addWidget(self.res_table)
        lower = QWidget()
        ll = QVBoxLayout(lower)
        ll.setContentsMargins(0, 6, 0, 0)
        th = QHBoxLayout()
        self.tracks_label = label("Tracks", "Section")
        th.addWidget(self.tracks_label, 1)
        self.dl_sel = tbutton("download", "Download Selected")
        self.dl_sel.clicked.connect(lambda: self.download(self.trk_table.selected_rows()))
        self.dl_all = tbutton("download", "Download All")
        self.dl_all.clicked.connect(lambda: self.download(list(range(len(self.tracks)))))
        th.addWidget(self.dl_sel)
        th.addWidget(self.dl_all)
        ll.addLayout(th)
        self.trk_model = TrackModel(["Title", "Artist", "Format", "Length", "Size"])
        self.trk_table = TrackTable(self.trk_model, sortable=False)
        self.trk_table.activated_track.connect(lambda r: self.download([r]))
        ll.addWidget(self.trk_table, 1)
        split.addWidget(lower)
        split.setSizes([300, 260])
        v.addWidget(split, 1)
        dh = QHBoxLayout()
        self.dl_label = label("Downloads", "Section")
        dh.addWidget(self.dl_label, 1)
        self.retry_btn = tbutton("view-refresh", "Retry Failed")
        self.retry_btn.clicked.connect(self.retry_failed)
        self.clear_btn = tbutton("edit-clear-history", "Clear Finished")
        self.clear_btn.clicked.connect(self.clear_finished)
        dh.addWidget(self.retry_btn, 0, Qt.AlignmentFlag.AlignBottom)
        dh.addWidget(self.clear_btn, 0, Qt.AlignmentFlag.AlignBottom)
        v.addLayout(dh)
        self.jobs, self.pending, self.active = [], collections.deque(), 0
        self.dl_list = QTreeWidget()
        self.dl_list.setHeaderLabels(["Track", "Status", "Progress"])
        self.dl_list.setRootIsDecorated(False)
        self.dl_list.setFrameShape(QFrame.Shape.NoFrame)
        self.dl_list.setMaximumHeight(150)
        self.dl_list.header().setStretchLastSection(False)
        self.dl_list.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.dl_list.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.dl_list.setColumnWidth(2, 150)
        v.addWidget(self.dl_list)
        self.update_dl_buttons()
        self.state = label("", "Subtle")
        v.addWidget(self.state)
        v.addSpacing(8)
        self.stack.addWidget(on)
        self.set_tracks([])

    def refresh(self):
        if os.environ.get("KASSETA_NETD") != "1":
            self.off.title.setText("Online features are not installed")
            self.off.text.setText("enableOnline = false in /etc/nixos/kasseta.nix. Everything else works offline.")
            self.go_online.hide()
            self.stack.setCurrentIndex(0)
        elif not self.win.online:
            self.go_online.show()
            self.stack.setCurrentIndex(0)
        else:
            self.stack.setCurrentIndex(1)
            self.win.bridge.request({"t": "net", "op": "status"}, self.got_status)

    def got_status(self, msg):
        text = "Network service is ready." if msg.get("ok") else (msg.get("error") or "")
        self.state.setText(text)
        self.win.settings_page.net_state.setText(text)

    def search(self):
        q = self.query.text().strip()
        if not q:
            return
        self.state.setText("Searching…")
        src = self.source.currentData()

        def done(msg):
            if not msg.get("ok"):
                self.state.setText("Search failed: " + (msg.get("error") or ""))
                return
            self.results = msg.get("results") or []
            self.release = None
            self.res_model.set_rows(self.results)
            self.res_table.setVisible(src != "commons")       # Commons has single files, no releases
            if src == "commons":
                self.set_tracks(self.results, "Files")
                self.state.setText(plural(len(self.results), "file"))
            else:
                self.set_tracks([])
                self.state.setText(f"{plural(len(self.results), 'release')}. Select one to see its tracks.")
        self.win.bridge.request({"t": "net", "op": "search", "source": src, "text": q[:200]}, done)

    def set_tracks(self, tracks, text="Tracks"):
        self.tracks = tracks
        self.trk_model.set_rows(tracks)
        self.tracks_label.setText(f"{text} ({len(tracks)})" if tracks else text)
        self.dl_sel.setEnabled(bool(tracks))
        self.dl_all.setEnabled(bool(tracks))

    def open_result(self, cur):
        if not cur.isValid():
            return
        row = self.res_table.to_src(cur)
        r = self.results[row] if 0 <= row < len(self.results) else None
        if not r or r.get("kind") != "release":
            return
        self.release = r
        self.tracks_label.setText("Tracks (loading…)")

        def done(msg):
            if self.release is not r:
                return
            if not msg.get("ok"):
                self.tracks_label.setText("Tracks: " + (msg.get("error") or "failed"))
                return
            self.set_tracks(msg.get("tracks") or [], r.get("title") or "Tracks")
        self.win.bridge.request({"t": "net", "op": "tracks", "id": r["id"], "quality": self.quality.currentData()}, done)

    def result_activated(self, row):
        if 0 <= row < len(self.results) and self.results[row].get("kind") == "track":
            self.download([row])

    def download(self, rows):
        for r in rows:
            if 0 <= r < len(self.tracks):
                t = dict(self.tracks[r])
                self.start_download(t, self.release if t["source"] == "ia" else None)

    # One or two files at a time: "Download All" used to fire every track at once, and kasseta-netd
    # (4 at a time) answered the rest with "service busy" - that is why some songs never arrived.
    PARALLEL = 2
    PERMANENT = ("bad request", "offline", "not an audio file", "too large", "not installed", "bad track id",
                 "file not found", "unknown source", "not an allowed host")

    def start_download(self, meta, release, force=False):
        key = f"{meta.get('source')}:{meta.get('id')}"
        if any(j["key"] == key for j in self.jobs if j["state"] in ("queued", "active", "retry")):
            self.win.notify("Already in the download list.")
            return
        name = " - ".join(x for x in (meta.get("artist"), meta.get("title")) if x)
        item = QTreeWidgetItem([name, ""])
        self.dl_list.insertTopLevelItem(0, item)
        job = {"key": key, "meta": meta, "release": release, "item": item, "tries": 0, "state": "new"}
        self.jobs.append(job)
        self.queue_job(job, force)

    def queue_job(self, job, force=False):
        item = job["item"]
        self.dl_list.removeItemWidget(item, 2)
        if not force:
            have = self.win.find_existing(job["meta"])
            if have:
                job["state"] = "exists"
                item.setText(1, "Already in your library")
                item.setToolTip(1, have)
                self.item_button(job, "Download Anyway", lambda: self.queue_job(job, force=True))
                self.update_dl_buttons()
                return
        job["state"] = "queued"
        item.setText(1, "Queued")
        item.setToolTip(1, "")
        self.pending.append(job)
        self.pump()

    def item_button(self, job, text, fn):
        b = QToolButton()
        b.setText(text)
        b.setAutoRaise(True)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(fn)
        self.dl_list.setItemWidget(job["item"], 2, b)

    def pump(self):
        while self.active < self.PARALLEL and self.pending:
            self.run_job(self.pending.popleft())
        self.update_dl_buttons()

    def run_job(self, job):
        meta, item = job["meta"], job["item"]
        job["state"] = "active"
        self.active += 1
        item.setText(1, "Starting" if not job["tries"] else f"Starting (try {job['tries'] + 1})")
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setMaximumHeight(12)
        self.dl_list.setItemWidget(item, 2, bar)

        def progress(msg):
            item.setText(1, "Downloading")
            if msg.get("size", 0) > 0:
                bar.setRange(0, 100)
                bar.setValue(int(msg["got"] * 100 / msg["size"]))

        def done(msg):
            self.active -= 1
            if not msg.get("ok"):
                self.failed(job, str(msg.get("error") or "unknown error"))
            else:
                bar.setRange(0, 100)
                bar.setValue(100)
                item.setText(1, "Tagging")
                self.finish(job, msg)
            self.pump()
        self.win.bridge.request({"t": "net", "op": "download", "source": meta["source"], "id": meta["id"],
                                 "quality": self.quality.currentData()}, done, progress)

    def failed(self, job, err):
        item = job["item"]
        self.dl_list.removeItemWidget(item, 2)
        if job["tries"] < 2 and not any(w in err.lower() for w in self.PERMANENT):
            job["tries"] += 1
            job["state"] = "retry"
            item.setText(1, f"Network hiccup, retrying… ({err[:60]})")
            QTimer.singleShot(4000 * job["tries"], lambda: self.requeue(job))
            return
        job["state"] = "failed"
        item.setText(1, f"Failed: {err}")
        item.setToolTip(1, err)
        self.item_button(job, "Retry", lambda: self.retry(job))
        self.update_dl_buttons()

    def requeue(self, job):
        if job["state"] == "retry":
            job["state"] = "queued"
            job["item"].setText(1, "Queued")
            self.pending.appendleft(job)
            self.pump()

    def retry(self, job):
        job["tries"] = 0
        self.queue_job(job)              # checks again first: maybe the song is already there

    def retry_failed(self):
        for j in [j for j in self.jobs if j["state"] == "failed"]:
            self.retry(j)

    def clear_finished(self):
        for j in [j for j in self.jobs if j["state"] in ("done", "exists", "failed")]:
            self.dl_list.takeTopLevelItem(self.dl_list.indexOfTopLevelItem(j["item"]))
            self.jobs.remove(j)
        self.update_dl_buttons()

    def update_dl_buttons(self):
        states = [j["state"] for j in self.jobs]
        nfail = states.count("failed")
        self.retry_btn.setEnabled(bool(nfail))
        self.retry_btn.setText(f"Retry Failed ({nfail})" if nfail else "Retry Failed")
        self.clear_btn.setEnabled(any(s in ("done", "exists", "failed") for s in states))
        busy = sum(s in ("queued", "active", "retry") for s in states)
        self.dl_label.setText(f"Downloads · {busy} in progress" if busy else "Downloads")

    def finish(self, job, msg):
        meta, release, item = job["meta"], job["release"], job["item"]
        path = msg.get("path") or ""
        if not path.startswith(INCOMING + "/") or not os.path.isfile(path):
            self.failed(job, "file missing after download")
            return

        def place(cover):
            try:
                try:
                    tagger.write_tags(path, meta, cover)
                except Exception as ex:      # noqa: BLE001 - untagged is still playable
                    print("tags:", ex)
                ext = os.path.splitext(path)[1].lstrip(".")
                final = tagger.unique_path(tagger.folder_for(DOWNLOADS, meta), tagger.file_name(meta, ext))
                shutil.move(path, final)
                t = self.win.lib.add_file(final, DOWNLOADS)
            except Exception as ex:          # noqa: BLE001 - disk full, permissions…
                self.failed(job, f"could not save: {ex}")
                return
            self.dl_list.removeItemWidget(item, 2)
            job["state"] = "done"
            item.setText(1, f"Done · {fmt_format(t)}")
            item.setToolTip(0, final)
            self.win.remember_download(job["key"], final)
            self.win.schedule_reload()
            self.update_dl_buttons()

        if release:
            self.win.bridge.request({"t": "net", "op": "cover", "source": "ia", "id": release["id"]},
                                    lambda m: place(base64.b64decode(m["image"]) if m.get("ok") else None))
        else:
            place(None)


# ----------------------------------------------------------------------- settings

class SettingsPage(Page):
    def __init__(self, win):
        super().__init__("Settings")
        self.win = win
        self.drives = []
        self.sub.setText("Kasseta only sees the folders listed here" +
                         (" (editing allowed)." if win.editable else ", read-only."))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("SettingsBody")
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 8, 16)
        v.setSpacing(6)
        scroll.setWidget(body)
        self.lay.addWidget(scroll, 1)

        v.addWidget(label("Music Folders", "Section"))
        self.list = QListWidget()
        self.list.setIconSize(QSize(20, 20))
        self.list.itemSelectionChanged.connect(self.update_buttons)
        v.addWidget(self.list)
        row = QHBoxLayout()
        add = pbutton("Add Folder…", "list-add")
        add.clicked.connect(lambda: self.add())
        self.rm = pbutton("Remove", "list-remove")
        self.rm.clicked.connect(self.remove)
        rescan = pbutton("Rescan", "view-refresh")
        rescan.clicked.connect(win.start_scan)
        for b in (add, self.rm, rescan):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.status = label("", "Subtle", wrap=True)
        v.addWidget(self.status)

        v.addWidget(label("Drives", "Section"))
        v.addWidget(label("Other disks, e.g. Windows (NTFS) or exFAT drives. Mount one, then add a folder from it. "
                          "A drive with a saved folder is mounted automatically when Kasseta starts.", "Subtle",
                          wrap=True))
        self.drive_list = QTreeWidget()
        self.drive_list.setHeaderLabels(["Drive", "Format", "Size", "Location"])
        self.drive_report = []
        self.drive_list.setRootIsDecorated(False)
        self.drive_list.setIconSize(QSize(20, 20))
        hd = self.drive_list.header()
        hd.setStretchLastSection(True)
        hd.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hd.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hd.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.drive_list.itemSelectionChanged.connect(self.update_buttons)
        self.drive_list.itemDoubleClicked.connect(lambda *_: self.drive_action())
        v.addWidget(self.drive_list)
        row = QHBoxLayout()
        self.mount_btn = pbutton("Mount", "drive-harddisk")
        self.mount_btn.clicked.connect(self.drive_action)
        refresh = pbutton("Refresh", "view-refresh")
        refresh.clicked.connect(self.refresh_drives)
        row.addWidget(self.mount_btn)
        row.addWidget(refresh)
        row.addStretch(1)
        v.addLayout(row)
        self.drive_status = label("", "Subtle", wrap=True)
        v.addWidget(self.drive_status)

        v.addWidget(label("Plasma", "Section"))
        self.mpris = QCheckBox("Panel widget, media controls and media keys (filtered D-Bus)")
        self.mpris.setChecked(os.environ.get("KASSETA_MPRIS") == "1")
        self.mpris.toggled.connect(self.toggle_mpris)
        v.addWidget(self.mpris)
        self.vis = QCheckBox("Spectrum bars in the panel widget")
        self.vis.toggled.connect(win.set_vis)
        v.addWidget(self.vis)
        v.addWidget(label("Add the widget: right-click the panel → Add Widgets… → Kasseta. When the widget is on the "
                          "panel, closing this window keeps the music playing.", "Subtle", wrap=True))

        v.addWidget(label("Playback", "Section"))
        grid = QHBoxLayout()
        grid.addWidget(QLabel("Volume leveling:"))
        self.gain = QComboBox()
        for text, key in (("Off", "off"), ("ReplayGain: per song", "track"), ("ReplayGain: per album", "album"),
                          ("Level out on the fly (no tags needed)", "auto")):
            self.gain.addItem(text, key)
        self.gain.currentIndexChanged.connect(lambda _i: win.set_gain(self.gain.currentData()))
        grid.addWidget(self.gain)
        grid.addStretch(1)
        v.addLayout(grid)
        v.addWidget(label("ReplayGain uses the loudness tags in your files (taggers like foobar2000, beets or "
                          "MusicBrainz Picard write them). “Level out” evens loud and quiet songs live.", "Subtle",
                          wrap=True))
        self.gapless = QCheckBox("Gapless playback: no pause between songs (live albums, DJ mixes)")
        self.gapless.toggled.connect(lambda on: win.set_transitions(gapless=on))
        v.addWidget(self.gapless)
        xr = QHBoxLayout()
        xr.addWidget(QLabel("Crossfade:"))
        self.xfade = QSpinBox()
        self.xfade.setRange(0, 12)
        self.xfade.setSuffix(" s")
        self.xfade.setSpecialValueText("Off")
        self.xfade.valueChanged.connect(lambda n: win.set_transitions(crossfade=n))
        xr.addWidget(self.xfade)
        xr.addWidget(label("the end of a song fades out while the next fades in (replaces gapless)", "Subtle"))
        xr.addStretch(1)
        v.addLayout(xr)

        v.addWidget(label("Files", "Section"))
        self.editable = QCheckBox("Allow editing tags and renaming files in my folders")
        self.editable.setChecked(win.editable)
        self.editable.clicked.connect(lambda on: win.bridge.send({"t": "set-editable", "on": on}))
        v.addWidget(self.editable)
        v.addWidget(label("Off: Kasseta only reads your folders (downloads stay editable). On: it may write tags and "
                          "move files inside them. Kasseta restarts to apply.", "Subtle", wrap=True))

        v.addWidget(label("Network", "Section"))
        self.online = QCheckBox("Online: allow Get Music to search and download")
        self.online.clicked.connect(lambda on: win.request_online(on))
        v.addWidget(self.online)
        v.addWidget(label("The player itself has no network access. Downloads go through the kasseta-netd service.",
                          "Subtle", wrap=True))
        self.net_state = label("", "Subtle")
        v.addWidget(self.net_state)
        v.addStretch(1)
        self.update_buttons()

    def show_sound(self, gain, gapless, crossfade):
        for w in (self.gain, self.gapless, self.xfade):
            w.blockSignals(True)
        self.gain.setCurrentIndex(max(0, self.gain.findData(gain)))
        self.gapless.setChecked(gapless)
        self.xfade.setValue(crossfade)
        for w in (self.gain, self.gapless, self.xfade):
            w.blockSignals(False)

    @staticmethod
    def fit(view, rows, header=0):
        """Height for 2..7 rows: no big empty box, no tiny scroller."""
        row_h = max(24, view.fontMetrics().height() + 12)
        view.setFixedHeight(header + max(2, min(7, rows)) * row_h + 2 * view.frameWidth() + 4)

    # folders
    def refresh(self, folders, missing):
        self.list.clear()
        for f in folders:
            note = "   ·  downloads" if f == DOWNLOADS else ""
            note += "   ·  not found (drive not mounted?)" if f in missing else ""
            it = QListWidgetItem(ticon("download" if f == DOWNLOADS else "folder-music"), f + note)
            it.setData(Qt.ItemDataRole.UserRole, f)
            if f in missing:
                it.setForeground(self.palette().color(QPalette.ColorRole.PlaceholderText))
            self.list.addItem(it)
        self.fit(self.list, len(folders))
        self.update_buttons()

    def add(self, start=None):
        self.status.setText("Opening the folder picker (separate read-only sandbox)…")
        msg = {"t": "pick-folder"}
        if start:
            msg["start"] = start
        self.win.bridge.send(msg)

    def remove(self):
        it = self.list.currentItem()
        if not it:
            return
        f = it.data(Qt.ItemDataRole.UserRole)
        if QMessageBox.question(self, "Remove Folder", f"Stop using “{f}”?\nFiles on disk are not touched.") \
                == QMessageBox.StandardButton.Yes:
            self.win.bridge.send({"t": "remove-folder", "path": f})

    def toggle_mpris(self, on):
        self.win.bridge.send({"t": "set-mpris", "on": on})
        self.win.notify("Takes effect the next time Kasseta starts.")

    # drives
    def refresh_drives(self):
        self.drive_status.setText("Looking for drives…")
        self.win.bridge.send({"t": "drives"})

    def set_drives(self, lst):
        self.drives = [d for d in lst if isinstance(d, dict) and isinstance(d.get("dev"), str)]
        self.drive_list.clear()
        for d in self.drives:
            name = d.get("label") or os.path.basename(d["dev"])
            note = d.get("note") if isinstance(d.get("note"), str) else ""
            it = QTreeWidgetItem([name, (d.get("fstype") or "").upper(), fmt_size(d.get("size") or 0),
                                  d.get("mount") or (note.split(":")[0][:1].upper() + note.split(":")[0][1:] if note else "Not mounted")])
            it.setIcon(0, ticon("drive-harddisk"))
            it.setToolTip(0, d["dev"])
            if note:
                it.setToolTip(3, note)
            it.setData(0, Qt.ItemDataRole.UserRole, d)
            self.drive_list.addTopLevelItem(it)
        self.fit(self.drive_list, len(self.drives), self.drive_list.header().sizeHint().height())
        if self.drives:
            self.drive_status.setText("")
        else:
            seen = "; ".join(r for r in self.drive_report[:12] if isinstance(r, str))
            self.drive_status.setText("No other drives found." + (f"\nSeen: {seen}" if seen else ""))
        self.update_buttons()

    def drive_action(self):
        it = self.drive_list.currentItem()
        d = it.data(0, Qt.ItemDataRole.UserRole) if it else None
        if not d:
            return
        if d.get("mount"):
            self.add(start=d["mount"])
        else:
            self.drive_status.setText(f"Mounting {d.get('label') or d['dev']}…")
            self.mount_btn.setEnabled(False)
            self.win.bridge.send({"t": "mount", "dev": d["dev"]})

    def mount_result(self, msg):
        if msg.get("ok"):
            self.drive_status.setText(f"Mounted at {msg.get('path')}. Now add a folder from it.")
        else:
            self.drive_status.setText("Could not mount: " + (msg.get("error") or "unknown error"))
        self.update_buttons()

    def update_buttons(self):
        self.rm.setEnabled(self.list.currentItem() is not None)
        it = self.drive_list.currentItem()
        d = it.data(0, Qt.ItemDataRole.UserRole) if it else None
        self.mount_btn.setEnabled(bool(d))
        mounted = bool(d and d.get("mount"))
        locked = bool(d and (d.get("note") or "").startswith("encrypted"))
        if d and d.get("note"):
            self.drive_status.setText(d["note"])
        self.mount_btn.setEnabled(bool(d) and not locked)
        self.mount_btn.setText("Add Folder From Here…" if mounted else "Mount")
        self.mount_btn.setIcon(ticon("list-add" if mounted else "drive-harddisk"))


# ======================================================================= player bar

class PlayerBar(QFrame):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("PlayerBar")
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 10, 18, 10)
        h.setSpacing(12)
        self.cover = QLabel()
        self.cover.setFixedSize(48, 48)
        self.cover.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cover.mousePressEvent = lambda _e: win.go_to_current_album()
        h.addWidget(self.cover)
        tc = QVBoxLayout()
        tc.setSpacing(1)
        tc.addStretch(1)
        self.title = ElidedLabel("", "BarTitle")
        self.artist = ElidedLabel("", "Subtle")
        tc.addWidget(self.title)
        tc.addWidget(self.artist)
        tc.addStretch(1)
        tw = QWidget()
        tw.setLayout(tc)
        tw.setFixedWidth(230)
        h.addWidget(tw)

        center = QVBoxLayout()
        center.setSpacing(2)
        ctr = QHBoxLayout()
        ctr.setSpacing(4)
        self.shuffle = tbutton("media-playlist-shuffle", tip="Shuffle", checkable=True, size=16)
        self.shuffle.clicked.connect(lambda: win.set_shuffle(self.shuffle.isChecked()))
        self.prev = tbutton("media-skip-backward", tip="Previous (Ctrl+Left)", size=20)
        self.prev.clicked.connect(win.prev)
        self.play = tbutton("media-playback-start", tip="Play/Pause (Space)", size=26)
        self.play.setObjectName("PlayButton")
        self.play.clicked.connect(win.toggle_play)
        self.next = tbutton("media-skip-forward", tip="Next (Ctrl+Right)", size=20)
        self.next.clicked.connect(win.next)
        self.repeat = tbutton("media-playlist-repeat", tip="Repeat: off", checkable=True, size=16)
        self.repeat.clicked.connect(win.cycle_repeat)
        ctr.addStretch(1)
        for b in (self.shuffle, self.prev, self.play, self.next, self.repeat):
            ctr.addWidget(b)
        ctr.addStretch(1)
        center.addLayout(ctr)
        sk = QHBoxLayout()
        sk.setSpacing(8)
        self.t_pos = label("0:00", "Time")
        self.t_dur = label("0:00", "Time")
        fm = self.fontMetrics()
        for t in (self.t_pos, self.t_dur):
            t.setFixedWidth(fm.horizontalAdvance("00:00:00"))
        self.t_pos.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.seek = SeekSlider(Qt.Orientation.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.setEnabled(False)
        self.seek.sliderPressed.connect(lambda: setattr(win, "seeking", True))
        self.seek.sliderReleased.connect(win.do_seek)
        sk.addWidget(self.t_pos)
        sk.addWidget(self.seek, 1)
        sk.addWidget(self.t_dur)
        center.addLayout(sk)
        h.addLayout(center, 1)

        self.bm_btn = tbutton("bookmarks", tip="Bookmarks (Ctrl+B adds one here)", size=16)
        self.bm_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.bm_menu = QMenu(self.bm_btn)
        self.bm_menu.aboutToShow.connect(win.fill_bookmarks)
        self.bm_btn.setMenu(self.bm_menu)
        self.bm_btn.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        h.addWidget(self.bm_btn)
        self.vol_btn = tbutton("audio-volume-high", tip="Mute", size=16)
        self.vol_btn.clicked.connect(win.toggle_mute)
        h.addWidget(self.vol_btn)
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(0, 130)
        self.vol.setFixedWidth(96)
        self.vol.valueChanged.connect(win.set_volume)
        h.addWidget(self.vol)
        self.set_cover(None)

    def set_cover(self, pm):
        self.cover.setPixmap(rounded(pm, 48, self.devicePixelRatioF() or 1.0, 5,
                                     self.palette().color(QPalette.ColorRole.AlternateBase)))


# ======================================================================= window

class MainWindow(QMainWindow):
    def __init__(self, theme, bridge, folders):
        super().__init__()
        self.theme, self.bridge = theme, bridge
        _fallback_color[0] = theme.text.name()
        self.setWindowTitle("Kasseta")
        self.setWindowIcon(QIcon.fromTheme("kasseta", icons.app_icon()))
        self.setMinimumSize(760, 500)
        os.makedirs(DATA, mode=0o700, exist_ok=True)
        self.lib = Library(DATA, folders)
        self.playlists = Playlists(DATA)
        self.engine = Engine()
        self.thumbs = Thumbs(DATA)
        self.thumbs.ready.connect(self.thumb_ready)
        self.thumb_cache = {}
        self.library_tracks = []
        self.albums = []
        self.queue, self.order, self.pos = [], [], -1
        self.current = None
        self.shuffle, self.repeat, self.volume, self.muted = False, "off", 80, False
        self.online = os.environ.get("KASSETA_ONLINE") == "1"
        self.duration = 0.0
        self.seeking = False
        self.cover_saved = False
        self.cover_rev = 0
        self.mpris = None
        self.quitting = False
        self.restart_after = False
        self.current_playlist = None
        self.panel_seen = 0.0
        self.marks = []                  # songs queued by hand: they play next, in this order
        self.gain, self.crossfade, self.gapless, self.xf_done = "off", 0, True, False
        self.editable = os.environ.get("KASSETA_EDITABLE") == "1"
        self.bookmarks = self.load_json("bookmarks.json", [])
        self.covers = CoverLoader()
        self.covers.loaded.connect(self.cover_loaded)
        self.downloaded = self.load_downloaded()
        self.reload_timer = QTimer(self, singleShot=True, interval=700, timeout=self.reload_library)
        self.build()
        self.engine.position.connect(self.on_position)
        self.engine.duration.connect(self.on_duration)
        self.engine.paused.connect(self.on_paused)
        self.engine.ended.connect(lambda: self.next(auto=True))
        self.engine.advanced.connect(self.on_advanced)
        self.engine.failed.connect(self.on_failed)
        bridge.message.connect(self.on_message)
        self.reload_library()
        self.load_state()
        self.start_scan()
        self.save_timer = QTimer(self, interval=15000, timeout=self.save_state)
        self.save_timer.start()
        if os.environ.get("KASSETA_MPRIS") == "1":
            try:
                from .mpris import Mpris
                self.mpris = Mpris(self, COVER_FILE)
            except Exception as ex:      # noqa: BLE001 - the player works without MPRIS
                print("MPRIS:", ex)
        self.bridge.send({"t": "drives"})

    # ------------------------------------------------------------- layout
    def build(self):
        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        body = QHBoxLayout()
        body.setSpacing(0)
        v.addLayout(body, 1)

        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(196)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(8, 12, 8, 8)
        sl.setSpacing(2)
        self.nav = self.nav_list([("songs", "Songs", "view-media-track"), ("albums", "Albums", "media-album-cover"),
                                  ("artists", "Artists", "view-media-artist"), ("folders", "Folders", "folder"),
                                  ("mix", "Mix", "media-playlist-shuffle"), ("get", "Get Music", "download"),
                                  ("stats", "Stats", "view-statistics")])
        sl.addWidget(self.nav)
        sl.addSpacing(10)
        ph = QHBoxLayout()
        ph.setContentsMargins(8, 0, 0, 0)
        ph.addWidget(label("Playlists", "SideSection"), 1)
        newpl = tbutton("list-add", tip="New Playlist", size=14)
        newpl.clicked.connect(lambda: self.new_playlist())
        ph.addWidget(newpl)
        sl.addLayout(ph)
        self.pl_list = QListWidget()
        self.pl_list.setObjectName("SideList")
        self.pl_list.setIconSize(QSize(16, 16))
        self.pl_list.setMouseTracking(True)
        self.pl_list.setItemDelegate(SideDelegate(self.pl_list))
        self.pl_list.itemClicked.connect(lambda it: self.open_playlist(it.data(Qt.ItemDataRole.UserRole)))
        self.pl_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.pl_list.customContextMenuRequested.connect(self.playlist_menu)
        sl.addWidget(self.pl_list, 1)
        self.pl_hint = label("No playlists yet", "SideHint")
        sl.addWidget(self.pl_hint)
        self.nav_bottom = self.nav_list([("settings", "Settings", "configure")])
        sl.addWidget(self.nav_bottom)
        body.addWidget(side)

        content = QWidget()
        content.setObjectName("Content")
        cl = QVBoxLayout(content)
        cl.setContentsMargins(0, 0, 0, 0)
        self.pages = QStackedWidget()
        cl.addWidget(self.pages)
        add = pbutton("Add Folder…", "list-add", default=True)
        add.clicked.connect(lambda: (self.show_page("settings"), self.settings_page.add()))
        drives = pbutton("Drives…", "drive-harddisk")
        drives.clicked.connect(lambda: self.show_page("settings"))
        lib_empty = EmptyState("folder-music", "No music yet",
                               "Add a folder from your home or from another drive (NTFS, exFAT…).", [add, drives])
        add2 = pbutton("Add Folder…", "list-add", default=True)
        add2.clicked.connect(lambda: (self.show_page("settings"), self.settings_page.add()))
        alb_empty = EmptyState("media-album-cover", "No albums yet", "Albums appear here once Kasseta finds music.",
                               [add2])
        self.songs_page = TracksPage(self, "Songs", empty=lib_empty)
        tools = tbutton("tools", "Tools", tip="Check the library, remove duplicates, rename files by tags")
        tools.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        tm = QMenu(tools)
        tm.addAction(ticon("dialog-error"), "Check Library…", self.check_library)
        tm.addAction(ticon("edit-copy"), "Remove Duplicates…", self.remove_duplicates)
        tm.addAction(ticon("document-edit"), "Rename Files by Tags…",
                     lambda: self.rename_files([self.songs_page.model.rows[i] for i in
                                                (self.songs_page.table.selected_rows() or
                                                 self.songs_page.table.visible_rows())]))
        tools.setMenu(tm)
        self.songs_page.tools.insertWidget(3, tools)
        self.albums_page = AlbumsPage(self, alb_empty)
        self.album_page = AlbumPage(self)
        self.artists_page = BrowsePage(self, "artists")
        self.folders_page = BrowsePage(self, "folders")
        self.playlist_page = TracksPage(self, "Playlist", empty=EmptyState(
            "view-media-playlist", "Empty playlist", "Right-click songs → Add to Playlist."))
        self.pl_rename = tbutton("document-edit", tip="Rename Playlist")
        self.pl_rename.clicked.connect(lambda: self.rename_playlist(self.current_playlist))
        self.pl_delete = tbutton("edit-delete", tip="Delete Playlist")
        self.pl_delete.clicked.connect(lambda: self.delete_playlist(self.current_playlist))
        self.playlist_page.tools.insertWidget(2, self.pl_rename)
        self.playlist_page.tools.insertWidget(3, self.pl_delete)
        self.mix_page = MixPage(self)
        self.get_page = GetMusicPage(self)
        self.settings_page = SettingsPage(self)
        from .extras import StatsPage
        self.stats_page = StatsPage(self)
        for p in (self.stats_page, self.songs_page, self.albums_page, self.album_page, self.artists_page, self.folders_page,
                  self.playlist_page, self.mix_page,
                  self.get_page, self.settings_page):
            self.pages.addWidget(p)
        body.addWidget(content, 1)
        self.toast = Toast(content)
        self.bar = PlayerBar(self)
        v.addWidget(self.bar)
        self.settings_page.online.setChecked(self.online)
        self.show_page("albums")
        self.refresh_playlists()
        self.settings_page.refresh(self.lib.folders + self.lib.missing, self.lib.missing)
        self.mix_page.refresh_model()
        for seq, fn in (("Space", self.toggle_play), ("Ctrl+Right", self.next), ("Ctrl+Left", self.prev),
                        ("Ctrl+F", self.focus_search), ("Media Play", self.toggle_play), ("Media Next", self.next),
                        ("Media Previous", self.prev), ("Ctrl+Q", self.quit), ("Ctrl+W", self.close),
                        ("Ctrl+B", self.add_bookmark),
                        ("Ctrl+Up", lambda: self.set_volume(self.volume + 5)),
                        ("Ctrl+Down", lambda: self.set_volume(self.volume - 5))):
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(fn)

    def nav_list(self, entries):
        lst = QListWidget()
        lst.setObjectName("SideList")
        lst.setIconSize(QSize(18, 18))
        lst.setMouseTracking(True)
        lst.setItemDelegate(SideDelegate(lst))
        lst.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lst.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for key, text, ic in entries:
            it = QListWidgetItem(ticon(ic), text)
            it.setData(Qt.ItemDataRole.UserRole, key)
            lst.addItem(it)
        lst.setFixedHeight(len(entries) * SideDelegate.row_height(lst.fontMetrics()) + 2 * lst.frameWidth() + 2)
        lst.itemClicked.connect(lambda it: self.show_page(it.data(Qt.ItemDataRole.UserRole)))
        return lst

    # ------------------------------------------------------------- navigation
    def show_page(self, key):
        page = {"songs": self.songs_page, "albums": self.albums_page, "album": self.album_page,
                "artists": self.artists_page, "folders": self.folders_page, "stats": self.stats_page, "playlist": self.playlist_page, "mix": self.mix_page, "get": self.get_page,
                "settings": self.settings_page}[key]
        nav_key = "albums" if key == "album" else key
        for lst in (self.nav, self.nav_bottom):
            lst.blockSignals(True)
            lst.clearSelection()
            lst.setCurrentRow(-1)
            for i in range(lst.count()):
                if lst.item(i).data(Qt.ItemDataRole.UserRole) == nav_key:
                    lst.setCurrentRow(i)
            lst.blockSignals(False)
        if key != "playlist":
            self.pl_list.clearSelection()
            self.pl_list.setCurrentRow(-1)
        if key == "get":
            self.get_page.refresh()
        if key == "settings":
            self.settings_page.refresh_drives()
        if isinstance(page, BrowsePage):
            page.ensure()
        if key == "stats":
            self.stats_page.refresh()
        self.pages.setCurrentWidget(page)

    def focus_search(self):
        page = self.pages.currentWidget()
        if isinstance(page, BrowsePage):
            page.find.setFocus()
            page.find.selectAll()
        elif isinstance(page, (TracksPage, AlbumsPage)) and getattr(page, "search", None):
            page.search.setFocus()
            page.search.selectAll()
        elif page is self.get_page:
            self.get_page.query.setFocus()
        else:
            self.show_page("songs")
            self.songs_page.search.setFocus()

    def notify(self, text, ms=3500):
        self.toast.show_text(text, ms)

    def raise_window(self):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def quit(self):
        self.quitting = True
        self.close()

    # ------------------------------------------------------------- library
    def reload_library(self):
        self.library_tracks = self.lib.all()
        self.albums = group_albums(self.library_tracks)
        self.songs_page.set_tracks(self.library_tracks)
        self.albums_page.set_albums(self.albums)
        self.artists_page.set_tracks(self.library_tracks)
        self.folders_page.set_tracks(self.library_tracks)
        if self.current_playlist:
            self.open_playlist(self.current_playlist, switch=False)
        if self.album_page.album:
            a = next((x for x in self.albums if x["id"] == self.album_page.album["id"]), None)
            if a:
                self.album_page.show_album(a)

    def start_scan(self):
        if getattr(self, "scan_thread", None) and self.scan_thread.isRunning():
            return
        self.scan_thread = QThread(self)
        self.scan_worker = ScanWorker(self.lib)
        self.scan_worker.moveToThread(self.scan_thread)
        self.scan_thread.started.connect(self.scan_worker.run)
        self.scan_worker.progress.connect(lambda i, n: self.songs_page.sub.setText(f"Reading tags… {i} of {n}"))
        self.scan_worker.finished.connect(self.scan_done)
        self.scan_worker.finished.connect(self.scan_thread.quit)
        self.scan_thread.start()

    def scan_done(self, total, new):
        if new:
            self.notify(f"{plural(new, 'new song')} found.")
        self.reload_library()

    def schedule_reload(self):
        self.reload_timer.start()

    # ------------------------------------------------------------- downloads bookkeeping
    def load_downloaded(self):
        try:
            with open(os.path.join(DATA, "downloads.json"), encoding="utf-8") as f:
                d = json.load(f)
            return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def remember_download(self, key, path):
        self.downloaded[key] = path
        try:
            tmp = os.path.join(DATA, "downloads.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.downloaded, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(DATA, "downloads.json"))
        except OSError:
            pass

    def find_existing(self, meta):
        """Path of the same track if it is already in the library (downloaded from the same file before, or the
        same title, artist, album and length), else None."""
        p = self.downloaded.get(f"{meta.get('source')}:{meta.get('id')}")
        if p and os.path.isfile(p):
            return p
        for t in self.library_tracks:
            if same_song(meta, t) and os.path.isfile(t["path"]):
                return t["path"]
        return None

    # ------------------------------------------------------------- deleting
    def delete_tracks(self, tracks, ask=True, what=None):
        tracks = [t for t in tracks if t.get("path")]
        if not tracks:
            return
        if ask:
            names = "\n".join(f"• {t.get('artist') or '?'} — {t.get('title') or os.path.basename(t['path'])}"
                              for t in tracks[:12]) + (f"\n… and {len(tracks) - 12} more" if len(tracks) > 12 else "")
            box = QMessageBox(QMessageBox.Icon.Question, "Delete Songs",
                              what or f"Move {plural(len(tracks), 'song')} to the Trash?", parent=self)
            box.setInformativeText(names + "\n\nThe files go to the Trash (restore them in Dolphin if needed).")
            box.setStandardButtons(QMessageBox.StandardButton.Cancel)
            go = box.addButton("Move to Trash", QMessageBox.ButtonRole.DestructiveRole)
            go.setIcon(ticon("edit-delete"))
            box.exec()
            if box.clickedButton() is not go:
                return

        def done(msg):
            gone = [p for p in (msg.get("done") or []) if isinstance(p, str)]
            failed = msg.get("failed") or []
            if gone:
                self.lib.remove(gone)
                drop = set(gone)
                if self.current and self.current["path"] in drop:
                    self.next()
                self.reload_library()
            if failed:
                err = failed[0][1] if isinstance(failed[0], list) and len(failed[0]) > 1 else "error"
                self.notify(f"Moved {len(gone)} to the Trash, {len(failed)} could not be deleted: {err}", 6000)
            else:
                self.notify(f"Moved {plural(len(gone), 'song')} to the Trash.")
        self.notify(f"Deleting {plural(len(tracks), 'song')}…")
        self.bridge.request({"t": "trash", "paths": [t["path"] for t in tracks]}, done)

    def remove_duplicates(self):
        groups = find_duplicates(self.library_tracks)
        if not groups:
            self.notify("No duplicate songs found.")
            return
        extra = [t for _keep, d in groups for t in d]
        lines = []
        for keep, d in groups[:10]:
            lines.append(f"• {keep.get('artist') or '?'} — {keep.get('title')}: keep {fmt_format(keep) or 'one'}, "
                         f"remove {len(d)}")
        if len(groups) > 10:
            lines.append(f"… and {len(groups) - 10} more")
        box = QMessageBox(QMessageBox.Icon.Question, "Remove Duplicates",
                          f"{plural(len(groups), 'song')} have extra copies: {plural(len(extra), 'file')} in total.",
                          parent=self)
        box.setInformativeText("\n".join(lines) + "\n\nThe best quality copy of each song stays. The others go to "
                               "the Trash.")
        box.setDetailedText("\n".join(t["path"] for t in extra))
        box.setStandardButtons(QMessageBox.StandardButton.Cancel)
        go = box.addButton(f"Move {len(extra)} to Trash", QMessageBox.ButtonRole.DestructiveRole)
        box.exec()
        if box.clickedButton() is go:
            self.delete_tracks(extra, ask=False)

    # ------------------------------------------------------------- albums & covers
    def album_pixmap(self, a, size):
        aid = a["id"]
        key = (aid, size)
        pm = self.thumb_cache.get(key)
        if pm is None:
            src = QPixmap(self.thumbs.path(aid)) if self.thumbs.has(aid) else None
            if src is None:
                self.thumbs.request(a)
            pm = rounded(src, size, self.devicePixelRatioF() or 1.0, 6 if size > 64 else 4,
                         self.palette().color(QPalette.ColorRole.AlternateBase))
            if src is not None or self.thumbs.known(aid):
                self.thumb_cache[key] = pm
        return pm

    def thumb_ready(self, aid):
        for k in [k for k in self.thumb_cache if k[0] == aid]:
            del self.thumb_cache[k]
        self.albums_page.grid.viewport().update()
        if self.album_page.album and self.album_page.album["id"] == aid:
            self.album_page.cover.setPixmap(self.album_pixmap(self.album_page.album, 132))

    def open_album(self, aid):
        a = next((x for x in self.albums if x["id"] == aid), None)
        if a:
            self.album_page.show_album(a)
            self.show_page("album")

    def open_artist(self, track):
        self.show_page("artists")
        self.artists_page.find.clear()
        self.artists_page.select(norm((track.get("artist") or "").strip()))

    def open_folder(self, track):
        self.show_page("folders")
        self.folders_page.find.clear()
        self.folders_page.select(os.path.dirname(track["path"]))

    def play_album(self, aid, shuffle=False):
        a = next((x for x in self.albums if x["id"] == aid), None)
        if a:
            self.set_shuffle(shuffle)
            self.play_list(a["tracks"], random.randrange(len(a["tracks"])) if shuffle else 0)

    def go_to_current_album(self):
        if self.current:
            self.raise_window()
            self.open_album(album_id(*album_key(self.current)))

    def shuffle_all(self):
        if self.library_tracks:
            self.set_shuffle(True)
            self.play_list(self.library_tracks, random.randrange(len(self.library_tracks)))

    # ------------------------------------------------------------- playlists
    def refresh_playlists(self):
        self.pl_list.clear()
        names = self.playlists.names()
        for n in names:
            it = QListWidgetItem(ticon("view-media-playlist"), n)
            it.setData(Qt.ItemDataRole.UserRole, n)
            self.pl_list.addItem(it)
            if n == self.current_playlist and self.pages.currentWidget() is self.playlist_page:
                it.setSelected(True)
        self.pl_hint.setVisible(not names)

    def open_playlist(self, name, switch=True):
        if not name:
            return
        self.current_playlist = name
        by_path = {t["path"]: t for t in self.library_tracks}
        paths = self.playlists.load(name)
        tracks = [by_path[p] for p in paths if p in by_path]
        self.playlist_page.title.setText(name)
        self.playlist_page.set_tracks(tracks)
        missing = len(paths) - len(tracks)
        if missing:
            self.playlist_page.sub.setText(self.playlist_page.sub.text() + f" · {missing} not in your folders")
        if switch:
            self.show_page("playlist")
            for i in range(self.pl_list.count()):
                if self.pl_list.item(i).data(Qt.ItemDataRole.UserRole) == name:
                    self.pl_list.setCurrentRow(i)

    def play_playlist(self, name):
        by_path = {t["path"]: t for t in self.library_tracks}
        tracks = [by_path[p] for p in self.playlists.load(name) if p in by_path]
        if tracks:
            self.play_list(tracks, random.randrange(len(tracks)) if self.shuffle else 0)

    def new_playlist(self, tracks=None):
        name, ok = QInputDialog.getText(self, "New Playlist", "Name:")
        if ok and name.strip():
            name = self.playlists.unique(name)
            self.playlists.save(name, [t["path"] for t in (tracks or [])])
            self.refresh_playlists()
            self.open_playlist(name)
            return name
        return None

    def add_to_playlist(self, name, tracks):
        paths = self.playlists.load(name)
        have = set(paths)
        paths += [t["path"] for t in tracks if t["path"] not in have]
        self.playlists.save(name, paths)
        self.notify(f"Added {plural(len(tracks), 'song')} to “{name}”.")
        if self.current_playlist == name:
            self.open_playlist(name, switch=False)

    def remove_from_playlist(self, tracks):
        name = self.current_playlist
        drop = {t["path"] for t in tracks}
        self.playlists.save(name, [p for p in self.playlists.load(name) if p not in drop])
        self.open_playlist(name, switch=False)

    def rename_playlist(self, name):
        if not name:
            return
        new, ok = QInputDialog.getText(self, "Rename Playlist", "Name:", text=name)
        if ok and new.strip() and new != name:
            new = self.playlists.rename(name, new)
            self.current_playlist = new
            self.refresh_playlists()
            self.open_playlist(new)

    def delete_playlist(self, name):
        if name and QMessageBox.question(self, "Delete Playlist", f"Delete “{name}”? The songs stay on disk.") \
                == QMessageBox.StandardButton.Yes:
            self.playlists.delete(name)
            self.current_playlist = None
            self.refresh_playlists()
            self.show_page("albums")

    def playlist_menu(self, pos):
        it = self.pl_list.itemAt(pos)
        if not it:
            return
        name = it.data(Qt.ItemDataRole.UserRole)
        m = QMenu(self)
        m.addAction(ticon("media-playback-start"), "Play", lambda: self.play_playlist(name))
        m.addAction(ticon("document-edit"), "Rename…", lambda: self.rename_playlist(name))
        m.addAction(ticon("edit-delete"), "Delete", lambda: self.delete_playlist(name))
        m.exec(self.pl_list.viewport().mapToGlobal(pos))

    def track_menu(self, page, rows, pos):
        tracks = [page.model.rows[r] for r in rows]
        m = QMenu(self)
        m.addAction(ticon("media-playback-start"), "Play", lambda: page.activate(rows[0]))
        m.addAction(ticon("media-playlist-append"), "Play Next", lambda: self.play_next(tracks))
        m.addAction(ticon("media-playlist-play"), "Add to Queue", lambda: self.add_to_queue(tracks))
        if any(t["path"] in TrackModel.MARKS for t in tracks):
            m.addAction(ticon("list-remove"), "Remove from Queue", lambda: self.remove_from_queue(tracks))
        if self.marks:
            m.addAction(ticon("edit-clear"), f"Clear Queue ({len(self.marks)})", self.clear_queue)
        sub = m.addMenu(ticon("view-media-playlist"), "Add to Playlist")
        sub.addAction(ticon("list-add"), "New Playlist…", lambda: self.new_playlist(tracks))
        names = self.playlists.names()
        if names:
            sub.addSeparator()
        for n in names[:30]:
            sub.addAction(n, lambda n=n: self.add_to_playlist(n, tracks))
        if page is self.playlist_page and self.current_playlist:
            m.addAction(ticon("list-remove"), "Remove from Playlist", lambda: self.remove_from_playlist(tracks))
        m.addSeparator()
        if page is not self.album_page:
            m.addAction(ticon("media-album-cover"), "Go to Album",
                        lambda: self.open_album(album_id(*album_key(tracks[0]))))
        if page is not self.artists_page.right:
            m.addAction(ticon("view-media-artist"), "Go to Artist", lambda: self.open_artist(tracks[0]))
        if page is not self.folders_page.right:
            m.addAction(ticon("folder"), "Show in Folders", lambda: self.open_folder(tracks[0]))
        m.addAction(ticon("media-playlist-shuffle"), "Similar Songs", lambda: self.similar_mix(tracks[0]))
        m.addSeparator()
        m.addAction(ticon("document-edit"), "Edit Tags…", lambda: self.edit_tags(tracks))
        m.addAction(ticon("edit-rename"), "Rename Files by Tags…", lambda: self.rename_files(tracks))
        m.addAction(ticon("edit-delete"), "Delete from Disk…", lambda: self.delete_tracks(tracks))
        m.exec(pos)

    def similar_mix(self, seed):
        tracks = mixer.similar(seed, self.library_tracks, 40, self.lib.play_counts())
        self.show_page("mix")
        self.mix_page.show_named(f"Similar to {seed.get('title')}", tracks)

    # ------------------------------------------------------------- playback
    def play_list(self, tracks, index):
        if tracks:
            self.queue = list(tracks)
            self.build_order(index)
            self.play_current()

    def build_order(self, first=0):
        n = len(self.queue)
        if self.shuffle:
            rest = [i for i in range(n) if i != first]
            random.shuffle(rest)
            self.order, self.pos = [first] + rest, 0
        else:
            self.order, self.pos = list(range(n)), max(0, min(first, n - 1))

    def play_current(self, start=0.0, pause=False, playing=None, xfade=False):
        if not (0 <= self.pos < len(self.order)):
            return
        t = self.queue[self.order[self.pos]]
        if playing and playing == t["path"]:
            pass                                   # gapless: mpv already plays it
        elif xfade and self.crossfade:
            if not self.engine.crossfade(t["path"], self.crossfade, t.get("channels") or 0):
                return
        elif not self.engine.play(t["path"], start, pause, t.get("channels") or 0):
            return
        self.xf_done = False
        QTimer.singleShot(1500, self.preload_next)
        self.update_play_icon(pause)
        self.current = t
        self.duration = t.get("duration") or 0
        self.bar.title.setText(t.get("title") or os.path.basename(t["path"]))
        self.bar.artist.setText(t.get("artist") or "")
        self.bar.seek.setEnabled(True)
        self.bar.t_dur.setText(fmt_time(self.duration))
        self.setWindowTitle(f"{t.get('title')} — {t.get('artist')} — Kasseta" if t.get("artist") else
                            f"{t.get('title')} — Kasseta")
        for page in (self.songs_page, self.playlist_page, self.album_page, self.mix_page.page,
                     self.artists_page.right, self.folders_page.right):
            page.model.set_playing(t["path"])
        self.cover_saved = False
        self.cover_rev += 1
        self.bar.set_cover(None)
        self.covers.load(t["path"])
        if not pause:
            self.lib.played(t["path"])
        if self.mpris:
            self.mpris.new_track()

    def cover_loaded(self, path, data):
        if not self.current or self.current["path"] != path:
            return
        pm = QPixmap()
        if data:
            img = QImage.fromData(data)
            if not img.isNull():
                if img.width() > 1200 or img.height() > 1200:
                    img = img.scaled(1200, 1200, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
                pm = QPixmap.fromImage(img)
                try:
                    tmp = COVER_FILE + ".tmp"
                    if img.scaled(512, 512, Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation).save(tmp, "JPG", 90):
                        os.replace(tmp, COVER_FILE)
                        self.cover_saved = True
                except OSError:
                    pass
        self.bar.set_cover(pm)
        if self.mpris:
            self.mpris.changed("Metadata")

    def peek_next(self):
        if self.marks:
            return self.marks[0]
        if self.repeat == "one":
            return self.current
        if self.pos + 1 < len(self.order):
            return self.queue[self.order[self.pos + 1]]
        return self.queue[self.order[0]] if self.repeat == "all" and self.order else None

    def advance(self, auto=False):
        """Move to the next song (hand-queued songs first). False at the end of the list."""
        if self.marks:
            t = self.marks.pop(0)
            self.marks_changed()
            self.queue.append(t)
            self.pos = min(self.pos, len(self.order) - 1)
            self.order.insert(self.pos + 1, len(self.queue) - 1)
            self.pos += 1
            return True
        if not self.order:
            return False
        if auto and self.repeat == "one":
            return True
        if self.pos + 1 < len(self.order):
            self.pos += 1
        elif self.repeat == "all" or not auto:
            if self.shuffle:
                random.shuffle(self.order)
            self.pos = 0
        else:
            return False
        return True

    def next(self, auto=False, playing=None, xfade=False):
        if not self.order and not self.marks:
            return
        if self.advance(auto):
            self.play_current(playing=playing, xfade=xfade)
        else:
            self.engine.set_pause(True)
            self.engine.seek(0)

    def on_advanced(self, path):
        self.next(auto=True, playing=path)

    def preload_next(self):
        nxt = self.peek_next() if self.gapless and not self.crossfade and self.current else None
        self.engine.preload(nxt["path"] if nxt else None)

    # ------------------------------------------------------------- queue marks
    def marks_changed(self):
        TrackModel.MARKS.clear()
        TrackModel.MARKS.update({t["path"]: i + 1 for i, t in enumerate(self.marks)})
        for m in TrackModel.ALL:
            if m.rows:
                m.dataChanged.emit(m.index(0, 0), m.index(len(m.rows) - 1, 0))
        if self.current:
            self.preload_next()

    def add_to_queue(self, tracks):
        have = {t["path"] for t in self.marks}
        self.marks += [t for t in tracks if t["path"] not in have]
        self.marks_changed()
        self.notify(f"In the queue: {len(self.marks)}. Queued songs play next, in order.")

    def remove_from_queue(self, tracks):
        drop = {t["path"] for t in tracks}
        self.marks = [t for t in self.marks if t["path"] not in drop]
        self.marks_changed()

    def clear_queue(self):
        self.marks = []
        self.marks_changed()

    # ------------------------------------------------------------- bookmarks
    def load_json(self, name, default):
        try:
            with open(os.path.join(DATA, name), encoding="utf-8") as f:
                v = json.load(f)
            return v if isinstance(v, type(default)) else default
        except (OSError, ValueError):
            return default

    def save_json(self, name, value):
        try:
            tmp = os.path.join(DATA, name + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(value, f, ensure_ascii=False)
            os.replace(tmp, os.path.join(DATA, name))
        except OSError:
            pass

    def add_bookmark(self):
        if not self.current:
            return
        t, pos = self.current, self.engine.time()
        self.bookmarks.insert(0, {"path": t["path"], "pos": round(pos, 1), "title": t.get("title") or "",
                                  "artist": t.get("artist") or ""})
        del self.bookmarks[100:]
        self.save_json("bookmarks.json", self.bookmarks)
        self.notify(f"Bookmark at {fmt_time(pos)} in “{t.get('title')}”.")

    def fill_bookmarks(self):
        m = self.bar.bm_menu
        m.clear()
        m.addAction(ticon("bookmark-new"), "Add Bookmark Here", self.add_bookmark).setEnabled(bool(self.current))
        bms = [b for b in self.bookmarks if isinstance(b, dict) and isinstance(b.get("path"), str)]
        if bms:
            m.addSeparator()
        for b in bms[:30]:
            m.addAction(f"{fmt_time(b.get('pos') or 0)}  ·  {b.get('title')} — {b.get('artist')}",
                        lambda b=b: self.open_bookmark(b))
        if bms:
            m.addSeparator()
            if self.current:
                m.addAction(ticon("list-remove"), "Remove This Song's Bookmarks", lambda: self.drop_bookmarks(
                    lambda b: b.get("path") == self.current["path"]))
            m.addAction(ticon("edit-clear"), "Clear All Bookmarks", lambda: self.drop_bookmarks(lambda b: True))

    def drop_bookmarks(self, cond):
        self.bookmarks = [b for b in self.bookmarks if not cond(b)]
        self.save_json("bookmarks.json", self.bookmarks)

    def open_bookmark(self, b):
        idx = next((i for i, qi in enumerate(self.order) if self.queue[qi]["path"] == b["path"]), None)
        if idx is None:
            t = next((x for x in self.library_tracks if x["path"] == b["path"]), None)
            if not t:
                self.notify("That song is not in your folders any more.")
                return
            self.queue.append(t)
            self.pos = min(self.pos, len(self.order) - 1)
            self.order.insert(self.pos + 1, len(self.queue) - 1)
            idx = self.pos + 1
        self.pos = idx
        self.play_current(start=float(b.get("pos") or 0))

    # ------------------------------------------------------------- files
    def edit_tags(self, tracks):
        from .extras import TagEditor, check_writable
        if tracks and check_writable(self, tracks):
            TagEditor(self, tracks).exec()

    def rename_files(self, tracks):
        from .extras import RenameDialog, check_writable
        if tracks and check_writable(self, tracks):
            RenameDialog(self, tracks).exec()

    def check_library(self):
        from .extras import LibraryCheck
        LibraryCheck(self).exec()

    def files_moved(self, mapping):
        """Renamed on disk: fix the database, playlists, queue, bookmarks and download records."""
        self.lib.rename(mapping)
        for name in self.playlists.names():
            paths = self.playlists.load(name)
            if any(p in mapping for p in paths):
                self.playlists.save(name, [mapping.get(p, p) for p in paths])
        for t in self.queue + self.marks + ([self.current] if self.current else []):
            if t["path"] in mapping:
                t["path"] = mapping[t["path"]]
        for b in self.bookmarks:
            if b.get("path") in mapping:
                b["path"] = mapping[b["path"]]
        self.save_json("bookmarks.json", self.bookmarks)
        changed = {k: mapping[v] for k, v in self.downloaded.items() if v in mapping}
        if changed:
            self.downloaded.update(changed)
            self.save_json("downloads.json", self.downloaded)
        self.marks_changed()
        self.reload_library()

    # ------------------------------------------------------------- sound settings
    def set_gain(self, mode):
        self.gain = mode
        self.engine.set_gain(mode)

    def set_transitions(self, gapless=None, crossfade=None):
        if gapless is not None:
            self.gapless = bool(gapless)
        if crossfade is not None:
            self.crossfade = max(0, min(12, int(crossfade)))
        self.preload_next()

    def prev(self):
        if not self.order:
            return
        if self.engine.time() > 3 or self.pos == 0:
            self.engine.seek(0)
            return
        self.pos -= 1
        self.play_current()

    def play_next(self, tracks):
        if not self.order:
            self.play_list(tracks, 0)
            return
        base = len(self.queue)
        self.queue += tracks
        for i in range(len(tracks)):
            self.order.insert(self.pos + 1 + i, base + i)
        self.notify(f"{plural(len(tracks), 'song')} queued next.")
        self.preload_next()

    def toggle_play(self):
        if not self.current:
            self.play_or_resume()
        else:
            self.engine.toggle()

    def play_or_resume(self):
        if self.current:
            self.engine.set_pause(False)
        elif self.library_tracks:
            self.songs_page.play(0, shuffle=self.shuffle)

    def set_shuffle(self, on):
        self.shuffle = bool(on)
        self.bar.shuffle.setChecked(self.shuffle)
        if self.order and 0 <= self.pos < len(self.order):
            self.build_order(self.order[self.pos])
        if self.mpris:
            self.mpris.changed("Shuffle")
        if self.current:
            self.preload_next()

    def set_repeat(self, mode):
        self.repeat = mode
        ic, tip = {"off": ("media-playlist-repeat", "Repeat: off"), "all": ("media-playlist-repeat", "Repeat: all"),
                   "one": ("media-playlist-repeat-song", "Repeat: one song")}[mode]
        self.bar.repeat.setIcon(ticon(ic))
        self.bar.repeat.setChecked(mode != "off")
        self.bar.repeat.setToolTip(tip)
        if self.mpris:
            self.mpris.changed("LoopStatus")
        if self.current:
            self.preload_next()

    def cycle_repeat(self):
        self.set_repeat({"off": "all", "all": "one", "one": "off"}[self.repeat])

    def set_volume(self, v):
        self.volume = max(0, min(130, int(v)))
        if self.bar.vol.value() != self.volume:
            self.bar.vol.blockSignals(True)
            self.bar.vol.setValue(self.volume)
            self.bar.vol.blockSignals(False)
        self.engine.set_volume(self.volume)
        self.bar.vol.setToolTip(f"Volume: {self.volume}%")
        if self.mpris:
            self.mpris.changed("Volume")

    def toggle_mute(self):
        self.muted = not self.muted
        self.engine.set_mute(self.muted)
        self.bar.vol_btn.setIcon(ticon("audio-volume-muted" if self.muted else "audio-volume-high"))

    def set_vis(self, on):
        self.engine.set_vis(on)
        if self.settings_page.vis.isChecked() != bool(on):
            self.settings_page.vis.blockSignals(True)
            self.settings_page.vis.setChecked(bool(on))
            self.settings_page.vis.blockSignals(False)
        if on and self.current:      # rebuild the analysis graph for the current song (applies on next song)
            self.engine._set_vis(self.current.get("channels") or 2)

    def update_play_icon(self, paused):
        self.bar.play.setIcon(ticon("media-playback-start" if paused else "media-playback-pause"))

    def on_position(self, p):
        if (self.crossfade and self.current and not self.xf_done and self.duration > 3 * self.crossfade
                and p >= self.duration - self.crossfade - 0.15 and self.repeat != "one"
                and not self.engine.is_paused() and self.peek_next()):
            self.xf_done = True
            self.next(auto=True, xfade=True)
            return
        if not self.seeking and self.duration > 0:
            self.bar.seek.setValue(int(p * 1000 / self.duration))
        self.bar.t_pos.setText(fmt_time(p))

    def on_duration(self, d):
        if d > 0:
            self.duration = d
            self.bar.t_dur.setText(fmt_time(self.duration))

    def on_paused(self, paused):
        self.update_play_icon(paused or not self.current)
        if self.mpris:
            self.mpris.changed("PlaybackStatus")

    def on_failed(self, err):
        self.notify(err)
        QTimer.singleShot(800, lambda: self.next(auto=True))

    def do_seek(self):
        self.seeking = False
        if self.duration > 0:
            sec = self.bar.seek.value() * self.duration / 1000
            self.engine.seek(sec)
            if self.mpris:
                self.mpris.seeked(sec)

    # ------------------------------------------------------------- launcher messages
    def request_online(self, on):
        self.settings_page.online.setChecked(self.online)          # wait for the launcher to confirm
        if on and os.environ.get("KASSETA_NETD") != "1":
            self.notify("The network service is not installed (enableOnline = false in kasseta.nix).")
            return
        self.bridge.send({"t": "set-online", "on": on})

    def on_message(self, msg):
        t = msg.get("t")
        if t == "online":
            self.online = msg.get("on") is True
            self.settings_page.online.setChecked(self.online)
            if self.pages.currentWidget() is self.get_page:
                self.get_page.refresh()
            self.notify("Online. You can search and download." if self.online
                        else "Offline. Nothing is forwarded to the network service.")
        elif t == "folder-picked":
            if msg.get("ok") and msg.get("restart"):
                self.settings_page.status.setText("Folder added. Restarting to mount it read-only…")
                QTimer.singleShot(300, self.restart)
            elif msg.get("error"):
                self.settings_page.status.setText("Not allowed: " + msg["error"])
            else:
                self.settings_page.status.setText("")
        elif t == "editable" and msg.get("restart"):
            self.notify("Restarting so the change applies…")
            QTimer.singleShot(400, self.restart)
        elif t == "folder-removed" and msg.get("restart"):
            QTimer.singleShot(200, self.restart)
        elif t == "drives":
            rep = msg.get("report")
            self.settings_page.drive_report = rep if isinstance(rep, list) else []
            self.settings_page.set_drives(msg.get("list") or [])
        elif t == "mount-result":
            self.settings_page.mount_result(msg)
        elif t == "show":
            self.raise_window()

    def restart(self):
        self.restart_after = True
        self.quit()

    # ------------------------------------------------------------- state
    def save_state(self):
        st = {"queue": [t["path"] for t in self.queue][:3000], "order": self.order[:3000], "pos": self.pos,
              "time": self.engine.time(), "shuffle": self.shuffle, "repeat": self.repeat, "volume": self.volume,
              "playing": bool(self.current) and not self.engine.is_paused(), "vis": self.engine.vis,
              "artist": self.artists_page.sel, "folder": self.folders_page.sel,
              "subfolders": self.folders_page.subfolders.isChecked(),
              "gain": self.gain, "crossfade": self.crossfade, "gapless": self.gapless,
              "marks": [t["path"] for t in self.marks][:500],
              "geometry": bytes(self.saveGeometry().toBase64()).decode()}
        try:
            tmp = STATE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(st, f)
            os.replace(tmp, STATE)
        except OSError:
            pass

    def load_state(self):
        try:
            with open(STATE, encoding="utf-8") as f:
                st = json.load(f)
            st = st if isinstance(st, dict) else {}
        except (OSError, ValueError):
            st = {}
        self.set_volume(st.get("volume", 80) if isinstance(st.get("volume"), int) else 80)
        self.set_repeat(st.get("repeat") if st.get("repeat") in ("off", "all", "one") else "off")
        self.shuffle = bool(st.get("shuffle"))
        self.bar.shuffle.setChecked(self.shuffle)
        self.set_vis(st.get("vis", True) is not False)
        self.place_window(st.get("geometry"))
        if isinstance(st.get("artist"), str):
            self.artists_page.sel = st["artist"]
        if isinstance(st.get("folder"), str):
            self.folders_page.sel = st["folder"]
        self.folders_page.subfolders.setChecked(st.get("subfolders", True) is not False)
        gain = st.get("gain") if st.get("gain") in ("off", "track", "album", "auto") else "off"
        xf = st.get("crossfade") if isinstance(st.get("crossfade"), int) else 0
        self.set_gain(gain)
        self.set_transitions(st.get("gapless", True) is not False, xf)
        self.settings_page.show_sound(self.gain, self.gapless, self.crossfade)
        by_path0 = {t["path"]: t for t in self.library_tracks}
        self.marks = [by_path0[p] for p in st.get("marks", []) if isinstance(p, str) and p in by_path0]
        self.marks_changed()
        by_path = {t["path"]: t for t in self.library_tracks}
        queue = [by_path[p] for p in st.get("queue", []) if isinstance(p, str) and p in by_path]
        if queue:
            order = st.get("order") or []
            self.queue = queue
            self.order = order if sorted(order) == list(range(len(queue))) else list(range(len(queue)))
            pos = st.get("pos", 0)
            self.pos = pos if isinstance(pos, int) and 0 <= pos < len(self.order) else 0
            # restored paused: Kasseta never starts making sound on its own
            self.play_current(start=float(st.get("time") or 0), pause=True)

    def place_window(self, geometry):
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr else QRect(0, 0, 1280, 800)
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))
        w = min(max(self.width(), 0) if geometry else 1180, avail.width() - 40)
        h = min(max(self.height(), 0) if geometry else 760, avail.height() - 40)
        self.resize(max(self.minimumWidth(), w), max(self.minimumHeight(), h))

    def closeEvent(self, e):
        self.save_state()
        # The panel widget is in use: closing the window keeps the music going (like Elisa with its tray icon)
        if not self.quitting and self.mpris and time.time() - self.panel_seen < 15:
            e.ignore()
            self.hide()
            return
        if getattr(self, "scan_worker", None):
            self.scan_worker.stop = True
        if getattr(self, "scan_thread", None) and self.scan_thread.isRunning():
            self.scan_thread.quit()
            self.scan_thread.wait(3000)
        self.engine.close()
        e.accept()
        QApplication.instance().exit(RESTART if self.restart_after else 0)
