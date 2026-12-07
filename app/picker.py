#!/usr/bin/env python3
"""Folder picker for Kasseta. Its own sandbox: home and drives are read-only, no network, nowhere to write.
Prints the chosen path to stdout; the launcher validates it."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))


def main():
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication, QFileDialog, QSplitter, QStyleFactory
    from kasseta.theme import Theme
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Kasseta")
    if "breeze" in [k.lower() for k in QStyleFactory.keys()]:
        app.setStyle("Breeze")
    theme = Theme()
    theme.apply_icons()
    app.setFont(theme.font)
    app.setPalette(theme.palette())
    home = os.environ.get("HOME", "/")
    try:
        places = [p for p in json.loads(os.environ.get("KASSETA_PLACES") or "[]")
                  if isinstance(p, str) and os.path.isdir(p)]
    except ValueError:
        places = []
    start = os.environ.get("KASSETA_PICK_START") or ""
    if not os.path.isdir(start):
        start = places[0] if places and places[0].startswith(home + "/") else home
    d = QFileDialog(None, "Choose a music folder", start)
    d.setFileMode(QFileDialog.FileMode.Directory)
    d.setOption(QFileDialog.Option.ShowDirsOnly, True)
    d.setOption(QFileDialog.Option.DontUseNativeDialog, True)       # no portals, no D-Bus
    d.setOption(QFileDialog.Option.ReadOnly, True)
    # Sidebar: home, music, then every mounted drive (NTFS, exFAT, ext4…)
    side = [home] + places
    d.setSidebarUrls([QUrl.fromLocalFile(p) for p in dict.fromkeys(side)])
    d.setWindowIcon(QIcon.fromTheme("kasseta", QIcon.fromTheme("folder-music")))
    d.resize(860, 540)
    split = d.findChild(QSplitter)
    if split:
        split.setSizes([200, 660])
    if d.exec() and d.selectedFiles():
        print(d.selectedFiles()[0], flush=True)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
