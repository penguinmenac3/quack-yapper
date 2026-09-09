import signal
import sys

import qtawesome as qta

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from quack_yapper.config import load as load_config
from quack_yapper.desktop.agent_model_menu import AgentModelMenu
from quack_yapper.desktop.hotkey import HotkeyBridge, HotkeyListener
from quack_yapper.desktop.microphone_menu import MicrophoneMenu
from quack_yapper.desktop.status_window import StatusWindow
from quack_yapper.desktop.voice_menu import VoiceMenu


def _make_tray_icon(state: str = "idle") -> QIcon:
    icon = {
        "listening": "fa5s.microphone",
        "call_listening": "fa5s.headset",
        "thinking": "fa5s.robot",
        "speaking": "fa5s.robot",
        "call_ending": "fa5s.phone-slash",
        "preparing": "fa5s.hourglass-half",
        "finalizing": "fa5s.hourglass-half",
        "error": "fa5s.exclamation-triangle",
    }.get(state, "fa5s.microphone-slash")
    return qta.icon(icon, color="white", scale_factor=0.9)


def main() -> None:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    config = load_config()
    overlay = StatusWindow(config)

    dictation_bridge = HotkeyBridge()
    dictation_bridge.triggered.connect(overlay.on_hotkey)
    call_bridge = HotkeyBridge()
    call_bridge.triggered.connect(overlay.on_call_hotkey)

    dictation_listener = HotkeyListener(config.hotkeys.toggle_recording, dictation_bridge)
    call_listener = HotkeyListener(config.hotkeys.toggle_call, call_bridge)
    dictation_listener.start()
    call_listener.start()

    tray = QSystemTrayIcon(_make_tray_icon(), app)
    tray.setToolTip("Quack Yapper")
    overlay.status_changed.connect(lambda state: tray.setIcon(_make_tray_icon(state)))

    tray_menu = QMenu()
    dictation_action = tray_menu.addAction("Start/Stop Dictation")
    dictation_action.triggered.connect(overlay.show_window)
    call_action = tray_menu.addAction("Start/Stop Call")
    call_action.triggered.connect(overlay.toggle_call)
    microphone_menu = MicrophoneMenu(config, overlay.is_busy, tray_menu)
    microphone_menu.selection_failed.connect(
        lambda message: tray.showMessage("Quack Yapper", message, QSystemTrayIcon.MessageIcon.Warning, 4000)
    )
    tray_menu.addMenu(microphone_menu)
    agent_model_menu = AgentModelMenu(config, overlay.is_busy, tray_menu)
    agent_model_menu.selection_failed.connect(
        lambda message: tray.showMessage("Quack Yapper", message, QSystemTrayIcon.MessageIcon.Warning, 4000)
    )
    tray_menu.addMenu(agent_model_menu)
    tray_menu.aboutToShow.connect(agent_model_menu.begin_refresh)
    voice_menu = VoiceMenu(config, overlay.is_busy, tray_menu)
    voice_menu.selection_failed.connect(
        lambda message: tray.showMessage("Quack Yapper", message, QSystemTrayIcon.MessageIcon.Warning, 4000)
    )
    voice_menu.voice_selected.connect(overlay.preload_voice)
    tray_menu.addMenu(voice_menu)
    tray_menu.aboutToShow.connect(voice_menu.begin_refresh)
    tray_menu.addSeparator()
    exit_action = tray_menu.addAction("Exit")
    exit_action.triggered.connect(app.quit)
    tray.setContextMenu(tray_menu)

    tray.activated.connect(
        lambda reason: overlay.show_window()
        if reason == QSystemTrayIcon.ActivationReason.Trigger
        else None
    )
    tray.show()
    app.aboutToQuit.connect(dictation_listener.stop)
    app.aboutToQuit.connect(call_listener.stop)
    app.aboutToQuit.connect(agent_model_menu.shutdown)
    app.aboutToQuit.connect(voice_menu.shutdown)
    app.aboutToQuit.connect(overlay.shutdown)

    signal.signal(signal.SIGINT, lambda *_: app.quit())
    _sigint_timer = QTimer()
    _sigint_timer.start(200)
    _sigint_timer.timeout.connect(lambda: None)

    sys.exit(app.exec())
