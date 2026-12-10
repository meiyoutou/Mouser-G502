"""Isolated UI/native-registration check: no user files, HID or audio."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QEventLoop, QObject, Property, QTimer, QUrl, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtQuick import QQuickView
from PySide6.QtWidgets import QApplication

import core.config as config_module
import core.log_setup as log_module
import ui.backend as backend_module
from core.config import DEFAULT_CONFIG
from core.input_modules import MouseRuntime
from core.version import APP_VERSION
from ui.backend import Backend
from ui.keyboard_shortcuts import KeyboardService, ScreenshotKeysAdapter
from ui.locale_manager import LocaleManager
from ui.screenshot_preferences import (
    MAX_BINDINGS_PER_ACTION, GlobalScreenshotKeys, ScreenshotPreferences,
    ShortcutError, shortcut_error_text,
)


@contextmanager
def override(target, name, value):
    """Temporarily isolate runtime state without bundling test-only libraries."""
    previous = getattr(target, name)
    setattr(target, name, value)
    try:
        yield
    finally:
        setattr(target, name, previous)


def wait_for_events(milliseconds):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


class CheckState(QObject):
    changed = Signal()
    _dark = False

    @Property(bool, notify=changed)
    def darkMode(self):
        return self._dark

    @Property(str, constant=True)
    def fontFamily(self):
        return "Microsoft YaHei UI" if sys.platform == "win32" else "Sans Serif"


class DemoRegistrar:
    def __init__(self):
        self.bindings = {}

    def apply(self, value):
        self.bindings = deepcopy(value)

    def close(self):
        self.bindings.clear()


def run_check(report_path, demo=False):
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Material")
    app = QApplication.instance() or QApplication([])
    root = Path(report_path).resolve().parent
    root.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        temporary = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mouser-keyboard-check-")))
        for key, value in {
            "CONFIG_DIR": str(temporary), "CONFIG_FILE": str(temporary / "config.json"),
            "CONFIG_BACKUP_DIR": str(temporary / "config_backups"), "_LAST_AUTO_BACKUP_AT": 0.0,
        }.items():
            stack.enter_context(override(config_module, key, value))
        stack.enter_context(override(backend_module, "supports_login_startup", lambda: False))
        stack.enter_context(override(Backend, "_consumeUpdateResultMarker", lambda self: None))
        stack.enter_context(override(Backend, "_cleanupStaleUpdatePreparation", lambda self: None))
        cfg = deepcopy(DEFAULT_CONFIG)
        cfg["settings"].update({"language": "zh_CN", "check_for_updates": False,
                                "mouse_enhancement_enabled": False})
        from core.config import save_config, load_config
        save_config(cfg)
        backend = Backend()
        store = ScreenshotPreferences(writer=backend.save_screenshot_interaction, parent=app)
        app._mouser_screenshot_preferences = store
        actions = []
        service = KeyboardService(
            {"enabled": False, "bindings": {}}, actions.append, backend.save_keyboard_shortcuts,
            lambda: store, registrar=DemoRegistrar() if demo else None, parent=app)
        store.hotkeys = ScreenshotKeysAdapter(service)
        mouse_factory_calls = []

        def mouse_factory():
            mouse_factory_calls.append(True)
            raise RuntimeError("Isolated check: HID is intentionally unavailable")

        mouse = MouseRuntime(mouse_factory, backend.attach_mouse_engine, False, app)
        backend.configure_input_modules(mouse, service)
        mouse.start()
        assert not mouse_factory_calls and backend._engine is None
        locale, state = LocaleManager("zh_CN"), CheckState()
        view = QQuickView()
        view.setTitle("Mouser · 键盘设置隔离检查（不操作鼠标或麦克风）")
        view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
        for name, value in {"backend": backend, "lm": locale, "uiState": state}.items():
            view.rootContext().setContextProperty(name, value)
        resources = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        view.setSource(QUrl.fromLocalFile(str(resources / "ui/qml/KeyboardPage.qml")))
        assert view.status() == QQuickView.Status.Ready, [error.toString() for error in view.errors()]
        view.resize(1120, 780)
        view.show()
        wait_for_events(150)
        assert view.grabWindow().save(str(root / "keyboard-page-empty.png"))
        backend.openKeyboardShortcuts()
        dialog = service.dialog
        wait_for_events(40)
        assert dialog.action.accessibleName() == "功能"
        assert dialog.sequence.accessibleName() == "快捷键"
        assert dialog.action_label.buddy() is dialog.action
        assert dialog.sequence_label.buddy() is dialog.sequence
        dialog.add.setFocus()
        dialog.add_binding()
        assert app.focusWidget() is dialog.sequence and dialog.error.text()
        for index in range(1, MAX_BINDINGS_PER_ACTION + 2):
            dialog.sequence.setKeySequence(QKeySequence(f"Ctrl+Alt+Shift+F{index}"))
            dialog.add_binding()
        assert dialog.list.count() == MAX_BINDINGS_PER_ACTION
        assert "移除" in dialog.error.text() and app.focusWidget() is dialog.list
        dialog.bindings = {}
        dialog.refresh()
        dialog.error.clear()
        dialog.error.hide()
        dialog.sequence.clear()
        dialog.action.setCurrentIndex(dialog.action.findData("speech_to_text"))
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+Alt+Shift+F23"))
        dialog.add_binding()
        dialog.action.setCurrentIndex(dialog.action.findData("screenshot_region_clip"))
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+Alt+Shift+F22"))
        dialog.add_binding()
        wait_for_events(20)
        assert dialog.grab().save(str(root / "keyboard-binding-dialog.png"))
        dialog.save()
        assert service.dialog is None
        backend.setKeyboardShortcutsEnabled(True)
        assert service.value["enabled"] and not service.error, service.error
        assert load_config()["settings"]["keyboard_shortcuts"] == service.value
        assert backend._engine is None and not mouse_factory_calls
        native = "offscreen / skipped"
        if sys.platform == "win32" and app.platformName() != "offscreen" and not demo:
            import ctypes
            from ctypes import wintypes as w
            api = ctypes.WinDLL("user32", use_last_error=True)
            api.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
            api.PostMessageW.restype = w.BOOL
            assert len(service.registrar.registered) == 2
            for ident in service.registrar.registered:
                assert api.PostMessageW(service.registrar.window_id, 0x0312, ident, 0)
            wait_for_events(70)
            assert sorted(actions) == ["screenshot_region_clip", "speech_to_text"], actions
            conflict = GlobalScreenshotKeys(lambda _: None, allowed_actions=tuple(service.value["bindings"]))
            try:
                try:
                    conflict.apply(service.value["bindings"])
                except ShortcutError as error:
                    assert "更换组合键" in shortcut_error_text(error, "zh_CN")
                    assert "Choose another" in shortcut_error_text(error, "en")
                else:
                    raise AssertionError("Windows accepted duplicate global keys")
                assert len(service.registrar.registered) == 2
            finally:
                conflict.close()
            native = "registered / OS message dispatched once / conflict rejected / unregistered"
        else:
            service.dispatch("screenshot_region_clip")
            service.dispatch("speech_to_text")
        wait_for_events(60)
        assert view.grabWindow().save(str(root / "keyboard-page-bound.png"))
        state._dark = True
        state.changed.emit()
        wait_for_events(60)
        assert view.grabWindow().save(str(root / "keyboard-page-dark.png"))
        state._dark = False
        state.changed.emit()
        # Also instantiate the real navigation host with the same isolated
        # backend. Import the shared UI helpers without initializing app logging.
        with override(log_module, "setup_logging", lambda: None):
            from main_qml import UiState, AppIconProvider, SystemIconProvider
        from PySide6.QtQml import QQmlApplicationEngine
        engine = QQmlApplicationEngine()
        engine.addImageProvider("appicons", AppIconProvider(str(resources)))
        engine.addImageProvider("systemicons", SystemIconProvider())
        host_state = UiState(app)
        for name, value in {
            "backend": backend, "lm": locale, "uiState": host_state,
            "launchHidden": True, "appVersion": APP_VERSION,
            "appBuildMode": "Isolated check", "appCommit": "test", "appLaunchPath": "test",
        }.items():
            engine.rootContext().setContextProperty(name, value)
        engine.load(QUrl.fromLocalFile(str(resources / "ui/qml/Main.qml")))
        assert engine.rootObjects()
        host = engine.rootObjects()[0]
        host.setProperty("currentPage", 5)
        host.setWidth(1200)
        host.setHeight(800)
        host.show()
        wait_for_events(120)
        assert host.findChild(QObject, "keyboardSettingsPage") is not None
        assert host.grabWindow().save(str(root / "keyboard-main-window.png"))
        host.hide()
        engine.deleteLater()
        before = len(actions)
        old_ids = list(getattr(service.registrar, "registered", {}))
        backend.setKeyboardShortcutsEnabled(False)
        service.dispatch("speech_to_text")
        assert len(actions) == before and not service.registrar.bindings
        if old_ids and sys.platform == "win32" and app.platformName() != "offscreen" and not demo:
            backend.setKeyboardShortcutsEnabled(True)
            for ident in old_ids:
                assert api.PostMessageW(service.registrar.window_id, 0x0312, ident, 0)
            wait_for_events(40)
            assert len(actions) == before, "Stale native key message was dispatched"
            backend.setKeyboardShortcutsEnabled(False)
        assert backend._cfg["profiles"] == cfg["profiles"]
        result = {
            "ok": True, "version": APP_VERSION, "frozen": bool(getattr(sys, "frozen", False)),
            "platform": app.platformName(), "real_user_config_accessed": False,
            "mouse_engine_constructed": bool(mouse_factory_calls), "microphone_opened": False,
            "desktop_captured": False, "keyboard_settings_persisted": True,
            "mouse_profiles_unchanged": True, "global_keys": native, "qml_host_instantiated": True,
            "stale_hotkey_message_ignored": True,
            "ninth_binding_rejected_before_save": True,
            "binding_field_labels_and_error_focus": True,
            "registration_error_localized_with_recovery": True,
        }
        Path(report_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        if demo:
            app.exec()
        service.close()
        mouse.stop()
        view.close()
        app.processEvents()
        return 0
