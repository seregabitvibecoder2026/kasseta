"""Воспроизведение: libmpv (ffmpeg внутри — играет почти всё: FLAC, ALAC, APE, WavPack, DSD, Opus, трекерную
музыку…). mpv настроен без сети, скриптов, конфигов и «ссылок» из файлов на другие файлы/адреса."""
import os
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

import mpv

# Panel visualizer: the analysis branch is split into 7 bands, measured by astats and merged as extra channels
# after the real ones; the final pan keeps only the real channels (a pure copy, the sound is untouched).
BANDS = (60, 150, 400, 1000, 2500, 6000, 12000)
TILT = (0, 1, 3, 5, 8, 11, 14)          # dB: music has less energy up high; lift the upper bars a little


def vis_graph(ch):
    n = len(BANDS)
    xs = "".join(f"[x{i}]" for i in range(n))
    g = ["asplit=2[m][x]", ("[x]pan=mono|c0=0.5*c0+0.5*c1," if ch == 2 else "[x]") + f"asplit={n}{xs}"]
    for i, f in enumerate(BANDS):
        flt = (f"lowpass=f={f}" if i == 0 else f"highpass=f={f}" if i == n - 1
               else f"bandpass=f={f}:width_type=o:w=1.2")
        g.append(f"[x{i}]{flt}[y{i}]")
    keep = "pan=stereo|c0=c0|c1=c1" if ch == 2 else "pan=mono|c0=c0"
    g.append("[m]" + "".join(f"[y{i}]" for i in range(n)) + f"amerge=inputs={n + 1},"
             "astats=metadata=1:reset=1:measure_overall=none:measure_perchannel=RMS_level," + keep)
    return "@vis:lavfi=[" + ";".join(g) + "]"


NORM = "@norm:lavfi=[dynaudnorm=f=400:g=21:p=0.9:m=8]"     # "Level out" for files without ReplayGain tags
SAFE = dict(vid="no", video="no", audio_display="no", ytdl="no", config="no", load_scripts="no", osc="no",
            input_default_bindings="no", input_vo_keyboard="no", terminal="no", idle="yes",
            load_unsafe_playlists="no", access_references="no", ordered_chapters="no",
            cover_art_auto="no", sub_auto="no", audio_file_auto="no", autoload_files="no",
            load_auto_profiles="no", load_osd_console="no", load_stats_overlay="no", load_select="no",
            load_commands="no", load_context_menu="no", load_positioning="no", load_console="no",
            ao="pipewire,pulse,alsa", audio_client_name="Kasseta", keep_open="no", volume_max="150", user_agent="")


