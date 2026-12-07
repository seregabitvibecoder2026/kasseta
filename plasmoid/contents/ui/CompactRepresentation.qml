import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PC3
import org.kde.kirigami as Kirigami

MouseArea {
    id: compact

    readonly property bool vertical: Plasmoid.formFactor === PlasmaCore.Types.Vertical
    readonly property bool showText: Plasmoid.configuration.showTitle && !vertical && root.active
    readonly property bool showBars: Plasmoid.configuration.showBars && root.st.vis !== false
    readonly property int pad: Kirigami.Units.smallSpacing
    // a calm "logo" when nothing is playing; live levels while playing
    readonly property var idle: [0.30, 0.55, 0.85, 0.60, 0.95, 0.50, 0.35]

    Layout.minimumWidth: vertical ? -1 : row.implicitWidth + pad * 2
    Layout.preferredWidth: Layout.minimumWidth
    Layout.maximumWidth: Layout.minimumWidth
    Layout.minimumHeight: vertical ? width * 0.8 : -1

    acceptedButtons: Qt.LeftButton | Qt.MiddleButton
    hoverEnabled: true

    property bool wasExpanded: false
    onPressed: wasExpanded = root.expanded
    onClicked: mouse => {
        if (mouse.button === Qt.MiddleButton) {
            if (root.running) root.command({c: "toggle"})
            else root.start()
        } else {
            root.expanded = !wasExpanded
        }
    }
    onWheel: wheel => {
        const d = wheel.angleDelta.y || wheel.angleDelta.x
        if (d && root.running) root.command({c: "volume", v: (root.st.vol || 0) + (d > 0 ? 5 : -5)})
    }

    Rectangle {                        // soft hover/pressed background like other panel applets
        anchors.fill: parent
        radius: Kirigami.Units.cornerRadius
        color: Kirigami.Theme.textColor
        opacity: compact.containsPress ? 0.12 : compact.containsMouse ? 0.06 : 0
        Behavior on opacity { NumberAnimation { duration: Kirigami.Units.shortDuration } }
    }

    RowLayout {
        id: row
        anchors.centerIn: parent
        spacing: Kirigami.Units.smallSpacing * 2

        Item {
            id: bars
            readonly property int barW: Math.max(2, Math.round(compact.height * 0.085))
            readonly property int gap: Math.max(2, Math.round(barW * 0.7))
            readonly property real maxH: Math.max(8, compact.height * 0.56)
            visible: compact.showBars || !root.active
            Layout.preferredWidth: 7 * barW + 6 * gap
            Layout.preferredHeight: maxH
            Layout.alignment: Qt.AlignVCenter

            Repeater {
                model: 7
                Rectangle {
                    readonly property real lv: root.levels.length === 7 ? root.levels[index]
                                              : compact.idle[index] * (root.active ? 0.55 : 0.75)
                    x: index * (bars.barW + bars.gap)
                    width: bars.barW
                    height: Math.max(bars.barW, lv * bars.maxH)
                    anchors.verticalCenter: parent.verticalCenter
                    radius: width / 2
                    color: root.playing ? Kirigami.Theme.highlightColor : Kirigami.Theme.textColor
                    opacity: root.playing ? 1.0 : root.active ? 0.55 : 0.4
                    Behavior on height { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
                    Behavior on opacity { NumberAnimation { duration: Kirigami.Units.longDuration } }
                }
            }
        }

        Kirigami.Icon {                // spectrum turned off: a plain play/pause glyph
            visible: !bars.visible
            source: root.playing ? "media-playback-pause-symbolic" : "media-playback-start-symbolic"
            Layout.preferredWidth: Kirigami.Units.iconSizes.small
            Layout.preferredHeight: Kirigami.Units.iconSizes.small
        }

        PC3.Label {
            id: title
            visible: compact.showText
            text: root.st.title ? (root.st.artist ? root.st.title + "  ·  " + root.st.artist : root.st.title) : ""
            textFormat: Text.PlainText
            elide: Text.ElideRight
            maximumLineCount: 1
            opacity: root.playing ? 1 : 0.7
            Layout.maximumWidth: Plasmoid.configuration.titleWidth * Kirigami.Units.gridUnit
        }
    }

    // thin progress line along the bottom edge
    Item {
        visible: Plasmoid.configuration.showProgress && root.active && !compact.vertical
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: compact.pad; bottomMargin: 2 }
        height: 2
        Rectangle { anchors.fill: parent; radius: 1; color: Kirigami.Theme.textColor; opacity: 0.15 }
        Rectangle {
            width: parent.width * root.progress
            height: parent.height
            radius: 1
            color: Kirigami.Theme.highlightColor
            Behavior on width { NumberAnimation { duration: 240 } }
        }
    }
}
