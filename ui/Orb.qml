import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: root
    required property var bridge

    readonly property var theme: bridge.activeTheme
    readonly property color accentPrimary: theme.accent_primary || "#00D4FF"
    readonly property color accentSecondary: theme.accent_secondary || "#FF9E2C"
    readonly property color surfaceColor: theme.surface_color || "#040B14"
    readonly property color panelColor: theme.panel_color || "#081726"
    readonly property color textColor: theme.text_color || "#E6F4FF"
    readonly property real glowIntensity: theme.glow_intensity !== undefined ? theme.glow_intensity : 1.35
    readonly property real ringSpeed: theme.ring_speed !== undefined ? theme.ring_speed : 1.0
    readonly property real gridOpacity: theme.grid_opacity !== undefined ? theme.grid_opacity : 0.22
    readonly property real bgOpacity: theme.background_opacity !== undefined ? theme.background_opacity : 0.92
    readonly property real fontScale: theme.font_scale !== undefined ? theme.font_scale : 1.0
    readonly property int orbSize: theme.orb_size !== undefined ? theme.orb_size : 310
    // A lower default keeps the animated HUD smooth without keeping the GPU busy.
    readonly property int shaderFps: theme.shader_fps !== undefined ? Math.max(12, Math.min(36, Math.round(theme.shader_fps))) : 28
    readonly property string layoutMode: theme.layout_mode || "hologram"
    readonly property string coreTitle: theme.core_title || "ULTRON"
    readonly property bool isHologram: layoutMode === "hologram"
    readonly property bool isFullHud: layoutMode === "full_hud"
    readonly property bool isFullScreenWindow: isFullHud

    Shortcut {
        sequences: ["Esc"]
        context: Qt.ApplicationShortcut
        enabled: root.visible
        onActivated: bridge.stopSpeaking()
    }

    property bool commandBarExpanded: true
    property bool isFullscreen: false
    property string confirmReqId: ""
    property string confirmAction: ""
    property string confirmDesc: ""
    property string confirmDetails: ""
    property bool confirmOpen: false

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

    flags: isFullHud
        ? (Qt.Window | Qt.FramelessWindowHint)
        : (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
    color: isFullHud ? surfaceColor : "transparent"
    visible: true

    readonly property int holoWidth: Math.max(440, orbSize + 24)
    readonly property int holoHeight: Math.max(450, orbSize + 24)

    width: isFullHud
        ? Screen.desktopAvailableWidth
        : (isHologram
            ? (holoWidth + (bridge.settingsOpen ? 406 : 0))
            : (Math.max(layoutMode === "docked_pill" ? 440 : Math.max(330, orbSize + 40), 0) + (bridge.settingsOpen ? 406 : 0)))
    height: isFullHud
        ? Screen.desktopAvailableHeight
        : (isHologram
            ? Math.max(bridge.settingsOpen ? 600 : 0, holoHeight)
            : Math.max(bridge.settingsOpen ? 596 : 0, (layoutMode === "docked_pill" ? 136 : orbSize + (commandBarExpanded ? 210 : 58))))

    x: isFullHud
        ? 0
        : (isHologram
            ? Math.round((Screen.desktopAvailableWidth - holoWidth) / 2)
            : (Screen.desktopAvailableWidth - width - 28))
    y: isFullHud
        ? 0
        : (isHologram
            ? Math.round((Screen.desktopAvailableHeight - holoHeight) / 2)
            : (Screen.desktopAvailableHeight - height - 44))

    visibility: isFullHud
        ? (isFullscreen ? Window.FullScreen : Window.Maximized)
        : Window.Windowed

    Connections {
        target: bridge
        function onConfirmationRequested(reqId, actionName, description, details) {
            root.confirmReqId = reqId
            root.confirmAction = actionName
            root.confirmDesc = description
            root.confirmDetails = details
            root.confirmOpen = true
        }
        function onConfirmationCleared() {
            root.confirmOpen = false
        }
    }

    property real shaderTime: 0.0
    // Frame-capped shader clock: 8 fps idle, capped at 18 fps while active.
    // A plain NumberAnimation forced the whole window to repaint at vsync (60+ fps).
    Timer {
        interval: Math.round(1000 / (bridge.state === "idle" ? Math.min(root.shaderFps, 24) : Math.min(root.shaderFps, 32)))
        repeat: true
        running: root.visible
        onTriggered: root.shaderTime += interval / 1000.0
    }

    // =========================================================================
    // MODE 0: TRANSPARENT FLOATING SKULL HOLOGRAM WIDGET (NO BACKGROUND)
    // =========================================================================
    Loader {
        id: hologramLoader
        active: isHologram
        visible: isHologram
        anchors.left: parent.left
        anchors.top: parent.top
        width: root.holoWidth
        height: root.holoHeight
        sourceComponent: Component {
            HologramView {
                bridge: root.bridge
                theme: root.theme
                shaderTime: root.shaderTime
                confirmOpen: root.confirmOpen
                confirmReqId: root.confirmReqId
                confirmAction: root.confirmAction
                confirmDesc: root.confirmDesc
                confirmDetails: root.confirmDetails
                onDragDelta: function(dx, dy) { root.x += dx; root.y += dy }
            }
        }
    }

    SettingsDrawer {
        visible: isHologram && bridge.settingsOpen
        anchors.top: parent.top
        anchors.left: hologramLoader.right
        anchors.leftMargin: 12
        anchors.topMargin: 8
        height: Math.min(590, root.height - 16)
        bridge: root.bridge
        z: 20
    }

    // =========================================================================
    // MODE A: FULL-SCREEN 3-COLUMN CYBERNETIC AI OS HUD
    // =========================================================================
    Loader {
        active: isFullHud
        visible: isFullHud
        anchors.fill: parent
        sourceComponent: Component {
    Rectangle {
        anchors.fill: parent
        color: surfaceColor

        // Lightweight GPU-quad sci-fi grid (replaces heavy 1920x1080 Canvas)
        Item {
            anchors.fill: parent
            opacity: root.gridOpacity * 0.45
            Repeater {
                model: 12
                Rectangle {
                    x: (parent.width / 12) * index
                    y: 0; width: 1; height: parent.height
                    color: root.accentPrimary
                }
            }
            Repeater {
                model: 7
                Rectangle {
                    x: 0
                    y: (parent.height / 7) * index
                    width: parent.width; height: 1
                    color: root.accentPrimary
                }
            }
        }

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 12
            spacing: 10

            // TOP TELEMETRY HEADER BAR
            Rectangle {
                Layout.fillWidth: true
                height: 52
                radius: 8
                color: Qt.rgba(panelColor.r, panelColor.g, panelColor.b, 0.92)
                border.color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.45)
                border.width: 1

                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 14
                    anchors.rightMargin: 10
                    spacing: 14

                    // Left Identity
                    RowLayout {
                        spacing: 8
                        Rectangle {
                            width: 10; height: 10; radius: 5
                            color: bridge.state === "speaking" ? accentSecondary : accentPrimary
                        }
                        ColumnLayout {
                            spacing: 0
                            Text {
                                text: root.coreTitle + " AI OS // COGNITIVE SYSTEM READY"
                                color: textColor
                                font.pixelSize: Math.round(13 * fontScale)
                                font.bold: true
                                font.letterSpacing: 1.4
                            }
                            Text {
                                text: "NEURAL SYNC: " + (bridge.hasApiKey ? "99.8% ONLINE" : "API KEY REQUIRED")
                                    + "  •  TOOLS: 20 LOADED"
                                color: accentPrimary
                                font.pixelSize: Math.round(9.5 * fontScale)
                                font.bold: true
                            }
                        }
                    }

                    // Center mini header waveform (constant model=14, zero object churn)
                    Item {
                        Layout.fillWidth: true
                        height: 28
                        Row {
                            anchors.centerIn: parent
                            spacing: 3
                            Repeater {
                                model: 14
                                delegate: Rectangle {
                                    readonly property real amp: Math.max(0.15, Math.min(1.0, (0.14 + bridge.level * 0.9) * (0.45 + 0.55 * Math.abs(Math.sin(bridge.spectrumPhase + index * 0.55)))))
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 4
                                    height: Math.max(4, 24 * amp)
                                    radius: 1.5
                                    color: bridge.state === "speaking" ? accentSecondary : accentPrimary
                                    opacity: 0.78
                                }
                            }
                        }
                    }

                    // Right Telemetry Readouts
                    RowLayout {
                        spacing: 16
                        ColumnLayout {
                            spacing: 0
                            Text { text: "SYSTEM TIME"; color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.55); font.pixelSize: 9; font.bold: true }
                            Text { text: (bridge.telemetry.dateText || "") + " " + (bridge.telemetry.timeText || ""); color: textColor; font.pixelSize: 11; font.bold: true }
                        }
                        ColumnLayout {
                            spacing: 0
                            Text { text: "UPTIME / CORE"; color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.55); font.pixelSize: 9; font.bold: true }
                            Text { text: (bridge.telemetry.uptimeText || "0h 00m") + " • CPU " + Number(bridge.telemetry.cpuPercent || 0).toFixed(0) + "%"; color: accentPrimary; font.pixelSize: 11; font.bold: true }
                        }
                        ColumnLayout {
                            spacing: 0
                            Text { text: "CONNECTIVITY"; color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.55); font.pixelSize: 9; font.bold: true }
                            Text { text: bridge.hasApiKey ? "CLOUD LINKED" : "LOCAL ONLY"; color: bridge.hasApiKey ? "#38D996" : accentSecondary; font.pixelSize: 11; font.bold: true }
                        }
                    }

                    // Window Control Buttons
                    RowLayout {
                        spacing: 4
                        Button {
                            text: "◎"
                            ToolTip.visible: hovered
                            ToolTip.text: "Switch to Compact Floating Orb"
                            implicitWidth: 30; implicitHeight: 28
                            background: Rectangle { radius: 6; color: parent.hovered ? Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.28) : Qt.rgba(1, 1, 1, 0.06) }
                            contentItem: Text { text: parent.text; color: textColor; font.pixelSize: 13; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            onClicked: bridge.updateThemeProperty("layout_mode", "floating_orb")
                        }
                        Button {
                            text: "⚙"
                            implicitWidth: 30; implicitHeight: 28
                            background: Rectangle { radius: 6; color: bridge.settingsOpen ? Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.35) : Qt.rgba(1, 1, 1, 0.06) }
                            contentItem: Text { text: parent.text; color: textColor; font.pixelSize: 13; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            onClicked: bridge.setSettingsOpen(!bridge.settingsOpen)
                        }
                        Button {
                            text: root.isFullscreen ? "❐" : "⛶"
                            implicitWidth: 30; implicitHeight: 28
                            background: Rectangle { radius: 6; color: parent.hovered ? Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.28) : Qt.rgba(1, 1, 1, 0.06) }
                            contentItem: Text { text: parent.text; color: textColor; font.pixelSize: 12; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            onClicked: root.isFullscreen = !root.isFullscreen
                        }
                        Button {
                            text: "─"
                            implicitWidth: 30; implicitHeight: 28
                            background: Rectangle { radius: 6; color: parent.hovered ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(1, 1, 1, 0.06) }
                            contentItem: Text { text: parent.text; color: textColor; font.pixelSize: 12; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            onClicked: root.showMinimized()
                        }
                        Button {
                            text: "✕"
                            implicitWidth: 30; implicitHeight: 28
                            background: Rectangle { radius: 6; color: parent.hovered ? "#D9383A" : Qt.rgba(1, 1, 1, 0.06) }
                            contentItem: Text { text: parent.text; color: textColor; font.pixelSize: 12; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            onClicked: root.visible = false
                        }
                    }
                }
            }

            // MAIN 3-COLUMN WORKSPACE
            RowLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 12

                MetricsPanel {
                    Layout.preferredWidth: Math.max(270, Math.min(340, root.width * 0.24))
                    Layout.fillHeight: true
                    bridge: root.bridge
                    theme: root.theme
                }

                CoreStage {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    bridge: root.bridge
                    theme: root.theme
                    shaderTime: root.shaderTime
                    onToggleCompactOrb: bridge.updateThemeProperty("layout_mode", "floating_orb")
                }

                CapabilitiesPanel {
                    Layout.preferredWidth: Math.max(270, Math.min(340, root.width * 0.24))
                    Layout.fillHeight: true
                    bridge: root.bridge
                    theme: root.theme
                }
            }
        }

        // Slide-over Customizer Drawer in Full HUD Mode
        SettingsDrawer {
            anchors.top: parent.top
            anchors.right: parent.right
            anchors.topMargin: 72
            anchors.rightMargin: 14
            height: Math.min(640, parent.height - 86)
            bridge: root.bridge
        }

        // Non-blocking Safety Confirmation Modal Overlay in Full HUD Mode
        Rectangle {
            visible: root.confirmOpen
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: 96
            width: Math.min(520, parent.width * 0.45)
            implicitHeight: fullConfirmCol.implicitHeight + 24
            radius: 12
            color: Qt.rgba(surfaceColor.r, surfaceColor.g, surfaceColor.b, 0.97)
            border.color: accentSecondary
            border.width: 2

            ColumnLayout {
                id: fullConfirmCol
                anchors.fill: parent
                anchors.margins: 14
                spacing: 8
                Text {
                    text: "⚠ SAFETY GATE CONFIRMATION (" + root.confirmAction + ")"
                    color: accentSecondary
                    font.pixelSize: Math.round(12 * fontScale)
                    font.bold: true
                }
                Text {
                    text: root.confirmDesc
                    color: textColor
                    font.pixelSize: Math.round(12 * fontScale)
                    wrapMode: Text.Wrap
                    Layout.fillWidth: true
                }
                Text {
                    visible: root.confirmDetails.length > 0
                    text: root.confirmDetails
                    color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.75)
                    font.family: "Consolas"
                    font.pixelSize: 10
                    wrapMode: Text.Wrap
                    maximumLineCount: 4
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Button {
                        Layout.fillWidth: true; text: "Allow"; implicitHeight: 32
                        background: Rectangle { radius: 8; color: "#28A745" }
                        contentItem: Text { text: parent.text; color: "#FFFFFF"; font.bold: true; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        onClicked: bridge.resolveConfirmation(root.confirmReqId, true)
                    }
                    Button {
                        Layout.fillWidth: true; text: "Deny"; implicitHeight: 32
                        background: Rectangle { radius: 8; color: "#D9383A" }
                        contentItem: Text { text: parent.text; color: "#FFFFFF"; font.bold: true; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        onClicked: bridge.resolveConfirmation(root.confirmReqId, false)
                    }
                }
            }
        }
    }
        }
    }

    // =========================================================================
    // MODE B: COMPACT FLOATING ORB OR DOCKED PILL OVERLAY
    // =========================================================================
    Loader {
        active: !isFullHud && !isHologram
        visible: !isFullHud && !isHologram
        anchors.fill: parent
        sourceComponent: Component {
    Item {
        anchors.fill: parent

        RowLayout {
            anchors.left: parent.left
            anchors.top: parent.top
            spacing: 14

            ColumnLayout {
                Layout.alignment: Qt.AlignTop
                spacing: 8

                Item {
                    visible: layoutMode === "floating_orb"
                    Layout.alignment: Qt.AlignHCenter
                    width: orbSize
                    height: orbSize

                    ShaderEffect {
                        anchors.fill: parent
                        fragmentShader: "shaders/orb.frag.qsb"
                        property real uTime: root.shaderTime
                        property real uLevel: bridge.level
                        property real uStateId: root.stateToId(bridge.state)
                        property real uGlow: root.glowIntensity
                        property real uRingSpeed: root.ringSpeed
                        property real uCoreStyle: root.coreStyleId(theme.core_style || "cognitive_arc")
                        property color uPrimaryColor: root.accentPrimary
                        property color uSecondaryColor: root.accentSecondary

                        Behavior on uLevel { NumberAnimation { duration: 45; easing.type: Easing.OutQuad } }
                        Behavior on uStateId { NumberAnimation { duration: 220; easing.type: Easing.InOutQuad } }
                    }

                    Text {
                        anchors.centerIn: parent
                        text: root.coreTitle
                        color: textColor
                        font.pixelSize: Math.round(14 * fontScale)
                        font.bold: true
                        font.letterSpacing: 2.2
                    }

                    MouseArea {
                        anchors.fill: parent
                        acceptedButtons: Qt.LeftButton | Qt.RightButton
                        property point pressPos: Qt.point(0, 0)
                        property bool dragged: false
                        onPressed: function(m) { pressPos = Qt.point(m.x, m.y); dragged = false }
                        onPositionChanged: function(m) {
                            if (pressed && (m.buttons & Qt.LeftButton)) {
                                var dx = m.x - pressPos.x; var dy = m.y - pressPos.y
                                if (Math.abs(dx) > 3 || Math.abs(dy) > 3) { dragged = true; root.x += dx; root.y += dy }
                            }
                        }
                        onClicked: function(m) {
                            if (m.button === Qt.RightButton) bridge.setSettingsOpen(!bridge.settingsOpen)
                            else if (!dragged) root.commandBarExpanded = !root.commandBarExpanded
                        }
                    }

                    Rectangle {
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 6
                        height: 22
                        width: miniStateLbl.implicitWidth + 20
                        radius: 11
                        color: Qt.rgba(surfaceColor.r, surfaceColor.g, surfaceColor.b, 0.85)
                        border.color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.55)
                        Text {
                            id: miniStateLbl
                            anchors.centerIn: parent
                            text: bridge.state.toUpperCase()
                            color: textColor
                            font.pixelSize: Math.round(10 * fontScale)
                            font.bold: true
                            font.letterSpacing: 1.4
                        }
                    }

                    // Expand back to Full-Screen OS button
                    Button {
                        anchors.top: parent.top; anchors.left: parent.left; anchors.margins: 6
                        width: 28; height: 28
                        background: Rectangle { radius: 14; color: Qt.rgba(surfaceColor.r, surfaceColor.g, surfaceColor.b, 0.78); border.color: Qt.rgba(1, 1, 1, 0.18) }
                        contentItem: Text { text: "⛶"; color: textColor; font.pixelSize: 12; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        onClicked: bridge.updateThemeProperty("layout_mode", "full_hud")
                    }

                    Button {
                        anchors.top: parent.top; anchors.right: parent.right; anchors.margins: 6
                        width: 28; height: 28
                        background: Rectangle { radius: 14; color: Qt.rgba(surfaceColor.r, surfaceColor.g, surfaceColor.b, 0.78); border.color: Qt.rgba(1, 1, 1, 0.18) }
                        contentItem: Text { text: "⚙"; color: textColor; font.pixelSize: 13; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        onClicked: bridge.setSettingsOpen(!bridge.settingsOpen)
                    }
                }

                // Docked Pill
                Rectangle {
                    visible: layoutMode === "docked_pill"
                    width: 420; height: 76; radius: 38
                    color: Qt.rgba(surfaceColor.r, surfaceColor.g, surfaceColor.b, bgOpacity)
                    border.color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.5)
                    MouseArea {
                        anchors.fill: parent
                        property point pressPos: Qt.point(0, 0)
                        onPressed: function(m) { pressPos = Qt.point(m.x, m.y) }
                        onPositionChanged: function(m) { if (pressed) { root.x += m.x - pressPos.x; root.y += m.y - pressPos.y } }
                    }
                    RowLayout {
                        anchors.fill: parent; anchors.margins: 8; spacing: 10
                        ShaderEffect {
                            width: 60; height: 60
                            fragmentShader: "shaders/orb.frag.qsb"
                            property real uTime: root.shaderTime
                            property real uLevel: bridge.level
                            property real uStateId: root.stateToId(bridge.state)
                            property real uGlow: root.glowIntensity
                            property real uRingSpeed: root.ringSpeed
                            property real uCoreStyle: root.coreStyleId(theme.core_style || "cognitive_arc")
                            property color uPrimaryColor: root.accentPrimary
                            property color uSecondaryColor: root.accentSecondary
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 2
                            Text { text: root.coreTitle + " • " + bridge.state.toUpperCase(); color: accentSecondary; font.pixelSize: 10; font.bold: true }
                            Text { Layout.fillWidth: true; text: bridge.replyText; color: textColor; font.pixelSize: 11; elide: Text.ElideRight; maximumLineCount: 2; wrapMode: Text.Wrap }
                        }
                        Button {
                            width: 30; height: 30
                            background: Rectangle { radius: 15; color: Qt.rgba(1, 1, 1, 0.08) }
                            contentItem: Text { text: "⛶"; color: textColor; font.pixelSize: 12; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            onClicked: bridge.updateThemeProperty("layout_mode", "full_hud")
                        }
                        Button {
                            width: 30; height: 30
                            background: Rectangle { radius: 15; color: Qt.rgba(1, 1, 1, 0.08) }
                            contentItem: Text { text: "⚙"; color: textColor; font.pixelSize: 13; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            onClicked: bridge.setSettingsOpen(!bridge.settingsOpen)
                        }
                    }
                }

                // Compact Command Bar
                Rectangle {
                    visible: root.commandBarExpanded || layoutMode === "docked_pill"
                    Layout.alignment: Qt.AlignHCenter
                    width: layoutMode === "docked_pill" ? 420 : Math.max(310, orbSize + 24)
                    implicitHeight: compactCmdCol.implicitHeight + 20
                    radius: 14
                    color: Qt.rgba(surfaceColor.r, surfaceColor.g, surfaceColor.b, bgOpacity)
                    border.color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.38)

                    ColumnLayout {
                        id: compactCmdCol
                        anchors.fill: parent; anchors.margins: 10; spacing: 8
                        Text {
                            visible: layoutMode !== "docked_pill" && bridge.transcript.length > 0
                            Layout.fillWidth: true; text: "You: " + bridge.transcript
                            color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.68); font.pixelSize: 11; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
                        }
                        Text {
                            visible: layoutMode !== "docked_pill" && bridge.replyText.length > 0
                            Layout.fillWidth: true; text: bridge.replyText
                            color: textColor; font.pixelSize: 12; wrapMode: Text.Wrap; maximumLineCount: 4; elide: Text.ElideRight
                        }
                        RowLayout {
                            Layout.fillWidth: true; spacing: 6
                            TextField {
                                id: compactInput
                                Layout.fillWidth: true
                                placeholderText: bridge.micAvailable ? "Say 'Hey Ultron', tap 🎙, or type..." : "Ask Ultron anything..."
                                placeholderTextColor: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.4)
                                color: textColor; font.pixelSize: 12
                                background: Rectangle { radius: 10; color: Qt.rgba(1, 1, 1, 0.06); border.color: compactInput.activeFocus ? accentPrimary : Qt.rgba(1, 1, 1, 0.14) }
                                onAccepted: { if (text.trim().length > 0) { bridge.submitCommand(text); text = "" } }
                            }
                            Button {
                                visible: bridge.micAvailable; text: "🎙"; implicitWidth: 32; implicitHeight: 32
                                background: Rectangle { radius: 10; color: bridge.state === "listening" ? accentPrimary : Qt.rgba(1, 1, 1, 0.08) }
                                contentItem: Text { text: parent.text; color: "#FFFFFF"; font.pixelSize: 13; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                onClicked: bridge.triggerListen()
                            }
                            Button {
                                visible: bridge.state === "speaking"
                                text: "■"
                                implicitWidth: 32; implicitHeight: 32
                                background: Rectangle { radius: 10; color: accentSecondary }
                                contentItem: Text { text: parent.text; color: "#1A0B04"; font.pixelSize: 13; font.bold: true; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                onClicked: bridge.stopSpeaking()
                            }
                            Button {
                                text: "Send"; implicitHeight: 32; leftPadding: 12; rightPadding: 12
                                background: Rectangle { radius: 10; color: accentPrimary }
                                contentItem: Text { text: parent.text; color: "#040B14"; font.pixelSize: 11; font.bold: true; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                onClicked: { if (compactInput.text.trim().length > 0) { bridge.submitCommand(compactInput.text); compactInput.text = "" } }
                            }
                        }
                    }
                }

                // Compact Confirmation Card
                Rectangle {
                    visible: root.confirmOpen
                    Layout.alignment: Qt.AlignHCenter
                    width: layoutMode === "docked_pill" ? 420 : Math.max(310, orbSize + 24)
                    implicitHeight: compactConfirmCol.implicitHeight + 20
                    radius: 14
                    color: Qt.rgba(surfaceColor.r, surfaceColor.g, surfaceColor.b, 0.96)
                    border.color: accentSecondary; border.width: 1.5
                    ColumnLayout {
                        id: compactConfirmCol
                        anchors.fill: parent; anchors.margins: 10; spacing: 6
                        Text { text: "⚠ CONFIRMATION (" + root.confirmAction + ")"; color: accentSecondary; font.pixelSize: 11; font.bold: true }
                        Text { text: root.confirmDesc; color: textColor; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            Button {
                                Layout.fillWidth: true; text: "Allow"; implicitHeight: 28
                                background: Rectangle { radius: 8; color: "#28A745" }
                                contentItem: Text { text: parent.text; color: "#FFFFFF"; font.bold: true; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                onClicked: bridge.resolveConfirmation(root.confirmReqId, true)
                            }
                            Button {
                                Layout.fillWidth: true; text: "Deny"; implicitHeight: 28
                                background: Rectangle { radius: 8; color: "#D9383A" }
                                contentItem: Text { text: parent.text; color: "#FFFFFF"; font.bold: true; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                onClicked: bridge.resolveConfirmation(root.confirmReqId, false)
                            }
                        }
                    }
                }
            }

            SettingsDrawer {
                Layout.alignment: Qt.AlignTop
                bridge: root.bridge
            }
        }
    }
        }
    }
}
