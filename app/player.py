#!/usr/bin/env python3
"""Kasseta - the player. Started by the launcher inside a bubblewrap sandbox without network."""
import json
import locale
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))     # -I drops the script dir from sys.path


def main():
    from kasseta.bridge import Bridge          # first: takes over stdout for the protocol
    bridge = Bridge()
    from PyQt6.QtWidgets import QApplication, QStyleFactory
    from kasseta.theme import Theme
    from kasseta.ui import MainWindow

    QApplication.setDesktopFileName("kasseta")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Kasseta")
    locale.setlocale(locale.LC_NUMERIC, "C")    # libmpv needs the C locale for numbers
    if "breeze" in [k.lower() for k in QStyleFactory.keys()]:
        app.setStyle("Breeze")
    theme = Theme()
    theme.apply_icons()
    app.setFont(theme.font)
    app.setPalette(theme.palette())
    app.setStyleSheet(theme.qss())
    try:
        folders = json.loads(os.environ.get("KASSETA_FOLDERS") or "[]")
    except ValueError:
        folders = []
    app.setQuitOnLastWindowClosed(False)         # the window may hide while the panel widget plays on
    win = MainWindow(theme, bridge, [f for f in folders if isinstance(f, str)])
    if os.environ.get("KASSETA_HIDDEN") != "1":
        win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
