"""Keyboard/mouse isolation, using no real HID, microphone or user config."""
import copy
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from core.config import DEFAULT_CONFIG, load_config
from core.input_modules import MouseRuntime
from ui.backend import Backend
from ui.keyboard_shortcuts import (
    KeyboardService, KeyboardSettingsDialog, ScreenshotKeysAdapter, keyboard_config,
)
from ui.screenshot_preferences import ScreenshotPreferences, preferences
from tests.config_sandbox import config_sandbox


class Registrar:
    def __init__(self):
        self.bindings, self.blocked = {}, set()
        self.closed = False

    def apply(self, bindings):
        if any(key in self.blocked for keys in bindings.values() for key in keys):
            raise ValueError("occupied")
        self.bindings = copy.deepcopy(bindings)

    def close(self):
        self.bindings = {}
        self.closed = True


class FakeEngine:
    def __init__(self):
        self.enabled = True
        self.cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.starts = self.stops = self.reloads = 0
        self.device_connected = False
        self.hid_features_ready = False
        self.connected_device = None

    def start(self):
        self.starts += 1

    def stop(self):
        self.stops += 1

    def set_enabled(self, value):
        self.enabled = bool(value)

    def set_frontend_visible(self, visible):
        self.visible = visible

    def reload_mappings(self):
        self.reloads += 1

    def __getattr__(self, name):
        if name.startswith("set_"):
            return lambda callback: None
        raise AttributeError(name)


class InputModuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.sandbox = config_sandbox()
        self.previous = getattr(self.app, "_mouser_screenshot_preferences", None)
        self.store = ScreenshotPreferences()
        self.app._mouser_screenshot_preferences = self.store
        self.registrar = Registrar()
        self.saved, self.actions = [], []
        self.service = KeyboardService(
            {"enabled": False, "bindings": {}}, self.actions.append, self.saved.append,
            lambda: self.store, registrar=self.registrar)
        self.runtime = None

    def tearDown(self):
        if self.service.dialog:
            self.service.dialog.reject()
        if self.runtime:
            self.runtime.stop()
        self.service.close()
        self.app.processEvents()
        self.app._mouser_screenshot_preferences = self.previous
        self.sandbox.close()

    def wait(self):
        until = time.monotonic() + 3
        while self.runtime.busy and time.monotonic() < until:
            QTest.qWait(5)
        self.assertFalse(self.runtime.busy)

    def backend(self, engine=None):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["check_for_updates"] = False
        with (
            patch("ui.backend.load_config", return_value=cfg),
            patch("ui.backend.supports_login_startup", return_value=False),
            patch.object(Backend, "_consumeUpdateResultMarker"),
            patch.object(Backend, "_cleanupStaleUpdatePreparation"),
        ):
            backend = Backend(engine)
        self.store.writer = backend.save_screenshot_interaction
        self.service.writer = backend.save_keyboard_shortcuts
        backend._keyboard_service = self.service
        self.store.hotkeys = ScreenshotKeysAdapter(self.service)
        return backend

    def test_new_install_is_unbound_and_mouse_defaults_unchanged(self):
        self.assertEqual(keyboard_config({}), {"enabled": False, "bindings": {}})
        backend = self.backend()
        self.assertTrue(backend.mouseEnhancementEnabled)
        self.assertFalse(backend.keyboardShortcutsEnabled)

    def test_legacy_screenshot_keys_migrate_enabled_without_writing(self):
        value = {"screenshot_interaction": {"global_keys": {"screenshot_region_clip": ["Ctrl+Alt+Q"]}}}
        result = keyboard_config(value)
        self.assertTrue(result["enabled"])
        self.assertEqual(result["bindings"], value["screenshot_interaction"]["global_keys"])
        self.assertNotIn("keyboard_shortcuts", value)

    def test_new_setting_takes_precedence_over_legacy_mirror(self):
        result = keyboard_config({
            "keyboard_shortcuts": {"enabled": False, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}},
            "screenshot_interaction": {"global_keys": {"screenshot_region_clip": ["Ctrl+Alt+Q"]}}})
        self.assertFalse(result["enabled"])
        self.assertEqual(list(result["bindings"]), ["speech_to_text"])

    def test_keyboard_only_never_constructs_engine(self):
        factory = Mock(side_effect=AssertionError("HID must not start"))
        self.runtime = MouseRuntime(factory, lambda _: None, enabled=False)
        self.runtime.start()
        self.app.processEvents()
        factory.assert_not_called()
        self.assertIsNone(self.runtime.engine)

    def test_both_actions_work_without_engine_or_connected_mouse(self):
        self.service.update({"enabled": True, "bindings": {
            "screenshot_region_clip": ["Ctrl+Alt+Q"], "speech_to_text": ["Ctrl+Alt+V"]}})
        self.service.dispatch("screenshot_region_clip")
        self.service.dispatch("speech_to_text")
        self.assertEqual(self.actions, ["screenshot_region_clip", "speech_to_text"])

    def test_disabled_keyboard_preserves_bindings_and_does_not_dispatch(self):
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        self.service.update({**self.service.value, "enabled": False})
        self.service.dispatch("speech_to_text")
        self.assertEqual(self.actions, [])
        self.assertEqual(self.registrar.bindings, {})
        self.assertEqual(self.service.value["bindings"]["speech_to_text"], ["Ctrl+Alt+V"])

    def test_mouse_lifetime_can_toggle_without_touching_keyboard(self):
        attached = []
        self.runtime = MouseRuntime(FakeEngine, attached.append, enabled=False)
        self.runtime.set_enabled(True)
        self.wait()
        original = self.runtime.engine
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        self.runtime.set_enabled(False)
        self.service.dispatch("speech_to_text")
        self.wait()
        self.assertEqual(original.stops, 1)
        self.assertEqual(self.actions, ["speech_to_text"])
        self.assertIsNone(attached[-1])
        self.runtime.set_enabled(True)
        self.wait()
        self.assertIsNot(self.runtime.engine, original)
        self.assertTrue(self.service.value["enabled"])

    def test_mouse_start_failure_does_not_stop_keyboard(self):
        class BadEngine(FakeEngine):
            def start(self):
                raise OSError("no device")
        self.runtime = MouseRuntime(BadEngine, lambda _: None)
        self.runtime.start()
        self.wait()
        self.assertEqual(self.runtime.state, "error")
        self.assertIsNone(self.runtime.engine)
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        self.service.dispatch("speech_to_text")
        self.assertEqual(self.actions, ["speech_to_text"])
        self.runtime.set_enabled(False)
        self.assertEqual(self.runtime.state, "off")

    def test_queued_stop_during_start_is_applied(self):
        self.runtime = MouseRuntime(FakeEngine, lambda _: None)
        self.runtime.start()
        self.runtime.request_enabled(False)
        self.wait()
        self.assertIsNone(self.runtime.engine)
        self.assertEqual(self.runtime.state, "off")

    def test_hotkey_conflict_keeps_previous_registration_and_config(self):
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        previous = copy.deepcopy(self.service.value)
        self.registrar.blocked.add("Ctrl+Alt+Q")
        with self.assertRaises(ValueError):
            self.service.update({"enabled": True, "bindings": {"screenshot_region_clip": ["Ctrl+Alt+Q"]}})
        self.assertEqual(self.service.value, previous)
        self.assertEqual(self.registrar.bindings, previous["bindings"])
        self.assertEqual(len(self.saved), 1)

    def test_save_failure_rolls_back_live_registration(self):
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        previous = copy.deepcopy(self.service.value)
        self.service.writer = Mock(side_effect=OSError("read-only"))
        with self.assertRaises(OSError):
            self.service.update({"enabled": True, "bindings": {"screenshot_region_clip": ["Ctrl+Alt+Q"]}})
        self.assertEqual(self.service.value, previous)
        self.assertEqual(self.registrar.bindings, previous["bindings"])

    def test_reject_duplicate_and_local_global_shadowing(self):
        for bindings in (
            {"speech_to_text": ["Ctrl+Alt+Q"], "screenshot_region_clip": ["Ctrl+Alt+Q"]},
            {"speech_to_text": ["Ctrl+C"]},
            {"speech_to_text": ["V"]},
        ):
            with self.assertRaises(ValueError):
                self.service.update({"enabled": True, "bindings": bindings})

    def test_keyboard_update_never_reloads_or_stops_mouse(self):
        mouse = FakeEngine()
        backend = self.backend(mouse)
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        self.assertEqual((mouse.reloads, mouse.starts, mouse.stops), (0, 0, 0))
        self.assertEqual(mouse.cfg["profiles"], DEFAULT_CONFIG["profiles"])
        self.assertEqual(mouse.cfg["settings"]["keyboard_shortcuts"], self.service.value)
        self.assertEqual(load_config()["settings"]["keyboard_shortcuts"], self.service.value)

    def test_legacy_entry_preserves_voice_binding_and_single_registrar(self):
        self.backend()
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        self.store.update({"global_keys": {"screenshot_region_clip": ["Ctrl+Alt+Q"]}})
        self.assertEqual(set(self.registrar.bindings), {"screenshot_region_clip", "speech_to_text"})
        self.assertEqual(load_config()["settings"]["keyboard_shortcuts"], self.service.value)

    def test_old_screenshot_settings_cannot_shadow_voice(self):
        self.backend()
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        with self.assertRaises(ValueError):
            self.store.update({"keys": {"pen": ["Ctrl+Alt+V"]}})
        self.assertEqual(self.store.keys("pen"), [])

    def test_backend_save_failure_restores_config_and_mouse_cache(self):
        mouse = FakeEngine()
        backend = self.backend(mouse)
        previous = copy.deepcopy(backend._cfg)
        with patch("ui.backend.save_config", side_effect=OSError("read-only")):
            with self.assertRaises(OSError):
                self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        self.assertEqual(backend._cfg, previous)
        self.assertNotIn("keyboard_shortcuts", mouse.cfg["settings"])

    def test_global_recording_suspends_without_disabling_mouse(self):
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        dialog = self.service.open("zh_CN")
        self.assertEqual(self.registrar.bindings, {})
        self.service.dispatch("speech_to_text")
        self.assertEqual(self.actions, [])
        dialog.reject()
        self.assertEqual(self.registrar.bindings, self.service.value["bindings"])
        self.assertEqual(len(self.saved), 1)

    def test_dialog_add_conflict_save_and_cancel(self):
        dialog = self.service.open("zh_CN")
        dialog.action.setCurrentIndex(dialog.action.findData("speech_to_text"))
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+Alt+V"))
        dialog.add_binding()
        self.assertEqual(dialog.list.count(), 1)
        dialog.action.setCurrentIndex(0)
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+Alt+V"))
        dialog.add_binding()
        self.assertIn("已绑定", dialog.error.text())
        dialog.save()
        self.assertEqual(self.service.value["bindings"]["speech_to_text"], ["Ctrl+Alt+V"])
        dialog = self.service.open("zh_CN")
        dialog.list.setCurrentRow(0)
        dialog.remove_binding()
        dialog.reject()
        self.assertEqual(self.service.value["bindings"]["speech_to_text"], ["Ctrl+Alt+V"])

    def test_stale_mouse_callbacks_after_off_cannot_change_config(self):
        backend = self.backend()
        self.runtime = MouseRuntime(FakeEngine, backend.attach_mouse_engine, enabled=False)
        backend.configure_input_modules(self.runtime, self.service)
        previous = copy.deepcopy(backend._cfg)
        backend._handleDpiRead(12000)
        backend._handleConnectionChange(True)
        backend._handleBatteryChange(99, True)
        backend._handleProfileSwitch("wrong")
        self.assertEqual(backend._cfg, previous)
        self.assertFalse(backend.mouseConnected)
        self.assertEqual(backend.batteryLevel, -1)

    def test_import_replaces_all_keyboard_bindings_not_just_capture(self):
        backend = self.backend()
        self.runtime = MouseRuntime(FakeEngine, backend.attach_mouse_engine, enabled=False)
        backend.configure_input_modules(self.runtime, self.service)
        cfg = copy.deepcopy(backend._cfg)
        cfg["settings"]["mouse_enhancement_enabled"] = False
        cfg["settings"]["keyboard_shortcuts"] = {
            "enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}}
        backend._sync_after_user_config_import(cfg)
        self.assertEqual(self.registrar.bindings, cfg["settings"]["keyboard_shortcuts"]["bindings"])
        self.assertIsNone(self.runtime.engine)

    def test_pending_native_callback_is_ignored_after_disable(self):
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        self.service.update({**self.service.value, "enabled": False})
        self.service.dispatch("speech_to_text")
        self.assertEqual(self.actions, [])

    def test_closing_app_during_recording_cannot_reregister(self):
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        dialog = self.service.open("zh_CN")
        self.service.close()
        dialog.reject()
        self.service.dispatch("speech_to_text")
        self.assertEqual(self.registrar.bindings, {})
        self.assertEqual(self.actions, [])

    def test_disabled_corrupt_import_can_always_be_disabled(self):
        self.service.value = {"enabled": True, "bindings": {"speech_to_text": ["V"]}}
        self.service.update({**self.service.value, "enabled": False})
        self.assertFalse(self.service.value["enabled"])

    def test_module_switches_persist_without_deleting_mouse_profiles(self):
        backend = self.backend()
        backend._cfg["settings"]["mouse_enhancement_enabled"] = False
        self.runtime = MouseRuntime(FakeEngine, backend.attach_mouse_engine, enabled=False)
        backend.configure_input_modules(self.runtime, self.service)
        previous = copy.deepcopy(backend._cfg["profiles"])
        backend.setMouseEnhancementEnabled(True)
        self.wait()
        mouse = self.runtime.engine
        self.service.update({"enabled": True, "bindings": {"speech_to_text": ["Ctrl+Alt+V"]}})
        self.assertEqual((mouse.starts, mouse.stops, mouse.reloads), (1, 0, 0))
        backend.setMouseEnhancementEnabled(False)
        self.wait()
        saved = load_config()
        self.assertFalse(saved["settings"]["mouse_enhancement_enabled"])
        self.assertTrue(saved["settings"]["keyboard_shortcuts"]["enabled"])
        self.assertEqual(saved["profiles"], previous)
        self.assertEqual(mouse.stops, 1)


if __name__ == "__main__":
    unittest.main()
