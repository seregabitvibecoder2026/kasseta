"""Свои векторные иконки (не зависят от темы иконок): SVG 24×24, цвет подставляется."""
from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

F = 'fill="currentColor" stroke="none"'
PATHS = {
    "play": f'<path {F} d="M7 4.6v14.8a1.1 1.1 0 0 0 1.66.94l11.9-7.4a1.1 1.1 0 0 0 0-1.88L8.66 3.66A1.1 1.1 0 0 0 7 4.6z"/>',
    "pause": f'<rect {F} x="5.5" y="4" width="4.5" height="16" rx="1.4"/><rect {F} x="14" y="4" width="4.5" height="16" rx="1.4"/>',
    "next": f'<path {F} d="M4.5 5.6v12.8a1 1 0 0 0 1.56.83l9.4-6.4a1 1 0 0 0 0-1.66l-9.4-6.4a1 1 0 0 0-1.56.83z"/>'
            f'<rect {F} x="17" y="4.5" width="2.6" height="15" rx="1.3"/>',
    "prev": f'<path {F} d="M19.5 5.6v12.8a1 1 0 0 1-1.56.83l-9.4-6.4a1 1 0 0 1 0-1.66l9.4-6.4a1 1 0 0 1 1.56.83z"/>'
            f'<rect {F} x="4.4" y="4.5" width="2.6" height="15" rx="1.3"/>',
    "shuffle": '<path d="M16 3h5v5"/><path d="M4 20 21 3"/><path d="M21 16v5h-5"/><path d="M15 15l6 6"/><path d="M4 4l5 5"/>',
    "repeat": '<path d="M17 2l4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="M7 22l-4-4 4-4"/>'
              '<path d="M21 13v1a4 4 0 0 1-4 4H3"/>',
    "repeat1": '<path d="M17 2l4 4-4 4"/><path d="M3 11v-1a4 4 0 0 1 4-4h14"/><path d="M7 22l-4-4 4-4"/>'
               '<path d="M21 13v1a4 4 0 0 1-4 4H3"/><path d="M11 10.5l1.5-1v5"/>',
    "volume": '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/><path d="M19 5a10 10 0 0 1 0 14"/>',
    "mute": '<path d="M11 5 6 9H2v6h4l5 4z"/><path d="M22 9l-6 6"/><path d="M16 9l6 6"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "sparkle": '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/>'
               '<path d="M19 15.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>',
    "cloud": '<path d="M17.5 19H8a5 5 0 1 1 1.6-9.74A6 6 0 0 1 21 11.5 3.75 3.75 0 0 1 17.5 19z"/>',
    "cloud-off": '<path d="M17.5 19H8a5 5 0 0 1-1.7-9.7"/><path d="M10.5 6.3A6 6 0 0 1 21 11.5a3.7 3.7 0 0 1-1 2.6"/>'
                 '<path d="M3 3l18 18"/>',
    "music": '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
    "list": '<path d="M8 6h13M8 12h13M8 18h13"/><path d="M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
    "queue": '<path d="M3 6h13M3 12h9M3 18h7"/><path {F} d="M15 13.5v6.6a.6.6 0 0 0 .9.5l5.1-3.3a.6.6 0 0 0 0-1l-5.1-3.3a.6.6 0 0 0-.9.5z"/>'.replace("{F}", F),
    "download": '<path d="M12 3v12"/><path d="M7 10l5 5 5-5"/><path d="M5 21h14"/>',
    "trash": '<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M6 6l1 14h10l1-14"/>',
    "x": '<path d="M18 6 6 18M6 6l12 12"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/>',
    "refresh": '<path d="M21 12a9 9 0 1 1-2.6-6.4L21 8"/><path d="M21 3v5h-5"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "edit": '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    "disc": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/>',
    "key": '<circle cx="7.5" cy="15.5" r="4.5"/><path d="M10.7 12.3 20 3"/><path d="M16 7l3 3"/><path d="M18 5l2 2"/>',
}

_cache = {}


def svg(name, color, stroke=2.0):
    body = PATHS[name]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round" color="{color}">'
            f'{body.replace("currentColor", color)}</svg>')


def pixmap(name, color, size=20, dpr=2.0, stroke=2.0):
    key = (name, color, size, dpr, stroke)
    if key not in _cache:
        r = QSvgRenderer(QByteArray(svg(name, color, stroke).encode()))
        pm = QPixmap(int(size * dpr), int(size * dpr))
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r.render(p, QRectF(0, 0, size * dpr, size * dpr))
        p.end()
        pm.setDevicePixelRatio(dpr)
        _cache[key] = pm
    return _cache[key]


def icon(name, color, size=20, active=None):
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Mode.Normal, QIcon.State.Off)
    if active:
        ic.addPixmap(pixmap(name, active, size), QIcon.Mode.Normal, QIcon.State.On)
    return ic


APP_ICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect x="4" y="13" width="56" height="38" rx="5" fill="{a}"/>
<rect x="11" y="19" width="42" height="16" rx="3" fill="{b}"/>
<circle cx="22" cy="27" r="4.5" fill="none" stroke="{a}" stroke-width="2.5"/>
<circle cx="42" cy="27" r="4.5" fill="none" stroke="{a}" stroke-width="2.5"/>
<path d="M19 51l3.5-8h19l3.5 8" fill="{b}"/>
</svg>"""


def app_icon(a="#3daee9", b="#232629"):
    ic = QIcon()
    data = QByteArray(APP_ICON.format(a=a, b=b).encode())
    for size in (16, 24, 32, 48, 64, 128, 256):
        r = QSvgRenderer(data)
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r.render(p)
        p.end()
        ic.addPixmap(pm)
    return ic
