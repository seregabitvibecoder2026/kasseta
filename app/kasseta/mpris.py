"""MPRIS: кнопки плеера в панели KDE, на экране блокировки и медиаклавиши. D-Bus — через фильтр
xdg-dbus-proxy: можно только занять своё имя и отвечать; звать другие службы нельзя."""
from PyQt6.QtCore import QMetaType, QObject, QUrl, pyqtClassInfo, pyqtProperty, pyqtSlot
from PyQt6.QtDBus import QDBusAbstractAdaptor, QDBusArgument, QDBusConnection, QDBusMessage, QDBusObjectPath

def strlist(items):
    """Массив строк именно как «as» (иначе PyQt отправит «av», и панель KDE не поймёт исполнителя)."""
    a = QDBusArgument()
    a.add(list(items), QMetaType.Type.QStringList.value)
    return a


def int64(v):
    a = QDBusArgument()
    a.add(int(v), QMetaType.Type.LongLong.value)
    return a


PATH = "/org/mpris/MediaPlayer2"
NAME = "org.mpris.MediaPlayer2.kasseta"


@pyqtClassInfo("D-Bus Interface", "org.mpris.MediaPlayer2")
class RootAdaptor(QDBusAbstractAdaptor):
    def __init__(self, parent):
        super().__init__(parent)
        self.ctl = parent

    @pyqtProperty(bool)
    def CanQuit(self):
        return True

    @pyqtProperty(bool)
    def CanRaise(self):
        return True

    @pyqtProperty(bool)
    def HasTrackList(self):
        return False

    @pyqtProperty(str)
    def Identity(self):
        return "Kasseta"

    @pyqtProperty(str)
    def DesktopEntry(self):
        return "kasseta"

    @pyqtProperty("QStringList")
    def SupportedUriSchemes(self):
        return []

    @pyqtProperty("QStringList")
    def SupportedMimeTypes(self):
        return []

    @pyqtSlot()
    def Raise(self):
        self.ctl.raise_window()

    @pyqtSlot()
    def Quit(self):
        self.ctl.quit()


@pyqtClassInfo("D-Bus Interface", "org.mpris.MediaPlayer2.Player")
class PlayerAdaptor(QDBusAbstractAdaptor):
    def __init__(self, parent):
        super().__init__(parent)
        self.ctl = parent

    @pyqtProperty(str)
    def PlaybackStatus(self):
        return self.ctl.status()

    @pyqtProperty(str)
    def LoopStatus(self):
        return {"off": "None", "all": "Playlist", "one": "Track"}[self.ctl.win.repeat]

    @LoopStatus.setter
    def LoopStatus(self, v):
        self.ctl.win.set_repeat({"None": "off", "Playlist": "all", "Track": "one"}.get(v, "off"))

    @pyqtProperty(bool)
    def Shuffle(self):
        return self.ctl.win.shuffle

    @Shuffle.setter
    def Shuffle(self, v):
        self.ctl.win.set_shuffle(bool(v))

    @pyqtProperty(float)
    def Rate(self):
        return 1.0

    @pyqtProperty(float)
    def MinimumRate(self):
        return 1.0

    @pyqtProperty(float)
    def MaximumRate(self):
        return 1.0

    @pyqtProperty(float)
    def Volume(self):
        return self.ctl.win.volume / 100.0

    @Volume.setter
    def Volume(self, v):
        self.ctl.win.set_volume(int(max(0.0, min(1.5, v)) * 100))

    @pyqtProperty("qlonglong")
    def Position(self):
        return int(self.ctl.win.engine.time() * 1_000_000)

    @pyqtProperty("QVariantMap")
    def Metadata(self):
        return self.ctl.metadata()

    @pyqtProperty(bool)
    def CanGoNext(self):
        return True

    @pyqtProperty(bool)
    def CanGoPrevious(self):
        return True

    @pyqtProperty(bool)
    def CanPlay(self):
        return True

    @pyqtProperty(bool)
    def CanPause(self):
        return True

    @pyqtProperty(bool)
    def CanSeek(self):
        return True

    @pyqtProperty(bool)
    def CanControl(self):
        return True

    @pyqtSlot()
    def Next(self):
        self.ctl.win.next()

    @pyqtSlot()
    def Previous(self):
        self.ctl.win.prev()

    @pyqtSlot()
    def Pause(self):
        self.ctl.win.engine.set_pause(True)

    @pyqtSlot()
    def Play(self):
        self.ctl.win.play_or_resume()

    @pyqtSlot()
    def PlayPause(self):
        self.ctl.win.toggle_play()

    @pyqtSlot()
    def Stop(self):
        self.ctl.win.engine.set_pause(True)

    @pyqtSlot("qlonglong")
    def Seek(self, offset):
        self.ctl.win.engine.seek(self.ctl.win.engine.time() + offset / 1_000_000)

    @pyqtSlot(QDBusObjectPath, "qlonglong")
    def SetPosition(self, _track, pos):
        self.ctl.win.engine.seek(pos / 1_000_000)

    @pyqtSlot(str)
    def OpenUri(self, _uri):
        pass                     # открывать что-то по чужой ссылке не даём


class Mpris(QObject):
    def __init__(self, win, cover_file):
        super().__init__()
        self.win = win
        self.cover_file = cover_file
        self.track_no = 0
        self.bus = QDBusConnection.sessionBus()
        RootAdaptor(self)
        PlayerAdaptor(self)
        from .panel import PanelAdaptor
        PanelAdaptor(self, win)            # org.kasseta.Panel1 for the Plasma panel widget
        self.ok = self.bus.isConnected() and self.bus.registerObject(PATH, self) and self.bus.registerService(NAME)

    def raise_window(self):
        self.win.raise_window()

    def quit(self):
        self.win.quit()

    def status(self):
        if not self.win.current:
            return "Stopped"
        return "Paused" if self.win.engine.is_paused() else "Playing"

    def metadata(self):
        t = self.win.current
        if not t:
            return {"mpris:trackid": QDBusObjectPath("/org/mpris/MediaPlayer2/TrackList/NoTrack")}
        md = {"mpris:trackid": QDBusObjectPath(f"/org/kasseta/track/{self.track_no}"),
              "mpris:length": int64((t.get("duration") or 0) * 1_000_000),
              "xesam:title": t.get("title") or "", "xesam:artist": strlist([t.get("artist") or ""]),
              "xesam:album": t.get("album") or ""}
        if self.win.cover_saved:
            md["mpris:artUrl"] = QUrl.fromLocalFile(self.cover_file).toString() + f"?{self.win.cover_rev}"
        return md

    def changed(self, *names):
        if not self.ok:
            return
        props = {}
        for n in names:
            props[n] = {"PlaybackStatus": self.status, "Metadata": self.metadata,
                        "LoopStatus": lambda: {"off": "None", "all": "Playlist", "one": "Track"}[self.win.repeat],
                        "Shuffle": lambda: self.win.shuffle, "Volume": lambda: self.win.volume / 100.0}[n]()
        msg = QDBusMessage.createSignal(PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged")
        msg.setArguments(["org.mpris.MediaPlayer2.Player", props, strlist([])])
        self.bus.send(msg)

    def new_track(self):
        self.track_no += 1
        self.changed("Metadata", "PlaybackStatus")

    def seeked(self, sec):
        if self.ok:
            msg = QDBusMessage.createSignal(PATH, "org.mpris.MediaPlayer2.Player", "Seeked")
            msg.setArguments([int64(sec * 1_000_000)])
            self.bus.send(msg)
