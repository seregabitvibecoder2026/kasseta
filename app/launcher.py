#!/usr/bin/env python3
"""kasseta - starts Kasseta. This is the small trusted part: it plays nothing and parses no media.

  * The player (UI + mpv + tag parsing) runs in a bubblewrap sandbox with NO network at all (own netns).
    It sees only the folders you picked (read-only), its data dir and the downloads dir. Sockets: Wayland,
    PipeWire and (optional) a filtered D-Bus that only allows MPRIS (Plasma media controls).
  * The folder picker is a separate short-lived sandbox: home read-only, no network, writes nothing.
    Only this launcher writes the folder list (the player cannot touch the settings file).
  * Internet goes only through the system service kasseta-netd (other uid, see netd.py). The launcher forwards a fixed set of commands to it, and only while "Online" is on.
  * Drives: the launcher lists partitions (lsblk) and can mount one through udisks (`udisksctl mount`, same
    polkit rules as Dolphin). Folders on NTFS/exFAT/ext4 drives are allowed under /run/media, /media, /mnt and
    any other data mount (e.g. /data from fstab). A saved folder whose drive is not mounted yet is kept and the
    drive is mounted at start.
  * Control socket ($XDG_RUNTIME_DIR/kasseta/ctl.sock, 0700 dir): a second `kasseta` only asks the running one
    to show its window. `kasseta --background` starts without a window (the panel widget does that).
  * Optional local model service: the launcher talks to its sockets itself and only uses
    status / llm-hold / llm-start / llm-release and one HTTP call, /v1/chat/completions. The player never
    gets the service sockets: control.sock can run any voice command, which would be a sandbox escape.
Talks to the player with JSON lines over the sandbox's stdin/stdout.
"""
import fcntl
import http.client
import json
import os
import pwd
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse

# Пути вписывает сборка (default.nix); при запуске из исходников берутся из окружения/PATH
BWRAP = "@bwrap@"
PY_UI = "@pyui@"
DBUS_PROXY = "@dbusproxy@"
QT_PLUGINS = "@qtplugins@"
SHARE = "@share@"


def _resolved(v, env, default):
    return v if not v.startswith("@") else os.environ.get(env, default)


BWRAP = _resolved(BWRAP, "KASSETA_BWRAP", shutil.which("bwrap") or "bwrap")
PY_UI = _resolved(PY_UI, "KASSETA_PYUI", sys.executable)
DBUS_PROXY = _resolved(DBUS_PROXY, "KASSETA_DBUS_PROXY", shutil.which("xdg-dbus-proxy") or "")
QT_PLUGINS = _resolved(QT_PLUGINS, "KASSETA_QT_PLUGINS", "")
SHARE = _resolved(SHARE, "KASSETA_SHARE", os.path.dirname(os.path.realpath(__file__)))

UID = os.getuid()
HOME = pwd.getpwuid(UID).pw_dir
RUNTIME = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{UID}"
CONF = os.path.join(HOME, ".config", "kasseta")
SETTINGS = os.path.join(CONF, "settings.json")
DATA = os.path.join(HOME, ".local", "share", "kasseta")
RUN = os.path.join(RUNTIME, "kasseta")
NETD_SOCK = os.environ.get("KASSETA_NETD", "/run/kasseta/netd.sock")
VOICE_DIR = os.environ.get("KASSETA_VOICE_DIR") or os.path.join(RUNTIME, "whisper-box")
VOICE_CTL = os.path.join(VOICE_DIR, "control.sock")
VOICE_LLM = os.path.join(VOICE_DIR, "llm.sock")
RESTART = 75            # код выхода плеера: «перезапусти меня» (поменялись папки)
MAX_LINE = 4 * 1024 * 1024
MAX_FOLDERS = 40
SAFE_ROOTS = ("/media", "/run/media", "/mnt")
SYS_BIN = "/run/current-system/sw/bin"
# Файловые системы «дисков с данными». Корни, куда такие диски могут быть смонтированы, кроме SAFE_ROOTS и дома
DATA_FS = {"ntfs", "ntfs3", "fuseblk", "exfat", "vfat", "msdos", "ext2", "ext3", "ext4", "btrfs", "xfs", "f2fs",
           "jfs", "hfsplus", "udf", "bcachefs"}
NOT_DATA = ("/", "/nix", "/boot", "/efi", "/proc", "/sys", "/dev", "/run", "/var", "/etc", "/usr", "/tmp", "/root",
            "/home", "/persist", "/srv", "/opt", "/lib", "/bin", "/sbin")
