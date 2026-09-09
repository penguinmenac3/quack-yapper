from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from quack_yapper.config import Config
from quack_yapper.desktop.agent_model_menu import AgentModelMenu


class AgentModelMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_lists_models_and_quack_norris_default(self) -> None:
        config = Config()
        config.agent.model = "a/model"
        menu = AgentModelMenu(config, lambda: False)

        menu._on_models_loaded("default/model", ["a/model", "default/model"])

        actions = {action.text(): action for action in menu.actions() if action.isCheckable()}
        self.assertIn("Quack Norris default (default/model)", actions)
        self.assertTrue(actions["a/model"].isChecked())

    def test_disables_switching_while_busy(self) -> None:
        menu = AgentModelMenu(Config(), lambda: True)

        menu._on_models_loaded("default/model", ["a/model"])

        self.assertTrue(all(not action.isEnabled() for action in menu.actions() if action.isCheckable()))

    @patch("quack_yapper.desktop.agent_model_menu.ModelDiscoveryWorker")
    def test_shows_only_loading_until_discovery_completes(self, discovery) -> None:
        menu = AgentModelMenu(Config(), lambda: False)

        menu.begin_refresh()

        self.assertEqual([action.text() for action in menu.actions()], ["(loading...)"])
        discovery.return_value.start.assert_called_once_with()

    def test_adds_dynamically_discovered_models(self) -> None:
        menu = AgentModelMenu(Config(), lambda: False)

        menu._on_models_loaded("default/model", ["default/model", "ollama/qwen3:14b"])

        labels = {action.text() for action in menu.actions()}
        self.assertIn("ollama/qwen3:14b", labels)

    @patch("quack_yapper.desktop.agent_model_menu.save_agent_config")
    def test_persists_model_before_updating_live_config(self, save_config) -> None:
        config = Config()
        menu = AgentModelMenu(config, lambda: False)

        menu._select("nexus/claude-haiku-4.5")

        self.assertEqual(save_config.call_args.args[0].model, "nexus/claude-haiku-4.5")
        self.assertEqual(config.agent.model, "nexus/claude-haiku-4.5")

    @patch("quack_yapper.desktop.agent_model_menu.save_agent_config", side_effect=PermissionError)
    def test_reports_save_failure_without_changing_live_config(self, _save_config) -> None:
        config = Config()
        menu = AgentModelMenu(config, lambda: False)
        failures = []
        menu.selection_failed.connect(failures.append)

        with self.assertLogs("quack_yapper.desktop.agent_model_menu", level="WARNING"):
            menu._select("a/model")

        self.assertEqual(config.agent.model, "")
        self.assertEqual(len(failures), 1)


if __name__ == "__main__":
    unittest.main()
