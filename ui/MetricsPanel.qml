import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: leftCol
    required property var bridge
    required property var theme

    readonly property color accentPrimary: theme.accent_primary || "#00D4FF"
    readonly property color accentSecondary: theme.accent_secondary || "#FF9E2C"
    readonly property color panelColor: theme.panel_color || "#081726"
    readonly property color textColor: theme.text_color || "#E6F4FF"
    readonly property real bgOpacity: theme.background_opacity !== undefined ? theme.background_opacity : 0.92
    readonly property int panelRadius: theme.panel_radius !== undefined ? theme.panel_radius : 8
    readonly property real fontScale: theme.font_scale !== undefined ? theme.font_scale : 1.0
    readonly property var tel: bridge.telemetry

    spacing: 10

    component TelemetryBar: ColumnLayout {
        property string label: ""
        property string valueText: ""
        property real percent: 0
        property color barColor: accentPrimary

        Layout.fillWidth: true
        spacing: 3

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: label
                color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.85)
                font.pixelSize: Math.round(10 * fontScale)
                Layout.fillWidth: true
            }
            Text {
                text: valueText
                color: barColor
                font.pixelSize: Math.round(10 * fontScale)
                font.bold: true
            }
        }

        Rectangle {
            Layout.fillWidth: true
            height: 6
            radius: 3
            color: Qt.rgba(1, 1, 1, 0.08)
            Rectangle {
                height: parent.height
                width: parent.width * Math.max(0.02, Math.min(1.0, percent / 100.0))
                radius: 3
                color: barColor
                Behavior on width { NumberAnimation { duration: 300; easing.type: Easing.OutCubic } }
            }
        }
    }

    // 1. SYSTEM METRICS
    HudPanel {
        visible: theme.show_metrics !== false
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredHeight: 220
        title: "SYSTEM METRICS"
        accentColor: accentPrimary
        secondaryColor: accentSecondary
        panelColor: panelColor
        textColor: textColor
        bgOpacity: bgOpacity
        panelRadius: panelRadius
        fontScale: fontScale
        onCloseRequested: bridge.updateThemeProperty("show_metrics", false)

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: "CPU Activity"
                color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.85)
                font.pixelSize: Math.round(10 * fontScale)
                Layout.fillWidth: true
            }
            Text {
                text: Number(tel.cpuPercent || 0).toFixed(1) + "%"
                color: accentPrimary
                font.pixelSize: Math.round(11 * fontScale)
                font.bold: true
            }
        }

        // Live CPU Sparkline Canvas
        Rectangle {
            Layout.fillWidth: true
            height: 46
            radius: 4
            color: Qt.rgba(0, 0, 0, 0.28)
            border.color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.2)

            Canvas {
                id: cpuSpark
                anchors.fill: parent
                anchors.margins: 4
                property var history: tel.cpuHistory || []
                onHistoryChanged: requestPaint()
                onPaint: {
                    var ctx = getContext("2d")
                    ctx.clearRect(0, 0, width, height)
                    var pts = history
                    if (!pts || pts.length < 2) return
                    var step = width / (pts.length - 1)
                    ctx.beginPath()
                    for (var i = 0; i < pts.length; i++) {
                        var x = i * step
                        var y = height - (Math.min(100, Math.max(0, pts[i])) / 100.0) * (height - 4) - 2
                        if (i === 0) ctx.moveTo(x, y)
                        else ctx.lineTo(x, y)
                    }
                    ctx.strokeStyle = accentPrimary
                    ctx.lineWidth = 1.6
                    ctx.stroke()

                    ctx.lineTo(width, height)
                    ctx.lineTo(0, height)
                    ctx.closePath()
                    ctx.fillStyle = Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.16)
                    ctx.fill()
                }
            }
        }

        TelemetryBar {
            label: "RAM Allocation (" + Number(tel.ramUsedGb || 0).toFixed(1) + " / " + Number(tel.ramTotalGb || 0).toFixed(1) + " GB)"
            valueText: Number(tel.ramPercent || 0).toFixed(1) + "%"
            percent: Number(tel.ramPercent || 0)
            barColor: accentPrimary
        }

        TelemetryBar {
            label: "GPU (" + (tel.gpuName || "System GPU") + ")"
            valueText: "ACTIVE"
            percent: Math.min(100, Number(tel.cpuPercent || 0) * 0.75 + 12)
            barColor: accentSecondary
        }

        TelemetryBar {
            label: "Primary Disk (" + Number(tel.diskFreeGb || 0).toFixed(0) + " GB free)"
            valueText: Number(tel.diskPercent || 0).toFixed(1) + "%"
            percent: Number(tel.diskPercent || 0)
            barColor: accentPrimary
        }
    }

    // 2. ENVIRONMENT & PROCESSES
    HudPanel {
        visible: theme.show_sensors !== false
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredHeight: 195
        title: "ENVIRONMENT & TELEMETRY"
        accentColor: accentPrimary
        secondaryColor: accentSecondary
        panelColor: panelColor
        textColor: textColor
        bgOpacity: bgOpacity
        panelRadius: panelRadius
        fontScale: fontScale
        onCloseRequested: bridge.updateThemeProperty("show_sensors", false)

        TelemetryBar {
            label: "Battery Power " + (tel.batteryPlugged ? "(AC Connected)" : "(On Battery)")
            valueText: Math.round(Number(tel.batteryPercent || 100)) + "%"
            percent: Number(tel.batteryPercent || 100)
            barColor: Number(tel.batteryPercent || 100) < 25 ? accentSecondary : "#38D996"
        }

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: "Net Down / Up"
                color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.78)
                font.pixelSize: Math.round(10 * fontScale)
                Layout.fillWidth: true
            }
            Text {
                text: Number(tel.netDownKbps || 0).toFixed(0) + " / " + Number(tel.netUpKbps || 0).toFixed(0) + " KB/s"
                color: accentPrimary
                font.pixelSize: Math.round(10 * fontScale)
                font.bold: true
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: "Active Processes"
                color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.78)
                font.pixelSize: Math.round(10 * fontScale)
                Layout.fillWidth: true
            }
            Text {
                text: String(tel.processCount || 0) + " tasks"
                color: accentSecondary
                font.pixelSize: Math.round(10 * fontScale)
                font.bold: true
            }
        }

        Repeater {
            model: 4
            delegate: RowLayout {
                readonly property var procItem: (tel.topProcesses && index < tel.topProcesses.length) ? tel.topProcesses[index] : null
                visible: procItem !== null
                Layout.fillWidth: true
                Text {
                    text: procItem ? ("• " + procItem.name) : ""
                    color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.76)
                    font.pixelSize: Math.round(10 * fontScale)
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }
                Text {
                    text: procItem ? (Math.round(procItem.memory_mb) + " MB") : ""
                    color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.9)
                    font.pixelSize: Math.round(10 * fontScale)
                }
            }
        }
    }

    // 3. VOICE & COGNITIVE HUD
    HudPanel {
        visible: theme.show_voice_hud !== false
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredHeight: 165
        title: "VOICE & COGNITIVE HUD"
        accentColor: accentPrimary
        secondaryColor: accentSecondary
        panelColor: panelColor
        textColor: textColor
        bgOpacity: bgOpacity
        panelRadius: panelRadius
        fontScale: fontScale
        onCloseRequested: bridge.updateThemeProperty("show_voice_hud", false)

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: "Real-Time Voice Frequency"
                color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.8)
                font.pixelSize: Math.round(10 * fontScale)
                Layout.fillWidth: true
            }
            Text {
                text: bridge.state.toUpperCase()
                color: bridge.state === "speaking" ? accentSecondary : accentPrimary
                font.pixelSize: Math.round(10 * fontScale)
                font.bold: true
            }
        }

        // Live 16-bar Voice Spectrum (constant model=16, zero object churn)
        Rectangle {
            Layout.fillWidth: true
            height: 44
            radius: 4
            color: Qt.rgba(0, 0, 0, 0.28)
            border.color: Qt.rgba(accentPrimary.r, accentPrimary.g, accentPrimary.b, 0.2)

            Row {
                anchors.fill: parent
                anchors.margins: 5
                spacing: 4
                Repeater {
                    model: 16
                    delegate: Item {
                        readonly property real amp: Math.max(0.08, Math.min(1.0, (0.08 + bridge.level * 0.95) * (0.4 + 0.6 * Math.abs(Math.sin(bridge.spectrumPhase * 1.15 + index * 0.6)))))
                        width: (parent.width - 15 * 4) / 16
                        height: parent.height
                        Rectangle {
                            anchors.bottom: parent.bottom
                            width: parent.width
                            height: Math.max(3, parent.height * amp)
                            radius: 1.5
                            color: bridge.state === "speaking" ? accentSecondary : accentPrimary
                            opacity: 0.55 + 0.45 * amp
                            Behavior on height { NumberAnimation { duration: 85 } }
                        }
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: "STT Engine: faster-whisper (int8)"
                color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.72)
                font.pixelSize: Math.round(10 * fontScale)
                Layout.fillWidth: true
            }
            Text {
                text: bridge.micAvailable ? (bridge.alwaysListen ? "DIRECT" : "WAKE") : "TEXT"
                color: "#38D996"
                font.pixelSize: Math.round(10 * fontScale)
                font.bold: true
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: "LLM Core: " + bridge.geminiModel
                color: Qt.rgba(textColor.r, textColor.g, textColor.b, 0.72)
                font.pixelSize: Math.round(10 * fontScale)
                Layout.fillWidth: true
                elide: Text.ElideRight
            }
            Text {
                text: bridge.hasApiKey ? "LINKED" : "NO KEY"
                color: bridge.hasApiKey ? accentPrimary : accentSecondary
                font.pixelSize: Math.round(10 * fontScale)
                font.bold: true
            }
        }
    }
}
