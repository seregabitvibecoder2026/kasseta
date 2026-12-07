import QtQuick
import QtQuick.Layouts
import org.kde.plasma.components as PC3
import org.kde.plasma.extras as PlasmaExtras
import org.kde.kirigami as Kirigami

PC3.ScrollView {
    id: scroll
    property alias model: view.model
    signal opened(string id)
    signal played(string id)

    ListView {
        id: view
        clip: true
        reuseItems: false
        delegate: PC3.ItemDelegate {
            id: row
            required property var modelData
            width: ListView.view.width
            onClicked: scroll.opened(modelData.id)
            contentItem: RowLayout {
                spacing: Kirigami.Units.largeSpacing
                Item {
                    Layout.preferredWidth: Kirigami.Units.gridUnit * 2.2
                    Layout.preferredHeight: Layout.preferredWidth
                    Rectangle {
                        anchors.fill: parent
                        radius: Kirigami.Units.cornerRadius
                        color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.08)
                        visible: thumb.status !== Image.Ready
                        Kirigami.Icon {
                            anchors.centerIn: parent
                            width: Kirigami.Units.iconSizes.small
                            height: width
                            source: "media-album-cover"
                            opacity: 0.4
                        }
                    }
                    Kirigami.ShadowedImage {
                        id: thumb
                        anchors.fill: parent
                        radius: Kirigami.Units.cornerRadius
                        source: row.modelData.thumb ? root.thumbUrl(row.modelData.id) : ""
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true
                        sourceSize.width: 96
                        sourceSize.height: 96
                        visible: status === Image.Ready
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0
                    PC3.Label {
                        Layout.fillWidth: true
                        text: row.modelData.title
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        maximumLineCount: 1
                    }
                    PC3.Label {
                        Layout.fillWidth: true
                        text: [row.modelData.artist, row.modelData.year || ""].filter(x => !!x).join("  ·  ")
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        maximumLineCount: 1
                        opacity: 0.6
                        font: Kirigami.Theme.smallFont
                    }
                }
                PC3.ToolButton {
                    icon.name: "media-playback-start"
                    opacity: row.hovered ? 1 : 0.0
                    onClicked: scroll.played(row.modelData.id)
                    display: PC3.AbstractButton.IconOnly
                    text: i18n("Play album")
                    Behavior on opacity { NumberAnimation { duration: Kirigami.Units.shortDuration } }
                }
            }
        }

        PlasmaExtras.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.gridUnit * 4
            visible: view.count === 0
            iconName: "media-album-cover"
            text: i18n("No albums")
        }
    }
}
