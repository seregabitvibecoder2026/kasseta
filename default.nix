# Сборка Кассеты для NixOS.
#   nix-build && ./result/bin/kasseta        — собрать и запустить, ничего не устанавливая
# На NixOS ставится модулем module.nix (programs.kasseta), см. README.
{ pkgs ? import <nixpkgs> { } }:

let
  inherit (pkgs) lib;
  version = "3.3.0";

  # Плеер (в песочнице): интерфейс, libmpv (ffmpeg — почти все форматы), теги
  pyUI = pkgs.python3.withPackages (ps: [ ps.pyqt6 ps.mpv ps.mutagen ]);
  qtPlugins = "${pkgs.kdePackages.breeze}/${pkgs.qt6.qtbase.qtPluginPrefix}";

  desktopItem = pkgs.makeDesktopItem {
    name = "kasseta";
    desktopName = "Kasseta";
    genericName = "Music Player";
    comment = "Sandboxed local music player";
    exec = "kasseta";
    icon = "kasseta";
    categories = [ "AudioVideo" "Audio" "Player" ];
    startupWMClass = "kasseta";
    keywords = [ "music" "player" "flac" "музыка" "плеер" ];
  };
in
pkgs.stdenvNoCC.mkDerivation {
  pname = "kasseta";
  inherit version;

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      (lib.fileset.fileFilter (f: f.hasExt "py") ./app)
      ./icon/kasseta.svg
      ./plasmoid
    ];
  };

  nativeBuildInputs = [ pkgs.copyDesktopItems ];
  desktopItems = [ desktopItem ];
  dontBuild = true;

  installPhase = ''
    runHook preInstall
    share=$out/share/kasseta
    mkdir -p $share $out/bin
    cp -r app/. $share/
    # Лаунчер получает точные пути из /nix/store — ничего не ищет в PATH
    substituteInPlace $share/launcher.py \
      --replace-fail '"@bwrap@"' '"${pkgs.bubblewrap}/bin/bwrap"' \
      --replace-fail '"@pyui@"' '"${pyUI}/bin/python3"' \
      --replace-fail '"@dbusproxy@"' '"${pkgs.xdg-dbus-proxy}/bin/xdg-dbus-proxy"' \
      --replace-fail '"@qtplugins@"' '"${qtPlugins}"' \
      --replace-fail '"@share@"' "\"$share\""
    cat > $out/bin/kasseta <<EOF
    #!${pkgs.runtimeShell}
    exec ${pkgs.python3}/bin/python3 -I -B $share/launcher.py "\$@"
    EOF
    cat > $out/bin/kasseta-netd <<EOF
    #!${pkgs.runtimeShell}
    exec ${pkgs.python3}/bin/python3 -I -B $share/netd.py
    EOF
    chmod 755 $out/bin/kasseta $out/bin/kasseta-netd
    install -Dm644 icon/kasseta.svg $out/share/icons/hicolor/scalable/apps/kasseta.svg
    # Panel widget (Plasma 6): right-click the panel -> Add Widgets -> Kasseta
    mkdir -p $out/share/plasma/plasmoids
    cp -r plasmoid $out/share/plasma/plasmoids/org.kasseta.panel
    chmod -R u+w,go-w $out/share/plasma/plasmoids
    runHook postInstall
  '';

  # Для правила OpenSnitch в module.nix: реальный процесс службы — этот интерпретатор
  passthru = { inherit pyUI; python = pkgs.python3; };

  meta = {
    description = "Kasseta - sandboxed local music player with a Plasma panel widget";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "kasseta";
  };
}
