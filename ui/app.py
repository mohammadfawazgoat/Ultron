"""PySide6 + QML application bootstrap and system tray controller for Ultron."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap, QRadialGradient
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from core.paths import get_bundle_dir
from ui.bridge import AudioBridge


def _build_tray_icon() -> QIcon:
    """Load assets/ultron.ico if present, otherwise paint a crisp crimson orb icon."""
    ico_path = get_bundle_dir() / "assets" / "ultron.ico"
    if ico_path.exists():
        icon = QIcon(str(ico_path))
        if not icon.isNull():
            return icon

    pix = QPixmap(64, 64)
    pix.fill(QColor(0, 0, 0, 0))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QRadialGradient(32, 32, 28)
    grad.setColorAt(0.0, QColor("#E6F4FF"))
    grad.setColorAt(0.45, QColor("#00D4FF"))
    grad.setColorAt(1.0, QColor(4, 11, 20, 0))
    painter.setBrush(grad)
    painter.setPen(QColor("#00D4FF"))
    painter.drawEllipse(6, 6, 52, 52)
    painter.end()
    return QIcon(pix)


def launch_hud(
    bridge: AudioBridge,
    demo_mode: bool = False,
    on_ready: Callable[[], None] | None = None,
    on_cleanup: Callable[[], None] | None = None,
    auto_close_ms: int | None = None,
) -> int:
    """Create the Qt application, load Orb.qml + SettingsDrawer.qml, and run the event loop."""
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("Ultron")
    app.setQuitOnLastWindowClosed(False)
    QQuickStyle.setStyle("Basic")
    bridge.start_timers()

    engine = QQmlApplicationEngine()
    qml_dir = get_bundle_dir() / "ui"
    orb_qml = qml_dir / "Orb.qml"
    engine.setInitialProperties({"bridge": bridge})
    engine.load(QUrl.fromLocalFile(str(orb_qml)))

    roots = engine.rootObjects()
    if not roots:
        raise RuntimeError(f"Failed to load QML HUD from {orb_qml}")
    window = roots[0]

    # System tray menu
    tray = QSystemTrayIcon(_build_tray_icon(), parent=app)
    tray.setToolTip("Ultron AI Assistant")
    menu = QMenu()

    toggle_action = QAction("Show / Hide Orb", menu)
    stop_action = QAction("Stop Speaking", menu)
    settings_action = QAction("Settings", menu)
    quit_action = QAction("Quit", menu)

    def _toggle_orb() -> None:
        visible = bool(window.property("visible"))
        window.setProperty("visible", not visible)

    def _open_settings() -> None:
        window.setProperty("visible", True)
        bridge.setSettingsOpen(True)

    def _quit() -> None:
        bridge.shutdown()
        if on_cleanup is not None:
            on_cleanup()
        tray.hide()
        app.quit()

    toggle_action.triggered.connect(_toggle_orb)
    stop_action.triggered.connect(bridge.stopSpeaking)
    settings_action.triggered.connect(_open_settings)
    quit_action.triggered.connect(_quit)

    menu.addAction(toggle_action)
    menu.addAction(stop_action)
    menu.addAction(settings_action)
    menu.addSeparator()
    menu.addAction(quit_action)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: _toggle_orb()
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick
        else None
    )
    tray.show()

    bridge.set_quit_handler(_quit)

    # Optional --ui-demo state/level simulator
    demo_timer: QTimer | None = None
    if demo_mode:
        phases = [
            ("idle", "Ultron standby. Breathing softly..."),
            ("listening", "Listening to microphone input..."),
            ("thinking", "Reasoning and orchestrating tools..."),
            ("speaking", "Speaking response with synchronized waveform amplitude."),
        ]
        tick = {"step": 0}

        def _advance_demo() -> None:
            t = tick["step"] * 0.05
            phase_idx = int(t // 3.5) % len(phases)
            state_name, msg = phases[phase_idx]
            bridge.set_state(state_name)
            if state_name == "idle":
                lvl = 0.08 + 0.06 * math.sin(t * 2.0)
            elif state_name == "listening":
                lvl = 0.25 + 0.35 * abs(math.sin(t * 4.2))
                bridge.set_transcript("Hey Ultron, what is my CPU usage?")
            elif state_name == "thinking":
                lvl = 0.4 + 0.25 * math.sin(t * 8.0)
            else:
                syllable = abs(math.sin(t * 9.5)) * (0.55 + 0.45 * abs(math.cos(t * 3.1)))
                lvl = min(1.0, syllable)
            bridge.set_level(lvl)
            bridge.set_reply_text(msg)
            tick["step"] += 1

        demo_timer = QTimer(app)
        demo_timer.timeout.connect(_advance_demo)
        demo_timer.start(50)

    if auto_close_ms is not None and auto_close_ms > 0:
        QTimer.singleShot(auto_close_ms, _quit)

    if on_ready is not None:
        QTimer.singleShot(100, on_ready)

    exit_code = app.exec()
    if demo_timer is not None:
        demo_timer.stop()
    return int(exit_code)
