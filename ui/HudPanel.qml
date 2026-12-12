import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: panel
    property string title: "PANEL"
    property color accentColor: "#00D4FF"
    property color secondaryColor: "#FF9E2C"
    property color panelColor: "#081726"
    property color textColor: "#E6F4FF"
    property real bgOpacity: 0.92
    property int panelRadius: 8
    property real fontScale: 1.0
    property bool collapsed: false
    default property alias content: bodyContainer.data
    signal closeRequested()

    radius: panelRadius
    color: Qt.rgba(panelColor.r, panelColor.g, panelColor.b, Math.min(0.95, bgOpacity * 0.88))
    border.color: Qt.rgba(accentColor.r, accentColor.g, accentColor.b, 0.36)
    border.width: 1
    clip: true

    // Subtle sci-fi corner accent bars
    Rectangle {
        width: 18; height: 2
        anchors.top: parent.top; anchors.left: parent.left
        color: accentColor
        opacity: 0.85
    }
    Rectangle {
        width: 2; height: 14
        anchors.top: parent.top; anchors.left: parent.left
        color: accentColor
        opacity: 0.85
    }
    Rectangle {
        width: 18; height: 2
        anchors.bottom: parent.bottom; anchors.right: parent.right
        color: accentColor
        opacity: 0.65
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 10
        spacing: 6

        // Header bar
        RowLayout {
            Layout.fillWidth: true
            spacing: 6

            Rectangle {
                width: 4; height: 12; radius: 2
                color: accentColor
            }

            Text {
                text: panel.title
                color: textColor
                font.pixelSize: Math.round(11 * fontScale)
                font.bold: true
                font.letterSpacing: 1.2
                Layout.fillWidth: true
                elide: Text.ElideRight
            }

            Button {
                text: panel.collapsed ? "+" : "─"
                implicitWidth: 20; implicitHeight: 20
                background: Rectangle {
                    radius: 4
                    color: parent.hovered ? Qt.rgba(accentColor.r, accentColor.g, accentColor.b, 0.25) : "transparent"
                }
                contentItem: Text {
                    text: parent.text; color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.75)
                    font.pixelSize: 10; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                }
                onClicked: panel.collapsed = !panel.collapsed
            }

            Button {
                text: "✕"
                implicitWidth: 20; implicitHeight: 20
                background: Rectangle {
                    radius: 4
                    color: parent.hovered ? Qt.rgba(secondaryColor.r, secondaryColor.g, secondaryColor.b, 0.25) : "transparent"
                }
                contentItem: Text {
                    text: parent.text; color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.75)
                    font.pixelSize: 10; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                }
                onClicked: panel.closeRequested()
            }
        }

        Rectangle {
            Layout.fillWidth: true
            height: 1
            color: Qt.rgba(accentColor.r, accentColor.g, accentColor.b, 0.24)
            visible: !panel.collapsed
        }

        ScrollView {
            id: panelScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            visible: !panel.collapsed
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical: ScrollBar {
                parent: panelScroll
                x: panelScroll.width - width
                y: 0
                height: panelScroll.height
                policy: ScrollBar.AsNeeded
                implicitWidth: 5
                contentItem: Rectangle {
                    implicitWidth: 4; radius: 2
                    color: Qt.rgba(accentColor.r, accentColor.g, accentColor.b, 0.55)
                }
                background: Rectangle { color: "transparent" }
            }

            ColumnLayout {
                id: bodyContainer
                width: Math.max(120, panelScroll.availableWidth - 8)
                spacing: 6
            }
        }
    }
}
