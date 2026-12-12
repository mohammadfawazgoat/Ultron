import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: holoRoot
    required property var bridge
    required property var theme
    required property real shaderTime
    required property bool confirmOpen
    required property string confirmReqId
    required property string confirmAction
    required property string confirmDesc
    required property string confirmDetails

    signal dragDelta(real dx, real dy)

    readonly property color accentPrimary: theme.accent_primary || "#FF2424"
    readonly property color accentSecondary: theme.accent_secondary || "#FF7B29"
    readonly property color panelColor: theme.panel_color || "#0D0A0C"
    readonly property color textColor: theme.text_color || "#FFF2F0"
    readonly property real glowIntensity: theme.glow_intensity !== undefined ? theme.glow_intensity : 1.35
    readonly property real ringSpeed: theme.ring_speed !== undefined ? theme.ring_speed : 1.0
    readonly property int orbSize: theme.orb_size !== undefined ? theme.orb_size : 420

    function stateToId(stateName) {
        if (stateName === "listening") return 1.0
        if (stateName === "thinking") return 2.0
        if (stateName === "speaking") return 3.0
        return 0.0
    }

    Image {
        id: skullSourceImg
        source: "../assets/ultron_skull.png"
        visible: false
        smooth: true
        mipmap: true
    }

    // Pure voice-controlled floating Ultron hologram (no text bar, no settings buttons)
    Item {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        anchors.topMargin: 8
        width: Math.min(holoRoot.width - 16, Math.max(260, orbSize))
        height: width

        ShaderEffect {
            id: skullShader
            anchors.fill: parent
            fragmentShader: "shaders/hologram.frag.qsb"
            property var source: skullSourceImg
            property real uTime: holoRoot.shaderTime
            property real uLevel: bridge.level
            property real uStateId: holoRoot.stateToId(bridge.state)
            property real uGlow: holoRoot.glowIntensity
            property real uRingSpeed: holoRoot.ringSpeed
            property color uPrimaryColor: holoRoot.accentPrimary
            property color uSecondaryColor: holoRoot.accentSecondary

            Behavior on uLevel {
                NumberAnimation { duration: 35; easing.type: Easing.OutQuad }
            }
        }

        // Drag Ultron anywhere on screen; click while speaking stops speech
        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.LeftButton
            cursorShape: Qt.OpenHandCursor
            property point pressPos: Qt.point(0, 0)
            property bool dragged: false

            onPressed: function(mouse) {
                pressPos = Qt.point(mouse.x, mouse.y)
                dragged = false
            }
            onPositionChanged: function(mouse) {
                if (pressed) {
                    var dx = mouse.x - pressPos.x
                    var dy = mouse.y - pressPos.y
                    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
                        dragged = true
                        holoRoot.dragDelta(dx, dy)
                    }
                }
            }
            onClicked: {
                if (!dragged && bridge.state === "speaking") {
                    bridge.stopSpeaking()
                }
            }
        }
    }

    // Minimal auto-hiding status pill while thinking/working or right after completion
    Rectangle {
        visible: !holoRoot.confirmOpen && (bridge.state === "thinking" || bridge.statusMessage.length > 0)
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 8
        width: Math.min(360, statusRow.implicitWidth + 24)
        height: 28
        radius: 14
        color: Qt.rgba(panelColor.r, panelColor.g, panelColor.b, 0.90)
        border.color: bridge.statusMessage.indexOf("Completed:") === 0 ? "#28A745" : accentPrimary
        border.width: 1

        RowLayout {
            id: statusRow
            anchors.centerIn: parent
            spacing: 7
            Rectangle {
                width: 8; height: 8; radius: 4
                color: bridge.statusMessage.indexOf("Completed:") === 0 ? "#28A745" : (bridge.statusMessage.indexOf("Failed:") === 0 ? "#D9383A" : accentSecondary)
            }
            Text {
                text: bridge.statusMessage.length > 0 ? bridge.statusMessage : "Working..."
                color: textColor
                font.pixelSize: 11
                font.bold: true
                elide: Text.ElideRight
                Layout.maximumWidth: 310
            }
        }
    }

    // Non-blocking Safety Gate modal only when a destructive action requires confirmation
    Rectangle {
        visible: holoRoot.confirmOpen
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 8
        width: Math.min(380, holoRoot.width - 24)
        implicitHeight: holoConfirmCol.implicitHeight + 16
        radius: 12
        color: Qt.rgba(panelColor.r, panelColor.g, panelColor.b, 0.94)
        border.color: accentSecondary
        border.width: 1.5
        ColumnLayout {
            id: holoConfirmCol
            anchors.fill: parent; anchors.margins: 10; spacing: 5
            Text { text: "⚠ CONFIRM (" + holoRoot.confirmAction + ")"; color: accentSecondary; font.pixelSize: 11; font.bold: true }
            Text { text: holoRoot.confirmDesc; color: textColor; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Button {
                    Layout.fillWidth: true; text: "Allow"; implicitHeight: 26
                    background: Rectangle { radius: 7; color: "#28A745" }
                    contentItem: Text { text: parent.text; color: "#FFFFFF"; font.bold: true; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    onClicked: bridge.resolveConfirmation(holoRoot.confirmReqId, true)
                }
                Button {
                    Layout.fillWidth: true; text: "Deny"; implicitHeight: 26
                    background: Rectangle { radius: 7; color: "#D9383A" }
                    contentItem: Text { text: parent.text; color: "#FFFFFF"; font.bold: true; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    onClicked: bridge.resolveConfirmation(holoRoot.confirmReqId, false)
                }
            }
        }
    }
}
