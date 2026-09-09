from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QMenu

from quack_yapper.agents.quack_norris import QuackNorrisConversationAgent
from quack_yapper.config import AgentConfig, Config, save_agent_config

logger = logging.getLogger(__name__)


class ModelDiscoveryWorker(QThread):
    models_loaded = Signal(object, object)
    discovery_failed = Signal()

    def run(self) -> None:
        try:
            default_model, models = asyncio.run(
                QuackNorrisConversationAgent.discover_model_options()
            )
            self.models_loaded.emit(default_model, models)
        except Exception:
            logger.warning("Dynamic foreground model discovery failed")
            self.discovery_failed.emit()


class AgentModelMenu(QMenu):
    selection_failed = Signal(str)

    def __init__(self, config: Config, is_busy: Callable[[], bool], parent=None) -> None:
        super().__init__("Foreground model", parent)
        self._config = config
        self._is_busy = is_busy
        self._group: QActionGroup | None = None
        self._submenus: list[QMenu] = []
        self._default_model: str | None = None
        self._models: list[str] = []
        self._loading = False
        self._load_failed = False
        self._discovery: ModelDiscoveryWorker | None = None
        self.aboutToShow.connect(self._render)

    def begin_refresh(self) -> None:
        if self._is_busy() or (self._discovery is not None and self._discovery.isRunning()):
            return
        self._loading = True
        self._load_failed = False
        self._render()
        discovery = ModelDiscoveryWorker(self)
        discovery.models_loaded.connect(self._on_models_loaded)
        discovery.discovery_failed.connect(self._on_discovery_failed)
        discovery.finished.connect(self._on_discovery_finished)
        self._discovery = discovery
        discovery.start()

    def _render(self) -> None:
        self.clear()
        self._submenus = []
        if self._group is not None:
            self._group.deleteLater()
        self._group = QActionGroup(self)
        self._group.setExclusive(True)
        if self._loading:
            loading = self.addAction("(loading...)")
            loading.setEnabled(False)
            return
        if not self._models and self._default_model is None:
            label = "Model discovery failed" if self._load_failed else "Open tray menu to load models"
            unavailable = self.addAction(label)
            unavailable.setEnabled(False)
            return
        enabled = not self._is_busy()
        default_label = (
            f"Quack Norris default ({self._default_model})"
            if self._default_model
            else "Quack Norris default"
        )
        self._add_model(self, default_label, "", enabled)
        providers: dict[str, list[tuple[str, str]]] = {}
        for model in self._models:
            provider, separator, name = model.partition("/")
            if not separator:
                provider, name = "Other", model
            providers.setdefault(provider, []).append((name, model))
        for provider in sorted(providers, key=str.casefold):
            label = provider.replace("_", " ").replace("-", " ").title()
            submenu = self.addMenu(label)
            self._submenus.append(submenu)
            submenu.setEnabled(enabled)
            for name, model in sorted(providers[provider], key=lambda item: item[0].casefold()):
                self._add_model(submenu, name, model, enabled)
        preferred = self._config.agent.model
        if preferred and preferred not in self._models:
            self.addSeparator()
            unavailable = self.addAction(f"Unavailable: {preferred}")
            unavailable.setEnabled(False)

    def _on_models_loaded(self, default_model: str | None, models: list[str]) -> None:
        self._default_model = default_model
        self._models = models
        self._loading = False
        self._render()

    def _on_discovery_failed(self) -> None:
        self._loading = False
        self._load_failed = True
        self._render()

    def _on_discovery_finished(self) -> None:
        discovery = self._discovery
        self._discovery = None
        if discovery is not None:
            discovery.deleteLater()

    def shutdown(self) -> None:
        if self._discovery is not None and self._discovery.isRunning():
            self._discovery.wait()

    def _add_model(self, menu: QMenu, label: str, model: str, enabled: bool) -> None:
        action = menu.addAction(label)
        action.setCheckable(True)
        action.setChecked(self._config.agent.model == model)
        action.setEnabled(enabled)
        self._group.addAction(action)
        action.triggered.connect(lambda checked, value=model: self._select(value) if checked else None)

    def _select(self, model: str) -> None:
        agent = AgentConfig(model=model)
        try:
            save_agent_config(agent)
        except OSError:
            logger.warning("Saving foreground model failed")
            self.selection_failed.emit("Could not save foreground model; the config file may be in use.")
            return
        self._config.agent = agent
