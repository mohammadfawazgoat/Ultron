import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: rightCol
    required property var bridge
    required property var theme

    readonly property color accentPrimary: theme.accent_primary || "#00D4FF"
    readonly property color accentSecondary: theme.accent_secondary || "#FF9E2C"
    readonly property color panelColor: theme.panel_color || "#081726"
    readonly property color textColor: theme.text_color || "#E6F4FF"
    readonly property real bgOpacity: theme.background_opacity !== undefined ? theme.background_opacity : 0.92
    readonly property int panelRadius: theme.panel_radius !== undefined ? theme.panel_radius : 8
    readonly property real fontScale: theme.font_scale !== undefined ? theme.font_scale : 1.0

    spacing: 10

    readonly property var capabilityTiles: [
        { id: "stats",       icon: "📊", title: "SYSTEM STATS",   sub: "CPU / RAM / GPU" },
        { id: "screenshot",  icon: "📷", title: "SCREEN CAPTURE", sub: "Save PNG snapshot" },
        { id: "processes",   icon: "⚙",  title: "TASK MATRIX",    sub: "Inspect running apps" },
        { id: "clipboard",   icon: "📋", title: "CLIPBOARD AI",   sub: "Read & summarize" },
        { id: "media_toggle",icon: "⏯",  title: "MEDIA LINK",     sub: "Play / pause stream" },
        { id: "mute_volume", icon: "🔇", title: "AUDIO MUTE",     sub: "Toggle master sound" },
        { id: "files",       icon: "📁", title: "DATA VAULT",     sub: "Paths & shortcuts" },
        { id: "customize",   icon: "🎨", title: "HUD CUSTOMIZER", sub: "Themes & layout" }
    ]

    // 1. MODULES & CAPABILITIES
    HudPanel {
        visible: theme.show_modules !== false
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredHeight: 225
        title: "MODULES & CAPABILITIES"
        accentColor: accentPrimary
        secondaryColor: accentSecondary
        panelColor: panelColor
        textColor: textColor
        bgOpacity: bgOpacity
        panelRadius: panelRadius
        fontScale: fontScale
        onCloseRequested: bridge.updateThemeProperty("show_modules", false)

        GridLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            columns: 2
            rowSpacing: 6
            columnSpacing: 6

            Repeater {
                model: rightCol.capabilityTiles
                delegate: Button {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    implicitHeight: 42
                    background: Rectangle {
                        radius: Math.max(4, panelRadius - 2)
                        color: parent.hovered
                            ? Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.22)
                            : Qt.rgba(1, 1, 1, 0.04)
                        border.color: parent.hovered
                            ? accentPrimary
                            : Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.28)
                        border.width: 1
                    }
                    contentItem: RowLayout {
                        spacing: 6
                        Text {
                            text: modelData.icon
                            font.pixelSize: Math.round(14 * fontScale)
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            Text {
                                text: modelData.title
                                color: textColor
                                font.pixelSize: Math.round(9.5 * fontScale)
                                font.bold: true
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                            Text {
                                text: modelData.sub
                                color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.62)
                                font.pixelSize: Math.round(8.5 * fontScale)
                                elide: Text.ElideRight
                                Layout.fillWidth: true
                            }
                        }
                    }
                    onClicked: bridge.runQuickAction(modelData.id)
                }
            }
        }
    }

    // 2. ACTIVE PROTOCOLS
    HudPanel {
        visible: theme.show_protocols !== false
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredHeight: 175
        title: "ACTIVE PROTOCOLS"
        accentColor: accentPrimary
        secondaryColor: accentSecondary
        panelColor: panelColor
        textColor: textColor
        bgOpacity: bgOpacity
        panelRadius: panelRadius
        fontScale: fontScale
        onCloseRequested: bridge.updateThemeProperty("show_protocols", false)

        component ProtocolRow: Rectangle {
            property string label: ""
            property string statusText: ""
            property bool active: false
            property color tint: accentPrimary
            signal toggled(bool checked)

            Layout.fillWidth: true
            height: 30
            radius: 5
            color: Qt.rgba(tint.r, tint.g, tint.b, active ? 0.12 : 0.04)
            border.color: Qt.rgba(tint.r, tint.g, tint.b, active ? 0.48 : 0.18)

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 6
                Text {
                    text: label + ": "
                    color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.85)
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                }
                Text {
                    text: statusText
                    color: active ? tint : Qt.rgba(textColor.r, textColor.g, textColor.b, 0.5)
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                    Layout.fillWidth: true
                }
                Switch {
                    checked: active
                    scale: 0.78
                    onToggled: parent.parent.toggled(checked)
                }
            }
        }

        ProtocolRow {
            label: "SAFETY GATE"
            statusText: bridge.safeMode ? "ENGAGED" : "BYPASSED"
            active: bridge.safeMode
            tint: bridge.safeMode ? "#38D996" : accentSecondary
            onToggled: function(c) { bridge.setSafeMode(c) }
        }

        ProtocolRow {
            label: "HANDS-FREE VOICE"
            statusText: bridge.alwaysListen ? "DIRECT" : "WAKE WORD"
            active: bridge.alwaysListen
            tint: accentPrimary
            onToggled: function(c) { bridge.setAlwaysListen(c) }
        }

        ProtocolRow {
            label: "VOICE SYNTHESIS"
            statusText: bridge.ttsEnabled ? "ONLINE" : "MUTED"
            active: bridge.ttsEnabled
            tint: accentPrimary
            onToggled: function(c) { bridge.setTtsEnabled(c) }
        }

        ProtocolRow {
            label: "NEURAL GRID"
            statusText: bridge.hasApiKey ? "LINKED" : "OFFLINE"
            active: bridge.hasApiKey
            tint: bridge.hasApiKey ? "#38D996" : accentSecondary
            onToggled: function() { bridge.setSettingsOpen(true) }
        }
    }

    // 3. COMMUNICATIONS & TERMINAL LOG
    HudPanel {
        visible: theme.show_feed !== false
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredHeight: 185
        title: "COMMUNICATIONS & LIVE FEED"
        accentColor: accentPrimary
        secondaryColor: accentSecondary
        panelColor: panelColor
        textColor: textColor
        bgOpacity: bgOpacity
        panelRadius: panelRadius
        fontScale: fontScale
        onCloseRequested: bridge.updateThemeProperty("show_feed", false)

        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            radius: 5
            color: Qt.rgba(0, 0, 0, 0.34)
            border.color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.22)

            ListView {
                id: feedList
                anchors.fill: parent
                anchors.margins: 6
                clip: true
                model: bridge.liveLogs
                onCountChanged: positionViewAtEnd()
                delegate: Text {
                    width: feedList.width
                    text: modelData
                    color: modelData.indexOf("SAFETY") >= 0
                        ? accentSecondary
                        : Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.88)
                    font.family: "Consolas"
                    font.pixelSize: Math.round(9.5 * fontScale)
                    wrapMode: Text.Wrap
                }
            }
        }
    }
}
