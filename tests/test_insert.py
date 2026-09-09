from __future__ import annotations

import unittest
from unittest.mock import patch

from quack_yapper.desktop.insert import insert_text


class InsertTextTests(unittest.TestCase):
    @patch("quack_yapper.desktop.insert._paste")
    @patch("quack_yapper.desktop.insert.QApplication.clipboard")
    def test_pastes_text_immediately_at_active_cursor(self, clipboard, paste) -> None:
        insert_text("hello")

        clipboard.return_value.setText.assert_called_once_with("hello")
        paste.assert_called_once_with()

    @patch("quack_yapper.desktop.insert._paste")
    @patch("quack_yapper.desktop.insert.QApplication.clipboard")
    def test_ignores_empty_text(self, clipboard, paste) -> None:
        insert_text("")

        clipboard.assert_not_called()
        paste.assert_not_called()


if __name__ == "__main__":
    unittest.main()
