import QtQuick
import QtQuick.Layouts
import QtQuick.Controls as QQC2
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PC3
import org.kde.plasma.extras as PlasmaExtras
import org.kde.kirigami as Kirigami

PlasmaExtras.Representation {
    id: full

    Layout.minimumWidth: Kirigami.Units.gridUnit * 20
    Layout.preferredWidth: Kirigami.Units.gridUnit * 24
    Layout.minimumHeight: Kirigami.Units.gridUnit * 24
    Layout.preferredHeight: Kirigami.Units.gridUnit * 34
    collapseMarginsHint: true

    property var queue: []
    property var albums: []
    property var playlists: []
    property var results: []
    property var album: null           // album opened inside the Albums tab
    readonly property bool searching: searchField.text.trim().length > 0

    function refresh() {
        if (!root.running) return
        if (searching) {
            root.browse("search", searchField.text, r => { full.results = Array.isArray(r) ? r : [] })
            return
        }
        if (tabs.currentIndex === 0) root.browse("queue", "", r => { full.queue = Array.isArray(r) ? r : [] })
        if (tabs.currentIndex === 1) {
            if (album) openAlbum(album.id)
            else root.browse("albums", "", r => { full.albums = Array.isArray(r) ? r : [] })
        }
        if (tabs.currentIndex === 2) root.browse("playlists", "", r => { full.playlists = Array.isArray(r) ? r : [] })
    }

    function openAlbum(id) {
        root.browse("album", id, r => { full.album = (r && r.tracks) ? r : null })
    }

    Connections {
        target: root
        function onExpandedChanged() { if (root.expanded) full.refresh() }
        function onRunningChanged() { full.refresh() }
        function onStateChanged2() { full.refresh() }
    }
    Component.onCompleted: refresh()

    Timer {
        id: searchTimer
        interval: 220
        onTriggered: full.refresh()
    }

    KeyNavigation.down: searchField

    header: PlasmaExtras.PlasmoidHeading {
        contentItem: RowLayout {
            spacing: Kirigami.Units.smallSpacing
            PlasmaExtras.SearchField {
                id: searchField
                Layout.fillWidth: true
                enabled: root.running && (root.st.tracks || 0) > 0
                placeholderText: i18n("Search your music")
                onTextChanged: searchTimer.restart()
                Keys.onEscapePressed: event => {
                    if (text.length) { clear(); event.accepted = true } else event.accepted = false
                }
            }
            PC3.ToolButton {
                icon.name: "window-new"
                onClicked: root.openWindow()
                display: PC3.AbstractButton.IconOnly
                text: i18n("Open Kasseta")
                PC3.ToolTip { text: i18n("Open the Kasseta window") }
            }
        }
    }

    // ---------------------------------------------------------------- not running
    PlasmaExtras.PlaceholderMessage {
        anchors.centerIn: parent
        width: parent.width - Kirigami.Units.gridUnit * 4
        visible: !root.running
        iconName: "kasseta"
        text: root.starting ? i18n("Starting Kasseta…") : i18n("Kasseta is not running")
        helpfulAction: QQC2.Action {
            enabled: !root.starting
            icon.name: "media-playback-start"
            text: i18n("Start")
            onTriggered: root.start()
        }
    }

    ColumnLayout {
        anchors.fill: parent
        visible: root.running
        spacing: 0

        // ------------------------------------------------------------ now playing
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            Layout.bottomMargin: Kirigami.Units.smallSpacing
            spacing: Kirigami.Units.smallSpacing

            RowLayout {
                spacing: Kirigami.Units.largeSpacing
                Layout.fillWidth: true

                Kirigami.ShadowedRectangle {
                    Layout.preferredWidth: Kirigami.Units.gridUnit * 4
                    Layout.preferredHeight: Layout.preferredWidth
                    radius: Kirigami.Units.cornerRadius * 1.5
                    color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.08)
                    shadow.size: cover.status === Image.Ready ? Kirigami.Units.smallSpacing * 2 : 0
                    shadow.color: Qt.rgba(0, 0, 0, 0.35)
                    shadow.yOffset: 2

                    Kirigami.Icon {
                        anchors.centerIn: parent
                        width: Kirigami.Units.iconSizes.medium
                        height: width
                        source: "media-album-cover"
                        opacity: 0.35
                        visible: cover.status !== Image.Ready
                    }
                    Kirigami.ShadowedImage {
                        id: cover
                        anchors.fill: parent
                        radius: parent.radius
                        source: root.coverUrl
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true
                        sourceSize.width: 256
                        sourceSize.height: 256
                        visible: status === Image.Ready
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0
                    Kirigami.Heading {
                        Layout.fillWidth: true
                        level: 4
                        text: root.active ? (root.st.title || i18n("Unknown song")) : i18n("Nothing playing")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        maximumLineCount: 1
                        font.weight: Font.DemiBold
                    }
                    PC3.Label {
                        Layout.fillWidth: true
                        text: root.active ? [root.st.artist, root.st.album].filter(x => !!x).join("  ·  ")
                              : (root.st.tracks ? i18np("%1 song in your library", "%1 songs in your library", root.st.tracks) : "")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        maximumLineCount: 1
                        opacity: 0.7
                    }
                    PC3.Label {
                        Layout.fillWidth: true
                        visible: !!root.st.next && root.active
                        text: root.st.next ? i18n("Next: %1", root.st.next.title) : ""
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        font: Kirigami.Theme.smallFont
                        opacity: 0.55
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.topMargin: Kirigami.Units.smallSpacing
                spacing: Kirigami.Units.smallSpacing
                enabled: root.active
                PC3.Label {
                    text: root.fmt(seek.pressed ? seek.value : root.localPos)
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    Layout.minimumWidth: Kirigami.Units.gridUnit * 2
                    horizontalAlignment: Text.AlignRight
                }
                PC3.Slider {
                    id: seek
                    // The value is remembered while the mouse is down: on release the Binding below snaps the
                    // slider back to the old position before onPressedChanged runs, so seeking used to do nothing.
                    property real target: -1
                    Layout.fillWidth: true
                    from: 0
                    to: Math.max(1, root.duration)
                    onMoved: target = value
                    onPressedChanged: {
                        if (pressed) {
                            target = value
                        } else if (target >= 0) {
                            root.localPos = target
                            root.posStamp = Date.now()
                            root.command({c: "seek", v: target})
                            target = -1
                        }
                    }
                    Binding on value { value: root.localPos; when: !seek.pressed; restoreMode: Binding.RestoreNone }
                }
                PC3.Label {
                    text: root.fmt(root.duration)
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    Layout.minimumWidth: Kirigami.Units.gridUnit * 2
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 0
                PC3.ToolButton {
                    icon.name: "media-playlist-shuffle"
                    checkable: true
                    checked: !!root.st.shuffle
                    onClicked: root.command({c: "shuffle"})
                    display: PC3.AbstractButton.IconOnly
                    text: i18n("Shuffle")
                    PC3.ToolTip { text: parent.text }
                }
                Item { Layout.fillWidth: true }
                PC3.ToolButton {
                    icon.name: "media-skip-backward"
                    enabled: root.active
                    onClicked: root.command({c: "prev"})
                    display: PC3.AbstractButton.IconOnly
                    text: i18n("Previous")
                }
                PC3.ToolButton {
                    icon.name: root.playing ? "media-playback-pause" : "media-playback-start"
                    icon.width: Kirigami.Units.iconSizes.medium
                    icon.height: Kirigami.Units.iconSizes.medium
                    enabled: (root.st.tracks || 0) > 0
                    onClicked: root.command(root.active ? {c: "toggle"} : {c: "shuffle_all"})
                    display: PC3.AbstractButton.IconOnly
                    text: root.playing ? i18n("Pause") : i18n("Play")
                }
                PC3.ToolButton {
                    icon.name: "media-skip-forward"
                    enabled: root.active
                    onClicked: root.command({c: "next"})
                    display: PC3.AbstractButton.IconOnly
                    text: i18n("Next")
                }
                Item { Layout.fillWidth: true }
                PC3.ToolButton {
                    icon.name: root.st.repeat === "one" ? "media-playlist-repeat-song" : "media-playlist-repeat"
                    checkable: true
                    checked: root.st.repeat === "all" || root.st.repeat === "one"
                    onClicked: root.command({c: "repeat"})
                    display: PC3.AbstractButton.IconOnly
                    text: root.st.repeat === "one" ? i18n("Repeat: one song") : root.st.repeat === "all"
                          ? i18n("Repeat: all") : i18n("Repeat: off")
                    PC3.ToolTip { text: parent.text }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: Kirigami.Units.smallSpacing
                PC3.ToolButton {
                    icon.name: root.st.muted ? "audio-volume-muted" : (root.st.vol || 0) > 66 ? "audio-volume-high"
                               : (root.st.vol || 0) > 33 ? "audio-volume-medium" : "audio-volume-low"
                    onClicked: root.command({c: "mute"})
                    display: PC3.AbstractButton.IconOnly
                    text: i18n("Mute")
                }
                PC3.Slider {
                    id: vol
                    Layout.fillWidth: true
                    from: 0
                    to: 130
                    stepSize: 1
                    onMoved: root.command({c: "volume", v: Math.round(value)})
                    Binding on value { value: root.st.vol || 0; when: !vol.pressed; restoreMode: Binding.RestoreNone }
                }
                PC3.Label {
                    text: Math.round(vol.value) + "%"
                    font: Kirigami.Theme.smallFont
                    opacity: 0.7
                    Layout.minimumWidth: Kirigami.Units.gridUnit * 2
                }
            }
        }

        Kirigami.Separator { Layout.fillWidth: true }

        // ------------------------------------------------------------ library
        PC3.TabBar {
            id: tabs
            Layout.fillWidth: true
            visible: !full.searching && root.st.tracks !== 0
            PC3.TabButton { text: i18n("Up Next") }
            PC3.TabButton { text: i18n("Albums") }
            PC3.TabButton { text: i18n("Playlists") }
            onCurrentIndexChanged: { full.album = null; full.refresh() }
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: root.st.tracks !== 0
            currentIndex: full.searching ? 3 : tabs.currentIndex

            // 0: up next
            TrackList {
                model: full.queue
                emptyText: i18n("Nothing queued")
                emptyHint: (root.st.tracks || 0) > 0 ? i18n("Pick an album, or press play to shuffle everything") : ""
                onPicked: t => root.command({c: "play_queue", q: t.q})
            }

            // 1: albums / one album
            Item {
                AlbumList {
                    anchors.fill: parent
                    visible: !full.album
                    model: full.albums
                    onOpened: id => full.openAlbum(id)
                    onPlayed: id => root.command({c: "play_album", id: id, i: 0, ordered: true})
                }
                ColumnLayout {
                    anchors.fill: parent
                    visible: !!full.album
                    spacing: 0
                    RowLayout {
                        Layout.fillWidth: true
                        Layout.margins: Kirigami.Units.smallSpacing
                        spacing: Kirigami.Units.smallSpacing
                        PC3.ToolButton {
                            icon.name: "go-previous"
                            onClicked: { full.album = null; full.refresh() }
                            display: PC3.AbstractButton.IconOnly
                            text: i18n("Back")
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 0
                            PC3.Label {
                                Layout.fillWidth: true
                                text: full.album ? full.album.title : ""
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                font.weight: Font.DemiBold
                            }
                            PC3.Label {
                                Layout.fillWidth: true
                                text: full.album ? [full.album.artist, full.album.year || ""].filter(x => !!x).join(" · ") : ""
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                opacity: 0.7
                                font: Kirigami.Theme.smallFont
                            }
                        }
                        PC3.ToolButton {
                            icon.name: "media-playback-start"
                            text: i18n("Play")
                            onClicked: root.command({c: "play_album", id: full.album.id, i: 0, ordered: true})
                        }
                    }
                    TrackList {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        model: full.album ? full.album.tracks : []
                        numbered: true
                        onPicked: t => root.command({c: "play_album", id: full.album.id, i: t.i, ordered: true},
                                                    () => full.openAlbum(full.album.id))
                    }
                }
            }

            // 2: playlists
            PC3.ScrollView {
                ListView {
                    id: plView
                    model: full.playlists
                    clip: true
                    reuseItems: false
                    delegate: PC3.ItemDelegate {
                        required property var modelData
                        width: ListView.view.width
                        icon.name: "view-media-playlist"
                        text: modelData.name
                        onClicked: root.command({c: "play_playlist", name: modelData.name})
                        contentItem: RowLayout {
                            spacing: Kirigami.Units.largeSpacing
                            Kirigami.Icon {
                                source: "view-media-playlist"
                                Layout.preferredWidth: Kirigami.Units.iconSizes.smallMedium
                                Layout.preferredHeight: Layout.preferredWidth
                            }
                            PC3.Label {
                                Layout.fillWidth: true
                                text: modelData.name
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                            }
                            PC3.Label {
                                text: i18np("%1 song", "%1 songs", modelData.n)
                                opacity: 0.6
                                font: Kirigami.Theme.smallFont
                            }
                        }
                    }
                    PlasmaExtras.PlaceholderMessage {
                        anchors.centerIn: parent
                        width: parent.width - Kirigami.Units.gridUnit * 4
                        visible: plView.count === 0
                        iconName: "view-media-playlist"
                        text: i18n("No playlists")
                        explanation: i18n("Make one in the Kasseta window")
                    }
                }
            }

            // 3: search results
            TrackList {
                model: full.results
                emptyText: i18n("No matches")
                onPicked: t => root.command({c: "play_search", i: t.i}, () => full.refresh())
            }
        }

        // empty library: send the user to the folder settings
        PlasmaExtras.PlaceholderMessage {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.gridUnit
            visible: root.running && root.st.tracks === 0
            iconName: "folder-music"
            text: i18n("No music yet")
            explanation: i18n("Add a folder from your home or another drive")
            helpfulAction: QQC2.Action {
                icon.name: "list-add"
                text: i18n("Add Folder…")
                onTriggered: { root.command({c: "show_settings"}); root.expanded = false }
            }
        }
    }
}
