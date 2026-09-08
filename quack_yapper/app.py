import signal
import sys

import qtawesome as qta

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from quack_yapper.config import load as load_config
from quack_yapper.desktop.hotkey import HotkeyBridge, HotkeyListener
from quack_yapper.desktop.microphone_menu import MicrophoneMenu
from quack_yapper.desktop.status_window import StatusWindow


def _make_tray_icon(state: str = "idle") -> QIcon:
    icon = {
        "listening": "fa5s.microphone",
        "preparing": "fa5s.hourglass-half",
        "finalizing": "fa5s.hourglass-half",
        "inserting": "fa5s.arrow-right",
        "error": "fa5s.exclamation-triangle",
    }.get(state, "fa5s.microphone-slash")
    return qta.icon(icon, color="white", scale_factor=0.9)


def main() -> None:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    config = load_config()
    overlay = StatusWindow(config)

    bridge = HotkeyBridge()
    bridge.triggered.connect(overlay.on_hotkey)

    listener = HotkeyListener(config.hotkeys.toggle_recording, bridge)
    listener.start()

    tray = QSystemTrayIcon(_make_tray_icon(), app)
    tray.setToolTip("Quack Yapper")
    overlay.status_changed.connect(lambda state: tray.setIcon(_make_tray_icon(state)))

    tray_menu = QMenu()
    show_action = tray_menu.addAction("Start/Stop Dictation")
    show_action.triggered.connect(overlay.show_window)
    microphone_menu = MicrophoneMenu(config, overlay.is_busy, tray_menu)
    microphone_menu.selection_failed.connect(
        lambda message: tray.showMessage("Quack Yapper", message, QSystemTrayIcon.MessageIcon.Warning, 4000)
    )
    tray_menu.addMenu(microphone_menu)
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
    app.aboutToQuit.connect(listener.stop)
    app.aboutToQuit.connect(overlay.shutdown)

    signal.signal(signal.SIGINT, lambda *_: app.quit())
    _sigint_timer = QTimer()
    _sigint_timer.start(200)
    _sigint_timer.timeout.connect(lambda: None)

    sys.exit(app.exec())
