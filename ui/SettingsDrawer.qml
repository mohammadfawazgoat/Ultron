import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: drawer
    required property var bridge
    property var theme: bridge.activeTheme

    readonly property color accentPrimary: theme.accent_primary || "#00D4FF"
    readonly property color accentSecondary: theme.accent_secondary || "#FF9E2C"
    readonly property color surfaceColor: theme.surface_color || "#040B14"
    readonly property color panelColor: theme.panel_color || "#081726"
    readonly property color textColor: theme.text_color || "#E6F4FF"
    readonly property real bgOpacity: theme.background_opacity !== undefined ? theme.background_opacity : 0.92
    readonly property real fontScale: theme.font_scale !== undefined ? theme.font_scale : 1.0

    width: 390
    height: 580
    radius: 14
    color: Qt.rgba(surfaceColor.r, surfaceColor.g, surfaceColor.b, 0.96)
    border.color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.55)
    border.width: 1.5

    visible: bridge.settingsOpen
    opacity: bridge.settingsOpen ? 1.0 : 0.0
    scale: bridge.settingsOpen ? 1.0 : 0.95
    transformOrigin: Item.TopRight

    Behavior on opacity { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
    Behavior on scale { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            Rectangle { width: 4; height: 14; radius: 2; color: accentPrimary }
            Text {
                text: "ULTRON HUD CUSTOMIZER"
                color: textColor
                font.pixelSize: Math.round(13 * fontScale)
                font.bold: true
                font.letterSpacing: 1.5
                Layout.fillWidth: true
            }
            Button {
                text: "✕"
                implicitWidth: 28; implicitHeight: 28
                background: Rectangle {
                    radius: 14
                    color: parent.hovered ? Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.28) : "transparent"
                }
                contentItem: Text {
                    text: parent.text; color: textColor; font.pixelSize: 13
                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                }
                onClicked: bridge.setSettingsOpen(false)
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.25) }

        ScrollView {
            id: drawerScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical: ScrollBar {
                parent: drawerScroll
                x: drawerScroll.width - width
                y: 0
                height: drawerScroll.height
                policy: ScrollBar.AsNeeded
                implicitWidth: 6
                contentItem: Rectangle {
                    implicitWidth: 4; radius: 2
                    color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.65)
                }
                background: Rectangle { color: "transparent" }
            }

            ColumnLayout {
                width: Math.max(260, drawerScroll.availableWidth - 14)
                spacing: 12

                // 1. THEME PRESET (ULTRON ONLY)
                Text {
                    visible: bridge.availableThemes.length > 1
                    text: "THEME PRESETS"
                    color: accentPrimary
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                    font.letterSpacing: 1.2
                }

                Flow {
                    visible: bridge.availableThemes.length > 1
                    Layout.fillWidth: true
                    spacing: 6
                    Repeater {
                        model: bridge.availableThemes
                        delegate: Button {
                            readonly property bool isActive: (theme.id || "") === modelData.id
                            text: modelData.name
                            implicitHeight: 30
                            leftPadding: 10; rightPadding: 10
                            background: Rectangle {
                                radius: 7
                                color: isActive
                                    ? Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.28)
                                    : Qt.rgba(1, 1, 1, 0.06)
                                border.color: isActive ? accentPrimary : Qt.rgba(1, 1, 1, 0.16)
                            }
                            contentItem: Text {
                                text: parent.text; color: textColor
                                font.pixelSize: Math.round(11 * fontScale); font.bold: isActive
                                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                            }
                            onClicked: bridge.selectTheme(modelData.id)
                        }
                    }
                }

                // 2. LAYOUT & CORE GEOMETRY
                Text {
                    text: "LAYOUT & CORE STYLE"
                    color: accentPrimary
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                    font.letterSpacing: 1.2
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Repeater {
                        model: [
                            { id: "hologram",     label: "Skull HUD" },
                            { id: "full_hud",     label: "3-Col OS" },
                            { id: "floating_orb", label: "Orb" },
                            { id: "docked_pill",  label: "Pill" }
                        ]
                        delegate: Button {
                            readonly property bool active: (theme.layout_mode || "hologram") === modelData.id
                            Layout.fillWidth: true
                            text: modelData.label
                            implicitHeight: 28
                            background: Rectangle {
                                radius: 6
                                color: active ? Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.28) : Qt.rgba(1, 1, 1, 0.06)
                                border.color: active ? accentPrimary : Qt.rgba(1, 1, 1, 0.14)
                            }
                            contentItem: Text {
                                text: parent.text; color: textColor; font.pixelSize: Math.round(10 * fontScale); font.bold: active
                                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                            }
                            onClicked: bridge.updateThemeProperty("layout_mode", modelData.id)
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Repeater {
                        model: [
                            { id: "cognitive_arc",  label: "Cognitive Arc" },
                            { id: "quantum_hex",    label: "Quantum Hex" },
                            { id: "overdrive_gear", label: "Overdrive Gear" }
                        ]
                        delegate: Button {
                            readonly property bool active: (theme.core_style || "cognitive_arc") === modelData.id
                            Layout.fillWidth: true
                            text: modelData.label
                            implicitHeight: 28
                            background: Rectangle {
                                radius: 6
                                color: active ? Qt.rgba(accentSecondary.r, accentSecondary.g, accentSecondary.b, 0.26) : Qt.rgba(1, 1, 1, 0.06)
                                border.color: active ? accentSecondary : Qt.rgba(1, 1, 1, 0.14)
                            }
                            contentItem: Text {
                                text: parent.text; color: textColor; font.pixelSize: Math.round(10 * fontScale); font.bold: active
                                horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                            }
                            onClicked: bridge.updateThemeProperty("core_style", modelData.id)
                        }
                    }
                }

                // Core Title / Callsign
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text { text: "Core Callsign"; color: textColor; font.pixelSize: Math.round(11 * fontScale); Layout.preferredWidth: 86 }
                    TextField {
                        Layout.fillWidth: true
                        text: theme.core_title || "ULTRON"
                        color: textColor
                        font.pixelSize: Math.round(11 * fontScale)
                        background: Rectangle { radius: 6; color: Qt.rgba(1, 1, 1, 0.07); border.color: Qt.rgba(1, 1, 1, 0.16) }
                        onEditingFinished: {
                            if (text.trim().length > 0) bridge.updateThemeProperty("core_title", text.trim().toUpperCase())
                        }
                    }
                }

                // 3. COLOR PALETTE
                Text {
                    text: "COLORS & SWATCHES"
                    color: accentPrimary
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                    font.letterSpacing: 1.2
                }

                component ColorRow: RowLayout {
                    property string label: ""
                    property string propKey: ""
                    property string currentHex: "#00D4FF"
                    Layout.fillWidth: true
                    spacing: 8
                    Text { text: label; color: textColor; font.pixelSize: Math.round(11 * fontScale); Layout.preferredWidth: 86 }
                    TextField {
                        Layout.fillWidth: true
                        text: currentHex
                        color: textColor
                        font.pixelSize: Math.round(11 * fontScale)
                        background: Rectangle { radius: 6; color: Qt.rgba(1, 1, 1, 0.07); border.color: Qt.rgba(1, 1, 1, 0.16) }
                        onEditingFinished: {
                            if (/^#[0-9A-Fa-f]{6}$/.test(text.trim())) bridge.updateThemeProperty(propKey, text.trim())
                        }
                    }
                    Rectangle { width: 22; height: 22; radius: 6; color: currentHex; border.color: Qt.rgba(1, 1, 1, 0.35) }
                }

                ColorRow { label: "Primary Glow"; propKey: "accent_primary"; currentHex: theme.accent_primary || "#00D4FF" }
                ColorRow { label: "Secondary"; propKey: "accent_secondary"; currentHex: theme.accent_secondary || "#FF9E2C" }
                ColorRow { label: "HUD Surface"; propKey: "surface_color"; currentHex: theme.surface_color || "#040B14" }
                ColorRow { label: "Panel Fill"; propKey: "panel_color"; currentHex: theme.panel_color || "#081726" }

                // Quick Accent Swatches
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Text { text: "Quick Tint"; color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.72); font.pixelSize: 10; Layout.preferredWidth: 86 }
                    Repeater {
                        model: ["#00D4FF", "#00F0B5", "#FF2A2A", "#FF9E2C", "#A855F7", "#38BDF8", "#E2E8F0"]
                        delegate: Rectangle {
                            width: 22; height: 22; radius: 11; color: modelData
                            border.color: (theme.accent_primary || "") === modelData ? "#FFFFFF" : Qt.rgba(1, 1, 1, 0.3)
                            border.width: (theme.accent_primary || "") === modelData ? 2 : 1
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: bridge.updateThemeProperty("accent_primary", modelData)
                            }
                        }
                    }
                }

                // 4. VISUAL TUNING SLIDERS
                Text {
                    text: "VISUAL & SHADER TUNING"
                    color: accentPrimary
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                    font.letterSpacing: 1.2
                }

                component SliderRow: ColumnLayout {
                    property string label: ""
                    property string propKey: ""
                    property real fromVal: 0.0
                    property real toVal: 1.0
                    property real stepVal: 0.05
                    property real curVal: 1.0
                    property string suffix: ""
                    property int decimals: 2
                    Layout.fillWidth: true
                    spacing: 2
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: label; color: textColor; font.pixelSize: Math.round(11 * fontScale); Layout.fillWidth: true }
                        Text { text: Number(sl.value).toFixed(decimals) + suffix; color: accentSecondary; font.pixelSize: 11; font.bold: true }
                    }
                    Slider {
                        id: sl
                        Layout.fillWidth: true
                        from: fromVal; to: toVal; stepSize: stepVal
                        value: curVal
                        onMoved: bridge.updateThemeProperty(propKey, decimals === 0 ? Math.round(value) : Number(value.toFixed(decimals)))
                    }
                }

                SliderRow { label: "Core Glow Intensity"; propKey: "glow_intensity"; fromVal: 0.3; toVal: 2.2; stepVal: 0.05; curVal: theme.glow_intensity !== undefined ? theme.glow_intensity : 1.35 }
                SliderRow { label: "Ring Rotation Speed"; propKey: "ring_speed"; fromVal: 0.2; toVal: 3.0; stepVal: 0.05; curVal: theme.ring_speed !== undefined ? theme.ring_speed : 1.0 }
                SliderRow { label: "Shader Frame Rate"; propKey: "shader_fps"; fromVal: 8; toVal: 30; stepVal: 2; decimals: 0; suffix: " fps"; curVal: theme.shader_fps !== undefined ? theme.shader_fps : 18 }
                SliderRow { label: "Core / Orb Size"; propKey: "orb_size"; fromVal: 160; toVal: 380; stepVal: 10; decimals: 0; suffix: " px"; curVal: theme.orb_size !== undefined ? theme.orb_size : 310 }
                SliderRow { label: "HUD Grid Opacity"; propKey: "grid_opacity"; fromVal: 0.0; toVal: 0.6; stepVal: 0.02; curVal: theme.grid_opacity !== undefined ? theme.grid_opacity : 0.22 }
                SliderRow { label: "HUD Opacity"; propKey: "background_opacity"; fromVal: 0.4; toVal: 1.0; stepVal: 0.02; curVal: theme.background_opacity !== undefined ? theme.background_opacity : 0.92 }
                SliderRow { label: "Panel Corner Radius"; propKey: "panel_radius"; fromVal: 0; toVal: 20; stepVal: 2; decimals: 0; suffix: " px"; curVal: theme.panel_radius !== undefined ? theme.panel_radius : 8 }
                SliderRow { label: "Font Scale"; propKey: "font_scale"; fromVal: 0.85; toVal: 1.3; stepVal: 0.05; curVal: theme.font_scale !== undefined ? theme.font_scale : 1.0 }

                // 5. PANEL VISIBILITY
                Text {
                    text: "HUD PANEL MODULES"
                    color: accentPrimary
                    font.pixelSize: Math.round(10 * fontScale)
                    font.bold: true
                    font.letterSpacing: 1.2
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    rowSpacing: 4
                    columnSpacing: 8
                    Repeater {
                        model: [
                            { key: "show_metrics",   label: "System Metrics" },
                            { key: "show_sensors",   label: "Telemetry & Procs" },
                            { key: "show_voice_hud", label: "Voice Spectrum" },
                            { key: "show_modules",   label: "Capabilities Grid" },
                            { key: "show_protocols", label: "Active Protocols" },
                            { key: "show_feed",      label: "Live Feed Log" }
                        ]
                        delegate: CheckBox {
                            text: modelData.label
                            checked: theme[modelData.key] !== false
                            contentItem: Text {
                                text: parent.text; color: textColor; font.pixelSize: Math.round(10.5 * fontScale)
                                leftPadding: parent.indicator.width + 6; verticalAlignment: Text.AlignVCenter
                            }
                            onToggled: bridge.updateThemeProperty(modelData.key, checked)
                        }
                    }
                }

                Rectangle { Layout.fillWidth: true; height: 1; color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.22) }

                // 6. AI, API KEY & VOICE
                RowLayout {
                    Layout.fillWidth: true
                    Text { text: "GEMINI API & MODEL"; color: accentPrimary; font.pixelSize: Math.round(10 * fontScale); font.bold: true; Layout.fillWidth: true }
                    Text { text: bridge.hasApiKey ? "● Linked" : "○ Missing"; color: bridge.hasApiKey ? "#38D996" : "#FF6B6B"; font.pixelSize: 10; font.bold: true }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    TextField {
                        id: apiKeyField
                        Layout.fillWidth: true
                        placeholderText: bridge.hasApiKey ? "Enter new key to update..." : "Paste GEMINI_API_KEY..."
                        placeholderTextColor: Qt.rgba(1, 1, 1, 0.35)
                        echoMode: TextInput.Password
                        color: textColor
                        font.pixelSize: Math.round(11 * fontScale)
                        background: Rectangle { radius: 6; color: Qt.rgba(1, 1, 1, 0.07); border.color: Qt.rgba(1, 1, 1, 0.16) }
                    }
                    Button {
                        text: "Save"
                        implicitHeight: 30
                        background: Rectangle { radius: 6; color: accentPrimary }
                        contentItem: Text { text: parent.text; color: "#040B14"; font.pixelSize: 11; font.bold: true; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        onClicked: {
                            if (apiKeyField.text.trim().length > 0) {
                                bridge.saveApiKey(apiKeyField.text)
                                apiKeyField.text = ""
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text { text: "Gemini Model"; color: textColor; font.pixelSize: Math.round(11 * fontScale); Layout.preferredWidth: 86 }
                    ComboBox {
                        Layout.fillWidth: true
                        editable: true
                        model: ["gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-2.5-pro"]
                        currentIndex: Math.max(0, model.indexOf(bridge.geminiModel))
                        editText: bridge.geminiModel
                        onActivated: bridge.setGeminiModel(currentText)
                        onAccepted: bridge.setGeminiModel(editText)
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text { text: "Wake Word"; color: textColor; font.pixelSize: Math.round(11 * fontScale); Layout.preferredWidth: 86 }
                    ComboBox {
                        Layout.fillWidth: true
                        editable: true
                        model: ["hey_ultron", "hey_jarvis", "alexa", "hey_mycroft"]
                        currentIndex: Math.max(0, model.indexOf(bridge.wakeWord))
                        editText: bridge.wakeWord
                        onActivated: bridge.setWakeWord(currentText)
                        onAccepted: bridge.setWakeWord(editText)
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text { text: "TTS Voice"; color: textColor; font.pixelSize: Math.round(11 * fontScale); Layout.preferredWidth: 86 }
                    ComboBox {
                        Layout.fillWidth: true
                        model: ["bm_george", "bm_lewis", "bm_daniel", "am_michael", "am_adam", "af_heart", "af_bella", "piper_default", "system_default"]
                        currentIndex: Math.max(0, model.indexOf(bridge.ttsVoice))
                        onActivated: bridge.setTtsVoice(currentText)
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Text { text: "Hands-free (no wake word)"; color: textColor; font.pixelSize: Math.round(11 * fontScale); Layout.fillWidth: true }
                    Switch { checked: bridge.alwaysListen; onToggled: bridge.setAlwaysListen(checked) }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Text { text: "Voice Synthesis Output"; color: textColor; font.pixelSize: Math.round(11 * fontScale); Layout.fillWidth: true }
                    Switch { checked: bridge.ttsEnabled; onToggled: bridge.setTtsEnabled(checked) }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Text { text: "Safe Mode (confirm risky ops)"; color: textColor; font.pixelSize: Math.round(11 * fontScale); Layout.fillWidth: true }
                    Switch { checked: bridge.safeMode; onToggled: bridge.setSafeMode(checked) }
                }

                Button {
                    Layout.fillWidth: true
                    text: "Reset Active Theme Preset"
                    implicitHeight: 30
                    background: Rectangle { radius: 7; color: Qt.rgba(1, 1, 1, 0.06); border.color: Qt.rgba(1, 1, 1, 0.16) }
                    contentItem: Text {
                        text: parent.text; color: textColor; font.pixelSize: 11
                        horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                    }
                    onClicked: bridge.resetThemePreset(theme.id || "ultron_cognitive_blue")
                }

                Text {
                    Layout.fillWidth: true
                    visible: bridge.statusMessage.length > 0
                    text: bridge.statusMessage
                    color: accentSecondary
                    font.pixelSize: 10
                    wrapMode: Text.Wrap
                }
            }
        }
    }
}
