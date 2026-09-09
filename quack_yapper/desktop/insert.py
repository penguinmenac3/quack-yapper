from __future__ import annotations

from PySide6.QtWidgets import QApplication


def _paste() -> None:
    from pynput.keyboard import Controller, Key

    keyboard = Controller()
    with keyboard.pressed(Key.ctrl):
        keyboard.press("v")
        keyboard.release("v")


def insert_text(text: str) -> None:
    if not text:
        return
    QApplication.clipboard().setText(text)
    _paste()
