/*
 * Kasseta panel widget.
 *
 * Talks to the sandboxed player over the session bus (org.mpris.MediaPlayer2.kasseta, interface
 * org.kasseta.Panel1). Everything the player says is treated as plain data: texts are shown as PlainText and
 * images are only loaded from ~/.local/share/kasseta (now-playing cover and <16 hex>.jpg album thumbnails).
 */
import QtQuick
import QtQuick.Layouts
import QtCore
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.kirigami as Kirigami
import org.kde.plasma.workspace.dbus as DBus
import org.kde.plasma.plasma5support as P5Support

PlasmoidItem {
    id: root

    readonly property string service: "org.mpris.MediaPlayer2.kasseta"
    readonly property string dataDir: StandardPaths.writableLocation(StandardPaths.GenericDataLocation) + "/kasseta"
    readonly property bool running: watcher.registered
    property var st: ({})
    property bool starting: false
    property bool busy: false
    property real localPos: 0          // position, advanced locally between polls
    property double posStamp: 0

    readonly property bool active: running && !!st.active
    readonly property bool playing: running && !!st.playing
    readonly property real duration: st.dur || 0
    readonly property real progress: duration > 0 ? Math.min(1, localPos / duration) : 0
    readonly property var levels: (playing && st.levels && st.levels.length) ? st.levels : []
    readonly property url coverUrl: (active && st.cover) ? dataDir + "/now-playing-cover.jpg?" + st.cover : ""

    signal stateChanged2()

    preferredRepresentation: compactRepresentation
    compactRepresentation: CompactRepresentation {}
    fullRepresentation: FullRepresentation {}

    Plasmoid.icon: "kasseta"
    Plasmoid.status: playing || expanded ? PlasmaCore.Types.ActiveStatus : PlasmaCore.Types.PassiveStatus
    toolTipMainText: active ? (st.title || i18n("Unknown song")) : "Kasseta"
    toolTipSubText: !running ? i18n("Click to start the player")
                    : active ? [st.artist, st.album].filter(x => !!x).join(" · ")
                    : i18n("Nothing playing")
    toolTipTextFormat: Text.PlainText

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: i18n("Open Kasseta")
            icon.name: "kasseta"
            onTriggered: root.openWindow()
        },
        PlasmaCore.Action {
            text: root.playing ? i18n("Pause") : i18n("Play")
            icon.name: root.playing ? "media-playback-pause" : "media-playback-start"
            enabled: root.running
            onTriggered: root.command({c: "toggle"})
        },
        PlasmaCore.Action {
            text: i18n("Quit Kasseta")
            icon.name: "application-exit"
            enabled: root.running
            onTriggered: root.command({c: "quit"})
        }
    ]

    // ------------------------------------------------------------ D-Bus
    DBus.DBusServiceWatcher {
        id: watcher
        busType: DBus.BusType.Session
        watchedService: root.service
        onRegisteredChanged: {
            if (registered) {
                root.starting = false
                root.poll()
            } else {
                root.st = ({})
            }
        }
    }

    function unwrap(r) {
        let v = (r && r.value !== undefined) ? r.value : r
        if (v && typeof v === "object" && v.value !== undefined) v = v.value
        return v
    }

    function call(member, args, done) {
        DBus.SessionBus.asyncCall({
            service: service, path: "/org/mpris/MediaPlayer2", iface: "org.kasseta.Panel1", member: member,
            arguments: args.map(a => new DBus.string(String(a))), signature: "(" + "s".repeat(args.length) + ")"
        }, function (r) {
            let data = null
            try { data = JSON.parse(String(unwrap(r))) } catch (e) { data = null }
            if (done) done(data)
        }, function (e) {
            if (done) done(null)
        })
    }

    function browse(kind, arg, done) { call("Browse", [kind, arg || ""], done) }

    function command(c, after) {
        if (!running) return
        DBus.SessionBus.asyncCall({
            service: service, path: "/org/mpris/MediaPlayer2", iface: "org.kasseta.Panel1", member: "Command",
            arguments: [new DBus.string(JSON.stringify(c))], signature: "(s)"
        }, function () { poll(); if (after) after() }, function () {})
    }

    function poll() {
        if (!running || busy) return
        busy = true
        call("State", [], function (s) {
            busy = false
            if (!s || typeof s !== "object") return
            const trackChanged = s.path !== st.path
            st = s
            localPos = s.pos || 0
            posStamp = Date.now()
            if (trackChanged) stateChanged2()
        })
    }

    Timer {
        id: poller
        running: root.running
        repeat: true
        triggeredOnStart: true
        // fast while the bars are moving, slow otherwise
        interval: root.playing && (root.expanded || (Plasmoid.configuration.showBars && root.st.vis)) ? 90
                  : root.playing ? 500 : 1500
        onTriggered: root.poll()
    }

    Timer {                            // smooth progress between slow polls
        running: root.playing
        repeat: true
        interval: 250
        onTriggered: {
            const now = Date.now()
            root.localPos = Math.min(root.duration, root.localPos + (now - root.posStamp) / 1000)
            root.posStamp = now
        }
    }

    // ------------------------------------------------------------ starting the player
    P5Support.DataSource {
        id: exec
        engine: "executable"
        onNewData: (source, data) => disconnectSource(source)
    }

    Timer {
        id: startTimeout
        interval: 20000
        onTriggered: root.starting = false
    }

    function start() {
        if (running || starting) return
        starting = true
        startTimeout.restart()
        exec.connectSource("kasseta --background")
    }

    function openWindow() {
        if (running) command({c: "show"})
        else exec.connectSource("kasseta")
        expanded = false
    }

    onExpandedChanged: if (expanded && !running) start()

    function fmt(sec) {
        sec = Math.max(0, Math.floor(sec || 0))
        const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60
        return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0")
    }

    function thumbUrl(id) {
        return /^[0-9a-f]{16}$/.test(id || "") ? dataDir + "/thumbs/" + id + ".jpg" : ""
    }
}
