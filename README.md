# Kasseta

A local music player for **NixOS + KDE Plasma 6**, built around a sandbox. The player runs inside
bubblewrap with **no network at all** and can only see the music folders you choose. Day-to-day playback
happens in a **Plasma panel widget**. The window is for browsing your library. It uses native Breeze styling,
with colours, font and icons taken from your Plasma theme.

![Albums](screenshots/albums.png)

| Artists | Folders |
|---|---|
| ![Artists](screenshots/artists.png) | ![Folders](screenshots/folders.png) |
| **Songs** | **Stats** |
| ![Songs](screenshots/songs.png) | ![Stats](screenshots/stats.png) |

## Features

- **Library views:** Albums (cover grid), Songs, Artists and Folders (a tree; plays one folder, with or without
  its subfolders), and playlists (M3U8).
- **Plays almost any format** through libmpv/ffmpeg: FLAC (including hi-res), ALAC, APE, WavPack, DSD, WAV/AIFF,
  MP3, AAC, Opus, Vorbis, WMA and tracker modules.
- **Panel widget:** a live 7-band spectrum, the current title and a progress line. The popup has the cover, seek
  bar, volume, library search, and Up Next / Albums / Playlists tabs.
- **Play queue:** right-click → Add to Queue. Queued songs play next, in order, and show as ①②③ in the tables.
  **Bookmarks** inside a track: press Ctrl+B to save a spot and jump back to it later.
- **Sound:** ReplayGain (per song or per album, from tags) or on-the-fly loudness levelling, gapless playback,
  and a crossfade of 1–12 seconds.
- **Tools:** a tag editor (one file or many at once), renaming files from their tags with a template and a
  preview, a library check (unreadable files, missing tags, duplicates, missing covers, low bitrate) and duplicate
  removal (the best-quality copy is kept; the others go to the Trash).
- **Stats:** total listening time, top artists over the last 30 days, top songs, and buttons for
  "never played" and "forgotten" songs.
- **Other drives:** NTFS, exFAT and ext4 drives are mounted through udisks, with the same polkit rules as Dolphin.
  A drive that holds a saved folder is mounted automatically when Kasseta starts.
- **Get Music** (optional): search and download free music from the **Internet Archive** and
  **Wikimedia Commons** only. You don't need an account.
- **Mix:** "Quick Mix" and "Similar Songs" work fully offline. A mix built from a mood description needs an
  optional local LLM service, which is not part of this repository.

## Security model

| Part | Can | Cannot |
|---|---|---|
| **Player** (bubblewrap sandbox) | play sound (PipeWire), show a window (Wayland), read your chosen music folders, write to `~/.local/share/kasseta` and `~/Music/Kasseta` | use the network (it has its own empty network namespace, not even DNS); see the rest of your home directory or other processes; use D-Bus beyond its own MPRIS name |
| **Folder picker** (a separate sandbox) | see your home directory **read-only** | write anything, use the network, play sound |
| **Launcher** (small, runs outside the sandbox) | start the sandboxes, keep the folder list, forward checked requests, mount drives through udisks | parse music files, use the network |
| **kasseta-netd** (system service, user `kasseta-net`) | HTTPS to `archive.org` and `commons`/`upload.wikimedia.org` | read home directories, reach your local network, do anything else (strict systemd sandbox) |

Your music folders are **read-only** for the player by default. Tag editing and renaming only work after you
turn on *Settings → Files → "Allow editing tags and renaming files in my folders"*. Kasseta then restarts.
Downloads in `~/Music/Kasseta` are always editable. If you run OpenSnitch, the module adds an allow rule for the
network helper only.

## Install (NixOS)

### With flakes

```nix
# flake.nix
{
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  inputs.kasseta.url = "github:seregabitvibecoder2026/kasseta";
  inputs.kasseta.inputs.nixpkgs.follows = "nixpkgs";

  outputs = { nixpkgs, kasseta, ... }: {
    nixosConfigurations.myhost = nixpkgs.lib.nixosSystem {
      system = "x86_64-linux";
      modules = [
        ./configuration.nix
        kasseta.nixosModules.default
        { programs.kasseta = { enable = true; users = [ "alice" ]; }; }
      ];
    };
  };
}
```

### Without flakes

```sh
sudo git clone https://github.com/seregabitvibecoder2026/kasseta /etc/nixos/kasseta
```

```nix
# /etc/nixos/configuration.nix
{
  imports = [ ./kasseta/module.nix ];
  programs.kasseta = {
    enable = true;
    users = [ "alice" ];     # who gets the player
    # online = false;        # no network service at all (no Get Music)
  };
}
```

Then run `sudo nixos-rebuild switch`. **Log out and back in** so your user gets the new `kasseta` group.

Finally, add the widget: right-click the panel → *Add Widgets…* → **Kasseta**. In the window, open Settings →
*Add Folder…* and choose your music.

### Just try it

```sh
git clone https://github.com/seregabitvibecoder2026/kasseta && cd kasseta
nix-build && ./result/bin/kasseta      # runs offline, without the network service
```

**Requirements:** NixOS with KDE Plasma 6. The window also works on other desktops, but the widget needs
Plasma. You also need PipeWire or PulseAudio, and unprivileged user namespaces for bubblewrap (the NixOS default).

### Uninstall

Remove the import and the `programs.kasseta` block, then run `sudo nixos-rebuild switch`. Your data is in
`~/.config/kasseta` and `~/.local/share/kasseta`. Downloads are in `~/Music/Kasseta`.

## Files

- `app/launcher.py`: the launcher (sandboxes, folder list, bridge to the network service)
- `app/netd.py`: the network helper (Internet Archive, Wikimedia Commons)
- `app/player.py`, `app/kasseta/`: the player UI and engine; `app/picker.py`: the folder picker
- `plasmoid/`: the Plasma 6 panel widget (`org.kasseta.panel`)
- `default.nix`: the package; `module.nix`: the NixOS module; `flake.nix`: the flake outputs

---

## Коротко по-русски

Kasseta — музыкальный плеер для NixOS + KDE Plasma 6. Плеер работает в песочнице без сети и видит только
выбранные папки (по умолчанию только для чтения). Главный интерфейс — виджет на панели. Есть альбомы,
исполнители, папки, очередь, закладки, ReplayGain, gapless, кроссфейд, редактор тегов, переименование по
шаблону, проверка медиатеки и статистика.

Установка: подключи `module.nix` (или `kasseta.nixosModules.default` во flake) и добавь
`programs.kasseta = { enable = true; users = [ "твой_логин" ]; };`. Затем выполни
`sudo nixos-rebuild switch`, перезайди в систему и добавь виджет: правый клик по панели → «Добавить
виджеты…» → Kasseta.

## License

MIT