class Engine(QObject):
    position = pyqtSignal(float)
    duration = pyqtSignal(float)
    paused = pyqtSignal(bool)
    ended = pyqtSignal()
    failed = pyqtSignal(str)
    started = pyqtSignal()
    advanced = pyqtSignal(str)       # gapless: mpv moved on to the preloaded next file by itself
    _tail_go = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.m = mpv.MPV(gapless_audio="weak", demuxer_max_bytes="64MiB", **SAFE)
        self._cur = None
        self._next = None                # preloaded (appended) file for gapless playback
        self._advancing = False
        self.norm = False
        self.gain = "off"
        self._vol, self._k = 80, 1.0     # user volume and the fade factor applied on top of it
        self.tail = None                 # second, silent-by-default mpv: plays the end of the old song in a crossfade
        self._xf = None
        self._fade = None                # (t0, secs) fade-in of the main player / fade-out of the tail
        self._ramp = QTimer(self, interval=40, timeout=self._ramp_step)
        self._tail_go.connect(self._crossfade_go)
        self.vis = True
        self._vis_ch = 0                 # channels the visualizer graph is built for (0 = no graph)
        self.m.observe_property("time-pos", lambda _n, v: self.position.emit(float(v or 0)))
        self.m.observe_property("duration", lambda _n, v: self.duration.emit(float(v or 0)))
        self.m.observe_property("pause", lambda _n, v: self.paused.emit(bool(v)))

        @self.m.event_callback("end-file")
        def _end(ev):
            d = ev.data
            if d is None:
                return
            if d.reason == mpv.MpvEventEndFile.EOF:
                if self._next:
                    self._advancing = True       # mpv goes straight on to the appended file: no gap
                else:
                    self.ended.emit()
            elif d.reason == mpv.MpvEventEndFile.ERROR:
                self.failed.emit(f"mpv could not play the file (error {d.error})")

        @self.m.event_callback("file-loaded")
        def _loaded(_ev):
            if self._advancing and self._next:
                self._advancing = False
                self._cur, self._next = self._next, None
                self.advanced.emit(self._cur)
            else:
                self.started.emit()

        # The real channel count is known only once the decoder runs; if the tags guessed wrong, rebuild the
        # analysis graph for it (more than 2 channels: no spectrum, never touch surround sound).
        self.m.observe_property("audio-params/channel-count", lambda _n, v: self._channels_known(v))

    def _channels_known(self, v):
        try:
            ch = int(v or 0)
        except (TypeError, ValueError):
            return
        if self.vis and ch and ch != self._vis_ch:
            self._set_vis(ch)

    # ------------------------------------------------------------- visualizer
    def _set_vis(self, ch, force=False):
        ch = ch if self.vis and ch in (1, 2) else 0
        if ch == self._vis_ch and not force:
            return
        try:
            self.m.af = ",".join(([NORM] if self.norm else []) + ([vis_graph(ch)] if ch else []))
            self._vis_ch = ch
        except (RuntimeError, SystemError, TypeError):
            try:
                self.m.af = NORM if self.norm else ""
            except (RuntimeError, SystemError, TypeError):
                pass
            self._vis_ch = 0

    def set_gain(self, mode):
        """off | track | album (ReplayGain tags) | auto (level out loudness on the fly)."""
        self.gain = mode if mode in ("off", "track", "album", "auto") else "off"
        rg = self.gain if self.gain in ("track", "album") else "no"
        for p in (self.m, self.tail):
            if p is not None:
                try:
                    p.replaygain = rg
                    p.replaygain_clip = "yes"
                except (RuntimeError, SystemError, TypeError, AttributeError):
                    pass
        if self.norm != (self.gain == "auto"):
            self.norm = self.gain == "auto"
            self._set_vis(self._vis_ch, force=True)

    def set_vis(self, on):
        self.vis = bool(on)
        if not self.vis:
            self._set_vis(0)

    def levels(self):
        """7 numbers 0..1 (bass -> treble) for the panel widget; empty when nothing is sounding."""
        if not self._vis_ch or not self._cur:
            return []
        try:
            if self.m.pause:
                return []
            md = self.m._get_property("af-metadata/vis") or {}
        except (RuntimeError, AttributeError, TypeError):
            return []
        out = []
        for i, tilt in enumerate(TILT):
            try:
                db = float(md.get(f"lavfi.astats.{self._vis_ch + 1 + i}.RMS_level", "-120"))
            except (TypeError, ValueError):
                db = -120.0
            out.append(round(max(0.0, min(1.0, (db + tilt + 54) / 42)), 3))
        return out

    # ------------------------------------------------------------- playback
    def play(self, path, start=0.0, pause=False, channels=0):
        if not path.startswith("/") or not os.path.isfile(path):
            self.failed.emit("File not found: " + os.path.basename(path))
            return False
        self._cancel_fade()
        if self.vis:
            self._set_vis(channels if channels in (1, 2) else 2)
        self._cur, self._next, self._advancing = path, None, False
        self.m.pause = pause
        opts = {"start": f"{start:.2f}"} if start > 0 else {}
        self.m.loadfile(path, "replace", **opts)      # абсолютный путь — mpv никогда не примет его за адрес
        return True

    def preload(self, path):
        """Gapless: put the next song right after the current one in mpv's own playlist."""
        if path == self._next or not self._cur:
            return
        try:
            self.m.command("playlist-clear")          # drops everything except the current file
            self._next = None
            if path and path.startswith("/") and os.path.isfile(path):
                self.m.loadfile(path, "append")
                self._next = path
        except (RuntimeError, SystemError):
            self._next = None

    # ------------------------------------------------------------- crossfade
    def _tail_player(self):
        if self.tail is None:
            self.tail = mpv.MPV(**SAFE)
            self.tail.event_callback("playback-restart")(lambda _e: self._xf and self._tail_go.emit())
            self.set_gain(self.gain)
        return self.tail

    def crossfade(self, path, secs, channels=0):
        """The old song keeps sounding (fading out) in a second player from the same spot; the new one starts in
        this player, fading in. The UI, MPRIS and the spectrum only ever follow this player."""
        cur = self._cur
        if not cur or self.m.pause or not os.path.isfile(path):
            return self.play(path, channels=channels)
        try:
            t = self._tail_player()
            t.af = NORM if self.norm else ""
            t.volume = self.m.volume
            t.mute = self.m.mute
            self._xf = (path, secs, channels)
            t.loadfile(cur, "replace", start=f"{self.time() + 0.08:.2f}")
        except (RuntimeError, SystemError, TypeError):
            self._xf = None
            return self.play(path, channels=channels)
        QTimer.singleShot(600, self._crossfade_go)     # the tail never started: switch anyway
        return True

    def _crossfade_go(self):
        if not self._xf:
            return
        path, secs, channels = self._xf
        self._xf = None
        tail_vol = self.tail.volume
        if not self.play(path, channels=channels):
            return
        self._k = 0.0
        self._apply_volume()
        self._fade = (time.monotonic(), max(0.5, float(secs)), tail_vol)
        self._ramp.start()

    def _ramp_step(self):
        if not self._fade:
            self._ramp.stop()
            return
        t0, secs, tail_vol = self._fade
        x = min(1.0, (time.monotonic() - t0) / secs)
        self._k = x
        self._apply_volume()
        try:
            self.tail.volume = tail_vol * (1.0 - x)
            if x >= 1.0:
                self.tail.command("stop")
        except (RuntimeError, SystemError, AttributeError):
            pass
        if x >= 1.0:
            self._fade = None
            self._ramp.stop()

    def _cancel_fade(self):
        if self._fade or self._xf:
            self._fade, self._xf = None, None
            self._ramp.stop()
            try:
                self.tail.command("stop")
            except (RuntimeError, SystemError, AttributeError):
                pass
        if self._k != 1.0:
            self._k = 1.0
            self._apply_volume()

    def _apply_volume(self):
        self.m.volume = max(0.0, min(150.0, self._vol * self._k))

    def toggle(self):
        if self._cur:
            if not self.m.pause:
                self._cancel_fade()
            self.m.pause = not self.m.pause

    def set_pause(self, v):
        if self._cur:
            if v:
                self._cancel_fade()
            self.m.pause = bool(v)

    def is_paused(self):
        return not self._cur or bool(self.m.pause)

    def stop(self):
        self._cur, self._next = None, None
        self._cancel_fade()
        self.m.command("stop")

    def seek(self, sec):
        if self._cur:
            try:
                self.m.seek(max(0.0, sec), "absolute")
            except (SystemError, RuntimeError):
                pass

    def time(self):
        try:
            return float(self.m.time_pos or 0)
        except (TypeError, RuntimeError):
            return 0.0

    def set_volume(self, v):
        self._vol = max(0, min(150, int(v)))
        self._apply_volume()

    def set_mute(self, v):
        self.m.mute = bool(v)
        if self.tail is not None:
            self.tail.mute = bool(v)

    def close(self):
        for p in (self.m, self.tail):
            try:
                if p is not None:
                    p.terminate()
            except Exception:      # noqa: BLE001
                pass
