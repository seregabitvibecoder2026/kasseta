"""Look: the native Breeze style with your Plasma colors, font and icon theme (read from ~/.config/kdeglobals,
because the sandbox has no access to the Plasma session). Almost no custom styling on top."""
import os

from PyQt6.QtGui import QColor, QFont, QIcon, QPalette


def read_kdeglobals():
    """{group: {key: value}} - global theme defaults first, your own changes on top."""
    home = os.environ.get("HOME", "")
    groups = {}
    for path in (os.path.join(home, ".config", "kdedefaults", "kdeglobals"),
                 os.path.join(home, ".config", "kdeglobals")):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                cur = None
                for line in f:
                    line = line.strip()
                    if line.startswith("[") and line.endswith("]"):
                        cur = groups.setdefault(line[1:-1], {})
                    elif cur is not None and "=" in line and not line.startswith("#"):
                        k, v = line.split("=", 1)
                        cur[k.split("[")[0].strip()] = v.strip()
        except OSError:
            pass
    return groups


def parse_color(v, default):
    try:
        c = QColor(v) if v.startswith("#") else QColor(*[int(x) for x in v.split(",")[:4]])
        return c if c.isValid() else QColor(default)
    except (ValueError, TypeError, AttributeError):
        return QColor(default)


class Theme:
    # Breeze Dark defaults, used for anything kdeglobals does not set
    DEFAULTS = {
        "Window": ("#202326", "#fcfcfc", "#a1a9b1", "#292c30"),
        "View": ("#141618", "#fcfcfc", "#a1a9b1", "#1d1f22"),
        "Button": ("#292c30", "#fcfcfc", "#a1a9b1", "#2c3034"),
        "Selection": ("#3daee9", "#fcfcfc", "#a1a9b1", "#3daee9"),
        "Tooltip": ("#292c30", "#fcfcfc", "#a1a9b1", "#292c30"),
    }

    def __init__(self):
        g = read_kdeglobals()
        self.c = {}
        for grp, (bg, fg, inactive, alt) in self.DEFAULTS.items():
            d = g.get(f"Colors:{grp}", {})
            self.c[grp] = {"bg": parse_color(d.get("BackgroundNormal", ""), bg),
                           "fg": parse_color(d.get("ForegroundNormal", ""), fg),
                           "dim": parse_color(d.get("ForegroundInactive", ""), inactive),
                           "alt": parse_color(d.get("BackgroundAlternate", ""), alt),
                           "link": parse_color(d.get("ForegroundLink", ""), "#1d99f3"),
                           "neg": parse_color(d.get("ForegroundNegative", ""), "#da4453"),
                           "pos": parse_color(d.get("ForegroundPositive", ""), "#27ae60")}
        accent = g.get("General", {}).get("AccentColor")
        if accent:
            self.c["Selection"]["bg"] = parse_color(accent, "#3daee9")
        self.dark = self.c["Window"]["bg"].lightness() < 128
        self.accent = self.c["Selection"]["bg"]
        self.dim = self.c["Window"]["dim"]
        self.text = self.c["Window"]["fg"]
        self.negative = self.c["View"]["neg"]
        self.positive = self.c["View"]["pos"]
        self.window = self.c["Window"]["bg"]
        self.view = self.c["View"]["bg"]
        self.font = QFont()
        fnt = g.get("General", {}).get("font")
        if fnt:
            f = QFont()
            if f.fromString(fnt):
                self.font = f
        icons = g.get("Icons", {}).get("Theme", "")
        # Plain Qt cannot recolor Breeze icons the way Plasma does, so pick the variant that matches
        if icons in ("", "breeze", "breeze-dark"):
            icons = "breeze-dark" if self.dark else "breeze"
        self.icon_theme = icons

    def apply_icons(self):
        paths = QIcon.themeSearchPaths()
        for p in ("/run/current-system/sw/share/icons", os.path.expanduser("~/.local/share/icons")):
            if p not in paths:
                paths.append(p)
        QIcon.setThemeSearchPaths(paths)
        QIcon.setThemeName(self.icon_theme)
        QIcon.setFallbackThemeName("breeze")

    def palette(self):
        p = QPalette()
        R = QPalette.ColorRole
        w, v, b, s, t = (self.c[k] for k in ("Window", "View", "Button", "Selection", "Tooltip"))
        for grp in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
            p.setColor(grp, R.Window, w["bg"])
            p.setColor(grp, R.WindowText, w["fg"])
            p.setColor(grp, R.Base, v["bg"])
            p.setColor(grp, R.AlternateBase, v["alt"])
            p.setColor(grp, R.Text, v["fg"])
            p.setColor(grp, R.Button, b["bg"])
            p.setColor(grp, R.ButtonText, b["fg"])
            p.setColor(grp, R.Highlight, s["bg"])
            p.setColor(grp, R.HighlightedText, s["fg"])
            p.setColor(grp, R.ToolTipBase, t["bg"])
            p.setColor(grp, R.ToolTipText, t["fg"])
            p.setColor(grp, R.Link, v["link"])
            p.setColor(grp, R.PlaceholderText, v["dim"])
            p.setColor(grp, R.BrightText, w["fg"])
        D = QPalette.ColorGroup.Disabled
        for role, col in ((R.Window, w["bg"]), (R.Base, v["bg"]), (R.Button, b["bg"]), (R.WindowText, w["dim"]),
                          (R.Text, v["dim"]), (R.ButtonText, b["dim"]), (R.Highlight, s["bg"].darker(150)),
                          (R.HighlightedText, s["fg"])):
            p.setColor(D, role, col)
        return p

    def qss(self):
        # Layout and a few soft surfaces; colors come from the palette, painting from Breeze.
        a, t = self.accent, self.text
        rgba = lambda c, al: f"rgba({c.red()},{c.green()},{c.blue()},{al})"
        sel = rgba(a, 0.30 if self.dark else 0.20)
        hov = rgba(t, 0.07)
        line = rgba(t, 0.09)
        side = self.window
        content = self.view
        return f"""
QFrame#Sidebar {{ background: {side.name()}; border-right: 1px solid {line}; }}
QWidget#Content, QWidget#Content QStackedWidget, QWidget#SettingsBody, QListWidget#AlbumGrid,
QWidget#Content QScrollArea {{ background: {content.name()}; }}
QListWidget#SideList {{ border: none; background: transparent; outline: none; }}
QLabel#SideSection {{ color: palette(placeholder-text); font-weight: 600; }}
QLabel#SideHint {{ color: palette(placeholder-text); padding: 2px 8px 8px 8px; }}
QLabel#Heading {{ font-size: 17pt; font-weight: 600; }}
QLabel#SubHeading {{ font-size: 13pt; font-weight: 600; }}
QListWidget#BrowseList, QTreeWidget#BrowseList {{ border: none; background: {content.name()}; outline: none; }}
QLabel#EmptyTitle {{ font-size: 13pt; font-weight: 600; }}
QLabel#BarTitle {{ font-weight: 600; }}
QLabel#Subtle, QLabel#Time {{ color: palette(placeholder-text); }}
QLabel#Section {{ font-weight: 600; font-size: 11pt; padding-top: 14px; padding-bottom: 2px; }}
QLabel#Toast {{ background: {self.c["Tooltip"]["bg"].name()}; color: {self.c["Tooltip"]["fg"].name()};
               border: 1px solid {rgba(t, 0.16)}; border-radius: 8px; padding: 9px 16px; }}
QFrame#PlayerBar {{ background: {side.name()}; border-top: 1px solid {line}; }}
QTableView {{ border: none; background: {content.name()}; selection-background-color: {sel};
             selection-color: palette(text); }}
QTableView::item {{ padding-left: 6px; padding-right: 6px; border: none; }}
QHeaderView::section {{ background: {content.name()}; border: none; border-bottom: 1px solid {line};
                        padding: 4px 6px; color: palette(placeholder-text); }}
QListWidget#AlbumGrid {{ border: none; outline: none; }}
QSplitter::handle {{ background: transparent; }}
"""


def install_translations(app):
    """Standard Qt buttons and dialogs in your system language."""
    from PyQt6.QtCore import QLibraryInfo, QLocale, QTranslator
    tr = QTranslator(app)
    if tr.load(QLocale(), "qtbase", "_", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(tr)