AUDIO_MAGIC = {"flac": [b"fLaC"], "mp3": [b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa"],
               "ogg": [b"OggS"], "oga": [b"OggS"], "opus": [b"OggS"], "wav": [b"RIFF"], "m4a": [b"ftyp"]}


def log(*a):
    print("kasseta:", *a, file=sys.stderr, flush=True)


def notify_fail(text):
    """Ошибка до запуска интерфейса: в журнал и (если можно) уведомлением KDE."""
    log(text)
    exe = shutil.which("notify-send")
    if exe:
        subprocess.run([exe, "-a", "Kasseta", "Kasseta", text], check=False, timeout=5,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ----------------------------------------------------------------- настройки (пишет только лаунчер)

def music_dir():
    """XDG_MUSIC_DIR из ~/.config/user-dirs.dirs, иначе ~/Music."""
    try:
        with open(os.path.join(HOME, ".config", "user-dirs.dirs"), encoding="utf-8") as f:
            for line in f:
                m = re.match(r'\s*XDG_MUSIC_DIR="(.*)"\s*$', line)
                if m:
                    p = m.group(1).replace("$HOME", HOME)
                    if p.startswith(HOME + "/") and ".." not in p:
                        return p
    except OSError:
        pass
    return os.path.join(HOME, "Music")


MUSIC = music_dir()
DOWNLOADS = os.path.join(MUSIC, "Kasseta")
INCOMING = os.path.join(DOWNLOADS, ".incoming")


def load_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            s = json.load(f)
        s = s if isinstance(s, dict) else {}
    except (OSError, ValueError):
        s = {"folders": [DOWNLOADS]}       # первый запуск: только папка загрузок
    # Папку с несмонтированного диска не выбрасываем: при запуске диск смонтируется (или папка ждёт его)
    folders = [p for p in s.get("folders", []) if isinstance(p, str) and path_shape_problem(p) is None]
    return {"folders": list(dict.fromkeys(folders))[:MAX_FOLDERS], "online": s.get("online") is True,
            "mpris": s.get("mpris", True) is not False, "editable": s.get("editable") is True}


def save_settings(s):
    os.makedirs(CONF, mode=0o700, exist_ok=True)
    tmp = SETTINGS + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS)


def path_shape_problem(p):
    """Проверки без диска: путь абсолютный, без «..» и скрытых папок."""
    if not isinstance(p, str) or not p.startswith("/") or "\x00" in p or len(p) > 1024 or p != os.path.normpath(p):
        return "not a valid path"
    if any(part.startswith(".") for part in p.split("/")):
        return "hidden folders (starting with a dot) are not allowed: that is where settings and keys live"
    return None


def _unescape_mount(s):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def data_mounts():
    """Точки монтирования дисков с данными вне дома и SAFE_ROOTS (например /data из fstab)."""
    out = []
    try:
        with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as f:
            for line in f:
                left, _, right = line.partition(" - ")
                parts, rparts = left.split(), right.split()
                if len(parts) < 5 or not rparts:
                    continue
                mp, fstype = _unescape_mount(parts[4]), rparts[0]
                if fstype not in DATA_FS or mp == "/":
                    continue
                if any(mp == r or mp.startswith(r + "/") for r in (*SAFE_ROOTS, HOME)):
                    continue
                if any(mp == r or mp.startswith(r + "/") for r in NOT_DATA):
                    continue
                if path_shape_problem(mp) is None and mp not in out:
                    out.append(mp)
    except OSError:
        pass
    return out


def allowed_roots():
    return [HOME, *SAFE_ROOTS, *data_mounts()]


def folder_problem(p):
    """None — папку можно отдать плееру (только чтение); иначе — почему нельзя."""
    why = path_shape_problem(p)
    if why:
        return why
    real = os.path.realpath(p)
    if real != p:
        return "the path is a symlink, pick the real folder"
    roots = allowed_roots()
    if not any(real.startswith(r + "/") or (real == r and r not in (HOME, *SAFE_ROOTS)) for r in roots):
        return "only folders in your home or on a mounted drive (/run/media, /media, /mnt or a data mount) are allowed"
    if not os.path.isdir(real):
        return "folder not found (is the drive mounted?)"
    return None


# ----------------------------------------------------------------- диски (lsblk + udisks)

def sys_tool(name):
    p = os.path.join(SYS_BIN, name)
    return p if os.access(p, os.X_OK) else shutil.which(name)


def system_mount(m):
    if m == "/" or m == HOME:
        return True
    if any(m.startswith(r + "/") for r in (*SAFE_ROOTS, HOME)):
        return False
    return any(m == r or m.startswith(r + "/") for r in NOT_DATA if r != "/")


ENCRYPTED_FS = {"crypto_LUKS": "LUKS", "BitLocker": "BitLocker", "crypto_BitLocker": "BitLocker"}
SKIP_FS = {"swap", "LVM2_member", "linux_raid_member", "zfs_member", "squashfs", "iso9660"}


def _lsblk_devices():
    exe = sys_tool("lsblk")
    if not exe:
        return []
    try:
        r = subprocess.run([exe, "-J", "-b", "-o", "PATH,FSTYPE,LABEL,UUID,SIZE,MOUNTPOINTS,TYPE,PKNAME"],
                           capture_output=True, text=True, timeout=10, env={"LC_ALL": "C"}, stdin=subprocess.DEVNULL)
        devs = json.loads(r.stdout or "{}").get("blockdevices") or []
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    flat = []

    def walk(lst):
        for d in lst:
            if isinstance(d, dict):
                flat.append(d)
                walk(d.get("children") or [])
    walk(devs)
    out = []
    for d in flat:
        out.append({"dev": d.get("path") or "", "fstype": d.get("fstype") or "", "label": d.get("label") or "",
                    "uuid": d.get("uuid") or "", "size": int(d.get("size") or 0), "type": d.get("type") or "",
                    "mounts": [m for m in (d.get("mountpoints") or []) if m]})
    return out


def _udisks_devices():
    """`udisksctl dump`: udisks probes the drives as root, so it knows the file system even when lsblk
    (running as you) cannot read it from the udev database."""
    exe = sys_tool("udisksctl")
    if not exe:
        return {}
    try:
        r = subprocess.run([exe, "dump"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
                           env={"LC_ALL": "C", "DBUS_SESSION_BUS_ADDRESS": os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")})
    except (OSError, subprocess.TimeoutExpired):
        return {}
    out, cur, iface, key = {}, None, "", ""
    for line in r.stdout.splitlines():
        if line.startswith("/org/freedesktop/UDisks2/"):
            cur = {"mounts": []} if "/block_devices/" in line else None
            iface = key = ""
            continue
        if cur is None:
            continue
        s = line.strip()
        if line.startswith("  org.freedesktop.UDisks2.") and not line.startswith("   "):
            iface = s.rstrip(":").rsplit(".", 1)[-1]
            continue
        m = re.match(r"^\s{4}(\w+):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip()
        elif s and key:
            val = s                       # continuation line of a list value (MountPoints, Symlinks)
        else:
            continue
        if iface == "Block":
            if key == "Device" and val.startswith("/dev/"):
                cur["dev"] = val
                out[val] = cur
            elif key in ("IdType", "IdLabel", "IdUUID", "IdUsage") and m:
                cur[key] = val
            elif key in ("HintSystem", "HintIgnore") and m:
                cur[key] = val == "true"
            elif key == "Size" and m and val.isdigit():
                cur["size"] = int(val)
        elif iface == "Filesystem" and key == "MountPoints" and val.startswith("/"):
            cur["mounts"].append(val)
    return out


def drives(report=None):
    """Разделы с данными: [{dev, label, fstype, size, mount, note}] (mount = None — не смонтирован).
    report (list) получает строки «что нашли и почему скрыли» — для диагностики в настройках."""
    blk = _lsblk_devices()
    ud = _udisks_devices()
    by_dev = {d["dev"]: d for d in blk}
    for dev, u in ud.items():             # что lsblk не знает — дополняем из udisks
        d = by_dev.get(dev)
        if d is None:
            whole = re.fullmatch(r"/dev/(sd[a-z]+|vd[a-z]+|hd[a-z]+|nvme\d+n\d+|mmcblk\d+)", dev)
            d = {"dev": dev, "fstype": "", "label": "", "uuid": "", "size": u.get("size", 0),
                 "type": "disk" if whole else "loop" if dev.startswith("/dev/loop") else "part", "mounts": []}
            by_dev[dev] = d
            blk.append(d)
        if not d["fstype"] and u.get("IdType"):
            d["fstype"] = u["IdType"]
        d["label"] = d["label"] or u.get("IdLabel", "")
        d["uuid"] = d["uuid"] or u.get("IdUUID", "")
        if not d["mounts"] and u.get("mounts"):
            d["mounts"] = u["mounts"]
    has_children = {b["dev"] for b in blk if b["type"] == "disk" and
                    any(c["dev"] != b["dev"] and c["dev"].startswith(b["dev"]) for c in blk)}
    out, seen = [], set()
    for d in blk:
        fs, path, size, label = d["fstype"], d["dev"], d["size"], d["label"]
        name = f"{os.path.basename(path)} {fs or '?'} {size // 1_000_000_000} GB" + (f" «{label}»" if label else "")
        if not re.fullmatch(r"/dev/[A-Za-z0-9/_.:-]{1,80}", path) or path in seen:
            continue
        if d["type"] in ("rom", "loop") and not fs:
            continue
        if path.startswith(("/dev/zram", "/dev/ram")):
            continue
        mps = d["mounts"]
        if any(system_mount(m) for m in mps):
            report is not None and report.append(f"{name}: system ({', '.join(mps[:2])})")
            continue
        if fs in SKIP_FS:
            report is not None and report.append(f"{name}: {fs}, skipped")
            continue
        note = ""
        if fs in ENCRYPTED_FS:
            note = f"encrypted ({ENCRYPTED_FS[fs]}): unlock it once in Dolphin, then it shows up here"
        elif not fs:
            if d["type"] == "disk" and path in has_children:
                continue                  # the disk itself; its partitions are listed separately
            if size < 1_000_000_000:
                report is not None and report.append(f"{name}: small, no file system")
                continue
            note = "file system not recognised; try Mount"
        elif fs not in DATA_FS:
            report is not None and report.append(f"{name}: {fs} is not a data file system")
            continue
        if not mps and size < 1_100_000_000 and fs in ("vfat", "ntfs", "msdos") and \
                (not label or re.search(r"(?i)system|reserved|recovery|efi|boot|winre|зарезерв|восстанов", label)):
            report is not None and report.append(f"{name}: EFI / recovery partition")
            continue
        seen.add(path)
        report is not None and report.append(f"{name}: shown")
        out.append({"dev": path, "label": label[:80], "uuid": d["uuid"][:64], "fstype": fs or "?", "size": size,
                    "mount": mps[0] if mps else None, "note": note})
    return out


def mount_drive(dev):
    """udisksctl mount: те же правила polkit, что у Dolphin. -> (точка монтирования, ошибка)."""
    d = next((x for x in drives() if x["dev"] == dev), None)
    if d is None:
        return None, "unknown drive"
    if d["mount"]:
        return d["mount"], None
    exe = sys_tool("udisksctl")
    if not exe:
        return None, "udisks is not installed"
    try:
        r = subprocess.run([exe, "mount", "--no-user-interaction", "-b", dev], capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL,
                           env={"LC_ALL": "C", "DBUS_SESSION_BUS_ADDRESS": os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")})
    except (OSError, subprocess.TimeoutExpired) as ex:
        return None, str(ex)
    m = re.search(r" at (/.+?)\.?\s*$", r.stdout.strip())
    if r.returncode != 0 or not m:
        err = (r.stderr or r.stdout).strip().splitlines()
        msg = err[-1] if err else "mount failed"
        if "NotAuthorized" in msg:
            msg = "not allowed to mount this drive without the admin password (polkit rule in configuration.nix)"
        return None, msg[:300]
    return m.group(1), None


def automount(folders):
    """Папки на несмонтированных дисках: /run/media/<user>/<МЕТКА>/… -> найти раздел с такой меткой и смонтировать."""
    user = pwd.getpwuid(UID).pw_name
    want = set()
    for f in folders:
        if os.path.isdir(f):
            continue
        m = re.match(rf"^/(?:run/)?media/{re.escape(user)}/([^/]+)", f)
        if m:
            want.add(m.group(1))
    if not want:
        return
    for d in drives():
        if not d["mount"] and (d["label"] in want or d["uuid"] in want):
            mp, err = mount_drive(d["dev"])
            log(f"mounted {d['dev']} at {mp}" if mp else f"could not mount {d['dev']}: {err}")


# ----------------------------------------------------------------- удаление треков (в корзину)

TRASH_EXTS = {".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".m4b", ".mp4", ".aac", ".alac", ".wav", ".wave",
              ".wv", ".ape", ".aif", ".aiff", ".aifc", ".dsf", ".dff", ".mpc", ".tta", ".wma", ".webm", ".mka",
              ".ac3", ".dts", ".spx", ".caf", ".amr", ".mod", ".xm", ".it", ".s3m", ".mp2", ".mpga", ".3gp", ".ofr",
              ".tak"}


def _trash_dir(path):
    """Корзина по стандарту freedesktop (её видит Dolphin): дом — ~/.local/share/Trash, другой диск —
    <точка монтирования>/.Trash-<uid>."""
    home_trash = os.path.join(HOME, ".local", "share", "Trash")
    try:
        if os.stat(path).st_dev == os.stat(HOME).st_dev:
            return home_trash
    except OSError:
        pass
    top = os.path.dirname(path)
    dev = os.stat(path).st_dev
    while top != "/" and os.stat(os.path.dirname(top)).st_dev == dev:
        top = os.path.dirname(top)
    return os.path.join(top, f".Trash-{UID}")


def trash_file(path, folders):
    """Только аудиофайл из папки, которую вы дали Кассете; не ссылка. -> None или текст ошибки."""
    if path_shape_problem(path) or os.path.realpath(path) != path:
        return "not a valid path"
    if os.path.splitext(path)[1].lower() not in TRASH_EXTS:
        return "not an audio file"
    if not any(path.startswith(f.rstrip("/") + "/") for f in folders):
        return "not in one of your music folders"
    if os.path.islink(path) or not os.path.isfile(path):
        return "file not found"
    trash = _trash_dir(path)
    files, info = os.path.join(trash, "files"), os.path.join(trash, "info")
    try:
        os.makedirs(files, mode=0o700, exist_ok=True)
        os.makedirs(info, mode=0o700, exist_ok=True)
        base = os.path.basename(path)
        stem, ext = os.path.splitext(base)
        name, i = base, 1
        while True:
            try:
                fd = os.open(os.path.join(info, name + ".trashinfo"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                break
            except FileExistsError:
                i += 1
                name = f"{stem}.{i}{ext}"
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("[Trash Info]\nPath=" + urllib.parse.quote(path) + "\nDeletionDate=" +
                    time.strftime("%Y-%m-%dT%H:%M:%S") + "\n")
        try:
            os.rename(path, os.path.join(files, name))
        except OSError:
            os.unlink(os.path.join(info, name + ".trashinfo"))
            raise
    except OSError as ex:
        return f"{ex.strerror or ex}"
    return None


# ----------------------------------------------------------------- песочницы

def runtime_sock(name):
    p = os.path.join(RUNTIME, name)
    return p if name and "/" not in name and os.path.exists(p) else None


def base_box(home_ro=False):
    """Общее для песочниц: /nix/store и немного /etc только для чтения, без сети, без чужих процессов."""
    a = [BWRAP, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
         "--ro-bind", "/nix/store", "/nix/store",
         "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/run",
         "--dir", RUNTIME, "--chmod", "0700", RUNTIME]
    if subprocess.run([BWRAP, "--help"], capture_output=True, text=True).stdout.find("--disable-userns") >= 0:
        a[2:2] = ["--unshare-user", "--disable-userns"]     # внутри нельзя создать свой user namespace
    for d in ("/run/current-system", "/run/opengl-driver"):
        if os.path.islink(d):
            a += ["--symlink", os.readlink(d), d]
    for f in ("/etc/fonts", "/etc/localtime", "/etc/zoneinfo", "/etc/static/fonts"):
        if os.path.exists(f):
            a += ["--ro-bind", f, f]
    if home_ro:
        a += ["--ro-bind", HOME, HOME]
        for r in (*SAFE_ROOTS, *data_mounts()):
            if os.path.isdir(r):
                a += ["--ro-bind", r, r]
    else:
        a += ["--tmpfs", HOME]
    for f in ("kdeglobals", "kdedefaults", "breezerc", "fontconfig"):   # цвета, шрифты, оформление KDE
        p = os.path.join(HOME, ".config", f)
        if os.path.exists(p) and not home_ro:
            a += ["--ro-bind", p, p]
    wl = runtime_sock(os.environ.get("WAYLAND_DISPLAY", "wayland-0"))
    if not wl:
        raise SystemExit("no Wayland: Kasseta only runs in a Plasma Wayland session (X11 is not safe)")
    a += ["--ro-bind", wl, os.path.join(RUNTIME, "wayland-0")]
    return a


def box_env(extra=None):
    env = {
        "HOME": HOME, "XDG_RUNTIME_DIR": RUNTIME, "WAYLAND_DISPLAY": "wayland-0", "QT_QPA_PLATFORM": "wayland",
        "XDG_CONFIG_HOME": os.path.join(HOME, ".config"), "XDG_CACHE_HOME": "/tmp/cache",
        "XDG_DATA_HOME": os.path.join(HOME, ".local", "share"),
        "XDG_DATA_DIRS": "/run/current-system/sw/share", "PATH": "/run/current-system/sw/bin",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
        "QT_WAYLAND_DISABLE_WINDOWDECORATION": "0", "KASSETA_SHARE": SHARE,
    }
    if QT_PLUGINS:
        env["QT_PLUGIN_PATH"] = QT_PLUGINS
    for k in ("LANG", "LC_ALL", "LC_MESSAGES", "LC_TIME", "TZ", "XCURSOR_THEME", "XCURSOR_SIZE",
              "QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS", "QT_AUTO_SCREEN_SCALE_FACTOR", "QT_ENABLE_HIGHDPI_SCALING"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    env.update(extra or {})
    args = []
    for k, v in env.items():
        args += ["--setenv", k, v]
    return args


def ui_command(settings, dbus_sock, hidden=False):
    a = base_box()
    pw = runtime_sock("pipewire-0")
    if pw:
        a += ["--ro-bind", pw, os.path.join(RUNTIME, "pipewire-0")]
    for d in (DATA, DOWNLOADS, INCOMING):
        os.makedirs(d, mode=0o700, exist_ok=True)
    a += ["--bind", DATA, DATA, "--bind", DOWNLOADS, DOWNLOADS]
    # Read-only unless you turned on "Allow editing tags and renaming files" (then the player may write there)
    for p in settings["folders"]:
        if p != DOWNLOADS and folder_problem(p) is None:
            a += ["--bind" if settings.get("editable") else "--ro-bind", p, p]
    extra = {"KASSETA_DATA": DATA, "KASSETA_DOWNLOADS": DOWNLOADS, "KASSETA_INCOMING": INCOMING,
             "KASSETA_FOLDERS": json.dumps(settings["folders"], ensure_ascii=False),
             "KASSETA_ONLINE": "1" if settings["online"] else "0",
             "KASSETA_EDITABLE": "1" if settings.get("editable") else "0",
             "KASSETA_NETD": "1" if os.path.exists(NETD_SOCK) else "0",
             "KASSETA_VOICE": "1" if os.path.exists(VOICE_CTL) else "0",
             "KASSETA_HIDDEN": "1" if hidden else "0",
             "PIPEWIRE_RUNTIME_DIR": RUNTIME}
    if dbus_sock:
        a += ["--ro-bind", dbus_sock, os.path.join(RUNTIME, "bus")]
        extra["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={RUNTIME}/bus"
        extra["KASSETA_MPRIS"] = "1"
    a += box_env(extra)
    a += ["--chdir", "/tmp", "--", PY_UI, "-I", "-B", os.path.join(SHARE, "player.py")]
    return a


def pick_folder(start=None):
    """Отдельная песочница с QFileDialog: дом и диски только для чтения, без сети, без звука. Путь или None."""
    places = [MUSIC] if os.path.isdir(MUSIC) else []
    places += [d["mount"] for d in drives() if d["mount"] and folder_problem(d["mount"]) is None]
    places += [m for m in data_mounts() if m not in places]
    env = {"KASSETA_PLACES": json.dumps(places, ensure_ascii=False),
           "KASSETA_PICK_START": start if isinstance(start, str) and folder_problem(start) is None else ""}
    a = base_box(home_ro=True) + box_env(env) + ["--chdir", "/tmp", "--", PY_UI, "-I", "-B",
                                                 os.path.join(SHARE, "picker.py")]
    try:
        r = subprocess.run(a, stdin=subprocess.DEVNULL, capture_output=True, timeout=900, env={})
    except subprocess.TimeoutExpired:
        return None
    out = r.stdout.decode("utf-8", "replace").strip().splitlines()
    return out[-1] if r.returncode == 0 and out else None


class DbusProxy:
    """xdg-dbus-proxy: плееру можно только занять имя org.mpris.MediaPlayer2.kasseta и отвечать на вызовы."""

    def __init__(self):
        self.proc = None
        self.sock = os.path.join(RUN, "bus")

    def start(self):
        bus = os.environ.get("DBUS_SESSION_BUS_ADDRESS") or f"unix:path={RUNTIME}/bus"
        if not DBUS_PROXY or not os.path.exists(DBUS_PROXY):
            return None
        try:
            os.unlink(self.sock)
        except FileNotFoundError:
            pass
        self.proc = subprocess.Popen([DBUS_PROXY, bus, self.sock, "--filter",
                                      "--own=org.mpris.MediaPlayer2.kasseta",
                                      "--own=org.mpris.MediaPlayer2.kasseta.*"],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, env={})
        for _ in range(50):
            if os.path.exists(self.sock):
                return self.sock
            time.sleep(0.05)
        self.stop()
        return None

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


# ----------------------------------------------------------------- мост к плееру

class UiLink:
    def __init__(self, proc):
        self.proc = proc
        self.lock = threading.Lock()

    def send(self, msg):
        data = json.dumps(msg, ensure_ascii=False).encode() + b"\n"
        with self.lock:
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (OSError, ValueError):
                pass

    def lines(self):
        buf = b""
        fd = self.proc.stdout.fileno()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                yield line
            if len(buf) > MAX_LINE:
                log("player sent an oversized line, closing")
                return


# ----------------------------------------------------------------- local model service

def voice_call(req, timeout=15):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(VOICE_CTL)
        s.sendall(json.dumps(req, ensure_ascii=False).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
            if len(buf) > 1024 * 1024:
                break
    r = json.loads(buf or b"{}")
    return r if isinstance(r, dict) else {}


class Gemma:
    """Запросы по одному (остальные ждут в очереди). Нейронку держим загруженной (llm-hold на 10 минут), только
    если ты сам её не держишь, и отпускаем через 30 с после последнего запроса — как будто ничего не трогали.
    (Микс — это 2 запроса подряд: между ними нейронка не должна выгружаться.)"""

    def __init__(self, link):
        self.link = link
        self.lock = threading.Lock()
        self.sock = None
        self.cancelled = False
        self.ours = None             # hold_until, который поставили мы
        self.release_timer = None

    def progress(self, rid, text):
        self.link.send({"t": "llm-progress", "rid": rid, "text": text})

    def run(self, msg):
        rid = msg.get("rid")
        if not self.lock.acquire(timeout=900):
            self.link.send({"t": "llm-result", "rid": rid, "ok": False, "error": "the model has been busy for too long"})
            return
        if self.release_timer:
            self.release_timer.cancel()
            self.release_timer = None
        self.cancelled = False
        try:
            body = self.build(msg)
            if not os.path.exists(VOICE_CTL):
                raise RuntimeError("the local model service is not running")
            st = voice_call({"cmd": "status"})
            if not st.get("llm_model"):
                raise RuntimeError("the local model service has no model for this user")
            if not st.get("llm_hold"):
                r = voice_call({"cmd": "llm-hold", "seconds": 600})
                if not r.get("ok"):
                    raise RuntimeError(r.get("error") or "the local model service refused to load the model")
                self.ours = r.get("hold")
            elif st.get("llm") not in ("ready", "busy"):
                voice_call({"cmd": "llm-start"})
            self.wait_ready(rid)
            self.progress(rid, f"{st.get('llm_model_name') or 'model'} is thinking…")
            content = self.complete(body)
            self.link.send({"t": "llm-result", "rid": rid, "ok": True, "content": content})
        except Exception as ex:          # noqa: BLE001 — любую беду показываем в интерфейсе
            err = "cancelled" if self.cancelled else (str(ex) or type(ex).__name__)
            self.link.send({"t": "llm-result", "rid": rid, "ok": False, "error": err})
        finally:
            if self.ours:
                self.release_timer = threading.Timer(30, self.release)
                self.release_timer.daemon = True
                self.release_timer.start()
            self.lock.release()

    def release(self):
        with self.lock:
            ours, self.ours = self.ours, None
            if not ours:
                return
            try:
                if voice_call({"cmd": "status"}).get("llm_hold") == ours:     # ты за это время не трогал
                    voice_call({"cmd": "llm-release"})
            except (OSError, ValueError):
                pass

    def shutdown(self):
        self.cancel()
        if self.release_timer:
            self.release_timer.cancel()
        self.release()

    @staticmethod
    def build(msg):
        msgs = msg.get("messages")
        if not isinstance(msgs, list) or not 1 <= len(msgs) <= 8:
            raise ValueError("bad model request")
        clean = []
        for m in msgs:
            if not isinstance(m, dict) or m.get("role") not in ("system", "user", "assistant") \
                    or not isinstance(m.get("content"), str):
                raise ValueError("bad model request")
            clean.append({"role": m["role"], "content": m["content"]})
        if sum(len(m["content"]) for m in clean) > 120_000:
            raise ValueError("model request too long")
        mt = msg.get("max_tokens", 600)
        temp = msg.get("temperature", 0.7)
        body = {"messages": clean, "stream": False, "cache_prompt": True,
                "max_tokens": mt if isinstance(mt, int) and 16 <= mt <= 2000 else 600,
                "temperature": float(temp) if isinstance(temp, (int, float)) and 0 <= temp <= 1.5 else 0.7}
        schema = msg.get("schema")
        if isinstance(schema, dict) and len(json.dumps(schema)) < 16_000:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}
        return body

    def wait_ready(self, rid):
        t0 = time.time()
        kicked = False
        while time.time() - t0 < 420:
            if self.cancelled:
                raise RuntimeError("cancelled")
            st = voice_call({"cmd": "status"})
            state = st.get("llm")
            if state in ("ready", "busy") and os.path.exists(VOICE_LLM):
                return
            if state == "error":
                raise RuntimeError("the model crashed in the local model service")
            if state == "off" and time.time() - t0 > 20 and not kicked:
                kicked = True
                voice_call({"cmd": "llm-start"})
            self.progress(rid, f"loading {st.get('llm_model_name') or 'model'}… {int(time.time() - t0)} s")
            time.sleep(1)
        raise RuntimeError("the model did not load within 7 minutes")

    def complete(self, body):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(600)
        s.connect(VOICE_LLM)
        self.sock = s
        conn = http.client.HTTPConnection("localhost", timeout=600)
        conn.sock = s
        try:
            conn.request("POST", "/v1/chat/completions", body=json.dumps(body, ensure_ascii=False).encode(),
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            data = r.read(4 * 1024 * 1024)
        finally:
            self.sock = None
            conn.close()
        if r.status != 200:
            raise RuntimeError(f"model answered HTTP {r.status}")
        j = json.loads(data)
        return str(((j.get("choices") or [{}])[0].get("message") or {}).get("content") or "")[:200_000]

    def cancel(self):
        self.cancelled = True
        s = self.sock
        if s:
            try:
                s.shutdown(socket.SHUT_RDWR)       # llama-server бросает запрос, когда клиент отключился
            except OSError:
                pass


# ----------------------------------------------------------------- kasseta-netd (интернет)

class Net:
    def __init__(self, link, settings):
        self.link = link
        self.settings = settings
        self.socks = {}
        self.lock = threading.Lock()

    def online(self):
        return self.settings["online"]

    def set_online(self, on):
        self.settings["online"] = bool(on)
        save_settings(self.settings)
        if not on:
            self.abort_all()

    @staticmethod
    def validate(msg):
        """Only these commands reach kasseta-netd, with these fields and nothing else."""
        op, src = msg.get("op"), msg.get("source")
        q = "lossless" if msg.get("quality") == "lossless" else "lossy"
        if op == "status":
            return {"op": op}
        if op == "search":
            text, page = msg.get("text"), msg.get("page", 0)
            if src in ("ia", "commons") and isinstance(text, str) and 0 < len(text) <= 200 \
                    and isinstance(page, int) and 0 <= page <= 50:
                return {"op": op, "source": src, "text": text, "page": page}
        if op == "tracks" and isinstance(msg.get("id"), str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", msg["id"]):
            return {"op": op, "id": msg["id"], "quality": q}
        if op == "cover" and src == "ia" and isinstance(msg.get("id"), str) and len(msg["id"]) <= 100:
            return {"op": op, "source": src, "id": msg["id"]}
        if op == "download" and src in ("ia", "commons") and isinstance(msg.get("id"), str) \
                and 0 < len(msg["id"]) <= 400 and "\x00" not in msg["id"]:
            return {"op": op, "source": src, "id": msg["id"], "quality": q}
        return None

    def run(self, msg):
        rid = msg.get("rid")
        req = self.validate(msg)
        reply = {"t": "net-result", "rid": rid}
        if req is None:
            return self.link.send({**reply, "ok": False, "error": "bad request"})
        if not self.online():
            return self.link.send({**reply, "ok": False, "error": "Kasseta is offline"})
        if not os.path.exists(NETD_SOCK):
            return self.link.send({**reply, "ok": False,
                                   "error": "kasseta-netd is not installed (online mode is disabled in the NixOS config)"})
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(180)
        with self.lock:
            self.socks[rid] = s
        try:
            s.connect(NETD_SOCK)
            s.sendall(json.dumps(req, ensure_ascii=False).encode() + b"\n")
            f = s.makefile("rb")
            head = json.loads(f.readline(8 * 1024 * 1024) or b"{}")
            if req["op"] == "download" and head.get("ok"):
                self.receive(f, head, rid)
            else:
                self.link.send({**reply, **(head if isinstance(head, dict) else {"ok": False})})
        except Exception as ex:          # noqa: BLE001 — обрыв, плохой кадр, диск — всё показываем
            err = "Kasseta is offline" if not self.online() else f"{ex}"
            self.link.send({**reply, "ok": False, "error": err})
        finally:
            with self.lock:
                self.socks.pop(rid, None)
            s.close()

    def receive(self, f, head, rid):
        """Трек пишем в ~/Music/Kasseta/.incoming (байты как есть, без разбора); теги ставит плеер."""
        ext = head.get("ext") if head.get("ext") in AUDIO_MAGIC else "bin"
        part = os.path.join(INCOMING, f"{int(time.time() * 1000)}-{os.getpid()}.part")
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        got, size, last = 0, head.get("size") or -1, 0.0
        ok = False
        try:
            with os.fdopen(fd, "wb") as out:
                while True:
                    kind = f.read(1)
                    n = struct.unpack(">I", f.read(4))[0] if kind else 0
                    if kind == b"D":
                        out.write(f.read(n))
                        got += n
                        if got > 700 * 1024 * 1024:
                            raise OSError("file too large")
                        if time.time() - last > 0.3:
                            last = time.time()
                            self.link.send({"t": "net-progress", "rid": rid, "got": got, "size": size})
                    elif kind == b"E":
                        err = json.loads(f.read(n) or b"{}")
                        raise OSError(err.get("error") or "error")
                    elif kind == b"Z":
                        ok = True
                        break
                    else:
                        raise OSError("connection to kasseta-netd dropped")
            with open(part, "rb") as chk:
                magic = chk.read(12)
            if ext != "bin" and not any(magic.startswith(m) or magic[4:8] == m for m in AUDIO_MAGIC[ext]):
                raise OSError("the downloaded file is not audio")
            final = part[:-5] + "." + ext
            os.replace(part, final)
            self.link.send({"t": "net-result", "rid": rid, "ok": True, "path": final, "codec": head.get("codec"),
                            "bitrate": head.get("bitrate"), "quality": head.get("quality")})
        finally:
            if not ok or os.path.exists(part):
                try:
                    os.unlink(part)
                except FileNotFoundError:
                    pass

    def cancel(self, rid):
        with self.lock:
            s = self.socks.get(rid)
        if s:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def abort_all(self):
        with self.lock:
            for s in list(self.socks.values()):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


# ----------------------------------------------------------------- главный цикл

def clean_incoming():
    try:
        for n in os.listdir(INCOMING):
            p = os.path.join(INCOMING, n)
            if os.path.isfile(p) and time.time() - os.path.getmtime(p) > 3600:
                os.unlink(p)
    except OSError:
        pass


class Control:
    """ctl.sock: второй запуск `kasseta` просит показать окно. Только этот пользователь (каталог 0700)."""

    def __init__(self):
        self.path = os.path.join(RUN, "ctl.sock")
        self.link = None
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        os.chmod(self.path, 0o600)
        self.sock.listen(4)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            with c:
                c.settimeout(2)
                try:
                    cmd = c.recv(64).strip()
                except OSError:
                    continue
                if cmd == b"show" and self.link:
                    self.link.send({"t": "show"})

    @staticmethod
    def ask(cmd):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(2)
                s.connect(os.path.join(RUN, "ctl.sock"))
                s.sendall(cmd.encode() + b"\n")
            return True
        except OSError:
            return False


def run_ui(settings, proxy, control, hidden=False):
    dbus_sock = proxy.start() if settings["mpris"] else None
    proc = subprocess.Popen(ui_command(settings, dbus_sock, hidden), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            env={}, pass_fds=())
    link = UiLink(proc)
    control.link = link
    gemma, net = Gemma(link), Net(link, settings)
    want_restart = False

    def spawn(fn, *a):
        threading.Thread(target=fn, args=a, daemon=True).start()

    for line in link.lines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        t = msg.get("t")
        if t == "llm":
            spawn(gemma.run, msg)
        elif t == "llm-cancel":
            gemma.cancel()
        elif t == "net":
            spawn(net.run, msg)
        elif t == "net-cancel":
            net.cancel(msg.get("rid"))
        elif t == "set-online":
            net.set_online(msg.get("on") is True)
            link.send({"t": "online", "on": settings["online"], "netd": os.path.exists(NETD_SOCK)})
        elif t == "set-editable":
            settings["editable"] = msg.get("on") is True
            save_settings(settings)
            link.send({"t": "editable", "on": settings["editable"], "restart": True})
        elif t == "set-mpris":
            settings["mpris"] = msg.get("on") is True
            save_settings(settings)
        elif t == "drives":
            def list_drives():
                report = []
                lst = drives(report)
                log("drives: " + "; ".join(report))
                link.send({"t": "drives", "list": lst, "report": report[:40]})
            spawn(list_drives)
        elif t == "trash":
            paths = msg.get("paths")
            if isinstance(paths, list) and len(paths) <= 5000:
                def do_trash(rid, paths):
                    folders = [f for f in settings["folders"] if f == DOWNLOADS or folder_problem(f) is None]
                    done, failed = [], []
                    for p in paths:
                        err = trash_file(p, folders) if isinstance(p, str) else "bad path"
                        (failed.append([p, err]) if err else done.append(p))
                    link.send({"t": "trash-result", "rid": rid, "done": done, "failed": failed[:50]})
                spawn(do_trash, msg.get("rid"), paths)
        elif t == "mount":
            def do_mount(dev):
                mp, err = mount_drive(dev)
                link.send({"t": "mount-result", "dev": dev, "ok": bool(mp), "path": mp, "error": err})
                link.send({"t": "drives", "list": drives()})
            if isinstance(msg.get("dev"), str):
                spawn(do_mount, msg["dev"])
        elif t == "pick-folder":
            start = msg.get("start")

            def picked():
                path = pick_folder(start)
                if not path:
                    return link.send({"t": "folder-picked", "ok": False})
                why = folder_problem(path)
                if why:
                    return link.send({"t": "folder-picked", "ok": False, "error": f"{path}: {why}"})
                real = os.path.realpath(path)
                if real not in settings["folders"]:
                    if len(settings["folders"]) >= MAX_FOLDERS:
                        return link.send({"t": "folder-picked", "ok": False, "error": "too many folders"})
                    settings["folders"].append(real)
                    save_settings(settings)
                link.send({"t": "folder-picked", "ok": True, "path": real, "restart": True})
            spawn(picked)
        elif t == "remove-folder":
            p = msg.get("path")
            if p in settings["folders"]:
                settings["folders"].remove(p)
                save_settings(settings)
                link.send({"t": "folder-removed", "path": p, "restart": True})
        elif t == "restart":
            want_restart = True
    rc = proc.wait()
    control.link = None
    proxy.stop()
    net.abort_all()                            # оборвать незаконченные загрузки
    gemma.shutdown()                           # release the model if we were holding it
    return RESTART if (rc == RESTART or want_restart) else rc


def main():
    os.umask(0o077)
    for k in ("LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONPATH", "PYTHONHOME", "QT_PLUGIN_PATH"):
        os.environ.pop(k, None)
    os.makedirs(RUN, mode=0o700, exist_ok=True)
    lock = open(os.path.join(RUN, "lock"), "w")
    background = "--background" in sys.argv[1:]
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        if background or Control.ask("show"):     # уже запущена: показать её окно
            return 0
        notify_fail("Kasseta is already running")
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    clean_incoming()
    proxy = DbusProxy()
    control = Control()
    try:
        while True:
            settings = load_settings()
            automount(settings["folders"])
            try:
                rc = run_ui(settings, proxy, control, hidden=background)
            except SystemExit as ex:
                notify_fail(str(ex))
                return 1
            background = False
            if rc != RESTART:
                return rc
            log("restarting the player (folders changed)")
    finally:
        proxy.stop()


if __name__ == "__main__":
    sys.exit(main())
