import QtQuick
import QtQuick.Layouts
import org.kde.plasma.components as PC3
import org.kde.plasma.extras as PlasmaExtras
import org.kde.kirigami as Kirigami

PC3.ScrollView {
    id: scroll
    property alias model: view.model
    property bool numbered: false
    property string emptyText: ""
    property string emptyHint: ""
    signal picked(var track)

    ListView {
        id: view
        clip: true
        reuseItems: false
        highlightMoveDuration: 0
        delegate: PC3.ItemDelegate {
            id: row
            required property var modelData
            required property int index
            width: ListView.view.width
            highlighted: !!modelData.now
            onClicked: scroll.picked(modelData)
            contentItem: RowLayout {
                spacing: Kirigami.Units.largeSpacing
                Item {
                    Layout.preferredWidth: Kirigami.Units.gridUnit * 1.2
                    Layout.preferredHeight: Kirigami.Units.iconSizes.small
                    Kirigami.Icon {
                        anchors.centerIn: parent
                        width: Kirigami.Units.iconSizes.small
                        height: width
                        visible: !!row.modelData.now
                        source: root.playing ? "media-playback-playing" : "media-playback-paused"
                    }
                    PC3.Label {
                        anchors.centerIn: parent
                        visible: !row.modelData.now
                        text: scroll.numbered ? String(row.index + 1) : ""
                        opacity: 0.45
                        font: Kirigami.Theme.smallFont
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0
                    PC3.Label {
                        Layout.fillWidth: true
                        text: row.modelData.title || "—"
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        maximumLineCount: 1
                        font.weight: row.modelData.now ? Font.DemiBold : Font.Normal
                    }
                    PC3.Label {
                        Layout.fillWidth: true
                        visible: text.length > 0
                        text: scroll.numbered ? (row.modelData.artist || "")
                              : [row.modelData.artist, row.modelData.album].filter(x => !!x).join("  ·  ")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        maximumLineCount: 1
                        opacity: 0.6
                        font: Kirigami.Theme.smallFont
                    }
                }
                PC3.Label {
                    text: row.modelData.dur ? root.fmt(row.modelData.dur) : ""
                    opacity: 0.55
                    font: Kirigami.Theme.smallFont
                }
            }
        }

        PlasmaExtras.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.gridUnit * 4
            visible: view.count === 0 && scroll.emptyText.length > 0
            text: scroll.emptyText
            explanation: scroll.emptyHint
        }
    }
}
