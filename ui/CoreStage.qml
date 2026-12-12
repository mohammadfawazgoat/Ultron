import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: centerCol
    required property var bridge
    required property var theme
    required property real shaderTime
    signal toggleCompactOrb()

    readonly property color accentPrimary: theme.accent_primary || "#00D4FF"
    readonly property color accentSecondary: theme.accent_secondary || "#FF9E2C"
    readonly property color panelColor: theme.panel_color || "#081726"
    readonly property color textColor: theme.text_color || "#E6F4FF"
    readonly property real glowIntensity: theme.glow_intensity !== undefined ? theme.glow_intensity : 1.35
    readonly property real ringSpeed: theme.ring_speed !== undefined ? theme.ring_speed : 1.0
    readonly property real bgOpacity: theme.background_opacity !== undefined ? theme.background_opacity : 0.92
    readonly property int panelRadius: theme.panel_radius !== undefined ? theme.panel_radius : 8
    readonly property real fontScale: theme.font_scale !== undefined ? theme.font_scale : 1.0
    readonly property int orbSize: theme.orb_size !== undefined ? theme.orb_size : 310
    readonly property string coreTitle: theme.core_title || "ULTRON"

    function stateToId(stateName) {
        if (stateName === "listening") return 1.0
        if (stateName === "thinking") return 2.0
        if (stateName === "speaking") return 3.0
        return 0.0
    }

    function coreStyleId(styleName) {
        if (styleName === "quantum_hex") return 1.0
        if (styleName === "overdrive_gear") return 2.0
        return 0.0
    }

    spacing: 8

    // Center Title
    Text {
        Layout.alignment: Qt.AlignHCenter
        text: coreTitle + " CORE"
        color: textColor
        font.pixelSize: Math.round(14 * fontScale)
        font.bold: true
        font.letterSpacing: 3.2
    }

    // Center Reactive GLSL Orb Stage
    Item {
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumHeight: 240

        Item {
            id: orbBox
            anchors.centerIn: parent
            width: Math.min(parent.width - 16, parent.height - 12, Math.max(220, orbSize + 30))
            height: width

            ShaderEffect {
                id: centerOrbShader
                anchors.fill: parent
                fragmentShader: "shaders/orb.frag.qsb"
                property real uTime: centerCol.shaderTime
                property real uLevel: bridge.level
                property real uStateId: centerCol.stateToId(bridge.state)
                property real uGlow: centerCol.glowIntensity
                property real uRingSpeed: centerCol.ringSpeed
                property real uCoreStyle: centerCol.coreStyleId(theme.core_style || "cognitive_arc")
                property color uPrimaryColor: centerCol.accentPrimary
                property color uSecondaryColor: centerCol.accentSecondary

                Behavior on uLevel { NumberAnimation { duration: 45; easing.type: Easing.OutQuad } }
                Behavior on uStateId { NumberAnimation { duration: 200; easing.type: Easing.InOutQuad } }
            }

            // Center Emblem & Live State inside Core
            Column {
                anchors.centerIn: parent
                spacing: 2
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: coreTitle
                    color: textColor
                    font.pixelSize: Math.round(Math.max(15, orbBox.width * 0.068) * fontScale)
                    font.bold: true
                    font.letterSpacing: 3.0
                }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: bridge.state.toUpperCase()
                    color: bridge.state === "speaking" ? accentSecondary : accentPrimary
                    font.pixelSize: Math.round(9.5 * fontScale)
                    font.bold: true
                    font.letterSpacing: 2.0
                }
            }

            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                    if (bridge.micAvailable) bridge.triggerListen()
                }
            }
        }
    }

    // Live Center Audio Waveform Equalizer (constant model=20, zero object churn)
    Row {
        Layout.alignment: Qt.AlignHCenter
        height: 28
        spacing: 4
        Repeater {
            model: 20
            delegate: Rectangle {
                readonly property real centerW: 1.0 - Math.abs(index - 9.5) / 11.0
                readonly property real amp: Math.max(0.1, Math.min(1.0, (0.1 + bridge.level * 0.95) * (0.45 + 0.55 * centerW) * (0.4 + 0.6 * Math.abs(Math.sin(bridge.spectrumPhase + index * 0.52)))))
                anchors.verticalCenter: parent.verticalCenter
                width: 6
                height: Math.max(4, 28 * amp)
                radius: 2
                color: bridge.state === "speaking" ? accentSecondary : accentPrimary
                opacity: 0.45 + 0.55 * amp
                Behavior on height { NumberAnimation { duration: 85 } }
            }
        }
    }

    // Center Interactive Output / Tab Card
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: Math.min(138, Math.max(84, tabStack.implicitHeight + 18))
        radius: panelRadius
        color: Qt.rgba(panelColor.r, panelColor.g, panelColor.b, Math.min(0.95, bgOpacity * 0.9))
        border.color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.38)
        border.width: 1

        ColumnLayout {
            id: tabStack
            anchors.fill: parent
            anchors.margins: 10
            spacing: 5

            // COMMAND TAB
            ColumnLayout {
                visible: bridge.activeDockTab === "command"
                Layout.fillWidth: true
                spacing: 4
                Text {
                    visible: bridge.transcript.length > 0
                    Layout.fillWidth: true
                    text: "USER // " + bridge.transcript
                    color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.7)
                    font.pixelSize: Math.round(10.5 * fontScale)
                    elide: Text.ElideRight
                }
                ScrollView {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 68
                    clip: true
                    TextArea {
                        readOnly: true
                        text: bridge.replyText
                        color: textColor
                        font.pixelSize: Math.round(12 * fontScale)
                        wrapMode: Text.Wrap
                        background: Item {}
                    }
                }
            }

            // PROCESSES TAB
            ColumnLayout {
                visible: bridge.activeDockTab === "processes"
                Layout.fillWidth: true
                spacing: 3
                Text {
                    text: "ACTIVE PROCESS MATRIX (" + (bridge.telemetry.processCount || 0) + " running)"
                    color: accentPrimary
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                }
                Repeater {
                    model: 6
                    delegate: RowLayout {
                        readonly property var procItem: (bridge.telemetry.topProcesses && index < bridge.telemetry.topProcesses.length) ? bridge.telemetry.topProcesses[index] : null
                        visible: procItem !== null
                        Layout.fillWidth: true
                        Text {
                            text: procItem ? procItem.name : ""
                            color: textColor
                            font.pixelSize: Math.round(10.5 * fontScale)
                            Layout.fillWidth: true
                        }
                        Text {
                            text: procItem ? (Math.round(procItem.memory_mb) + " MB") : ""
                            color: accentSecondary
                            font.pixelSize: Math.round(10.5 * fontScale)
                            font.bold: true
                        }
                    }
                }
            }

            // LOGS TAB
            ColumnLayout {
                visible: bridge.activeDockTab === "logs"
                Layout.fillWidth: true
                spacing: 3
                Text {
                    text: "LIVE SYSTEM EVENT STREAM"
                    color: accentPrimary
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                }
                ListView {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 68
                    clip: true
                    model: bridge.liveLogs
                    delegate: Text {
                        text: modelData
                        color: textColor
                        font.family: "Consolas"
                        font.pixelSize: Math.round(9.5 * fontScale)
                    }
                }
            }

            // FILES / SHORTCUTS TAB
            ColumnLayout {
                visible: bridge.activeDockTab === "files"
                Layout.fillWidth: true
                spacing: 4
                Text {
                    text: "QUICK VOICE & FILE DIRECTIVES"
                    color: accentPrimary
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                }
                Text {
                    Layout.fillWidth: true
                    text: "Try: 'Search my Documents for *.pdf'  •  'Take a screenshot'  •  'Open Notepad'  •  'Run a Python script to list large files'"
                    color: textColor
                    font.pixelSize: Math.round(10.5 * fontScale)
                    wrapMode: Text.Wrap
                }
            }
        }
    }

    // Bottom Action Dock Strip
    RowLayout {
        Layout.fillWidth: true
        spacing: 6

        component DockBtn: Button {
            property string tabId: ""
            property string iconGlyph: ""
            property string labelText: ""
            readonly property bool selected: tabId !== "" && bridge.activeDockTab === tabId
            Layout.fillWidth: true
            implicitHeight: 36
            background: Rectangle {
                radius: 6
                color: selected
                    ? Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.24)
                    : Qt.rgba(panelColor.r, panelColor.g, panelColor.b, 0.8)
                border.color: selected ? accentPrimary : Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.28)
            }
            contentItem: RowLayout {
                spacing: 4
                Text {
                    text: iconGlyph
                    font.pixelSize: Math.round(11 * fontScale)
                    Layout.alignment: Qt.AlignHCenter
                }
                Text {
                    text: labelText
                    color: textColor
                    font.pixelSize: Math.round(9.5 * fontScale)
                    font.bold: true
                    elide: Text.ElideRight
                }
            }
        }

        DockBtn { tabId: "command";   iconGlyph: "❯_"; labelText: "TERMINAL";  onClicked: bridge.setActiveDockTab("command") }
        DockBtn { tabId: "processes"; iconGlyph: "📊"; labelText: "PROCESSES"; onClicked: bridge.setActiveDockTab("processes") }
        DockBtn { tabId: "files";     iconGlyph: "📁"; labelText: "FILES";     onClicked: bridge.setActiveDockTab("files") }
        DockBtn { tabId: "logs";      iconGlyph: "📜"; labelText: "LOGS";      onClicked: bridge.setActiveDockTab("logs") }
        DockBtn { tabId: "";          iconGlyph: "🎨"; labelText: "CUSTOMIZE"; onClicked: bridge.setSettingsOpen(!bridge.settingsOpen) }
        DockBtn { tabId: "";          iconGlyph: "◎";  labelText: "MINI ORB";  onClicked: centerCol.toggleCompactOrb() }
    }

    // Bottom Command Prompt Input
    RowLayout {
        Layout.fillWidth: true
        spacing: 8

        TextField {
            id: fullCmdInput
            Layout.fillWidth: true
            implicitHeight: 38
            placeholderText: bridge.micAvailable
                ? "ULTRON // Awaiting Command... (Say 'Hey Ultron', click 🎙, or type)"
                : "ULTRON // Awaiting Command..."
            placeholderTextColor: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.45)
            color: textColor
            font.family: "Consolas"
            font.pixelSize: Math.round(12 * fontScale)
            background: Rectangle {
                radius: panelRadius
                color: Qt.rgba(0, 0, 0, 0.45)
                border.color: fullCmdInput.activeFocus
                    ? accentPrimary
                    : Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.4)
                border.width: 1
            }
            onAccepted: {
                if (text.trim().length > 0) {
                    bridge.submitCommand(text)
                    text = ""
                }
            }
        }

        Button {
            visible: bridge.micAvailable
            text: "🎙"
            implicitWidth: 42
            implicitHeight: 38
            background: Rectangle {
                radius: panelRadius
                color: bridge.state === "listening" ? accentPrimary : Qt.rgba(panelColor.r, panelColor.g, panelColor.b, 0.9)
                border.color: bridge.state === "listening" ? accentSecondary : accentPrimary
            }
            contentItem: Text {
                text: parent.text; color: "#FFFFFF"; font.pixelSize: 15
                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
            }
            onClicked: bridge.triggerListen()
        }

        Button {
            visible: bridge.state === "speaking"
            text: "■ STOP"
            implicitHeight: 38
            leftPadding: 12; rightPadding: 12
            background: Rectangle {
                radius: panelRadius
                color: Qt.rgba(accentSecondary.r, accentSecondary.g, accentSecondary.b, 0.9)
                border.color: accentSecondary
            }
            contentItem: Text {
                text: parent.text
                color: "#1A0B04"
                font.pixelSize: Math.round(11 * fontScale)
                font.bold: true
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
            }
            onClicked: bridge.stopSpeaking()
        }

        Button {
            text: "EXECUTE"
            implicitHeight: 38
            leftPadding: 14; rightPadding: 14
            background: Rectangle {
                radius: panelRadius
                color: accentPrimary
            }
            contentItem: Text {
                text: parent.text
                color: "#040B14"
                font.pixelSize: Math.round(11 * fontScale)
                font.bold: true
                font.letterSpacing: 1.0
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
            }
            onClicked: {
                if (fullCmdInput.text.trim().length > 0) {
                    bridge.submitCommand(fullCmdInput.text)
                    fullCmdInput.text = ""
                }
            }
        }
    }
}
