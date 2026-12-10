"""Reviewed UI regressions; temporary config, fake HID and no real hotkeys."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, QPointF, Property, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QAccessible, QKeySequence
from PySide6.QtQml import QJSEngine
from PySide6.QtQuick import QQuickItem, QQuickView
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from core.config import DEFAULT_CONFIG
from tests.config_sandbox import config_sandbox
from tests.test_input_modules import Registrar
from ui.backend import Backend
from ui.input_modules_check import CheckState
from ui.keyboard_shortcuts import KeyboardService, keyboard_config
from ui.locale_manager import LocaleManager
from ui.screenshot_preferences import (
    MAX_BINDINGS_PER_ACTION, ScreenshotPreferences, ScreenshotPreferencesDialog,
    ShortcutError, shortcut_error_text,
)

ROOT = Path(__file__).resolve().parents[1]


class PageBackend(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.keyboard, self.mouse, self.busy = False, True, False

    isWindows = Property(bool, lambda self: True, constant=True)
    keyboardDialogOpen = Property(bool, lambda self: False, constant=True)
    keyboardShortcutsEnabled = Property(bool, lambda self: self.keyboard, notify=changed)
    mouseEnhancementEnabled = Property(bool, lambda self: self.mouse, notify=changed)
    mouseModuleBusy = Property(bool, lambda self: self.busy, notify=changed)
    keyboardShortcutError = Property(str, lambda self: "", constant=True)
    mouseModuleStatus = Property(str, lambda self: "测试状态", constant=True)
    keyboardBindings = Property(list, lambda self: [
        {"action": "区域截图", "keys": "Ctrl+Alt+K"}], constant=True)

    @Slot(bool)
    def setKeyboardShortcutsEnabled(self, value):
        self.keyboard = value
        self.changed.emit()

    @Slot(bool)
    def setMouseEnhancementEnabled(self, value):
        self.mouse = value
        self.changed.emit()

    @Slot()
    def openKeyboardShortcuts(self):
        pass

    @Slot()
    def openScreenshotInteractionSettings(self):
        pass


class KeyboardAccessibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.sandbox = config_sandbox()
        self.saved = []
        self.store = ScreenshotPreferences(writer=self.saved.append)
        self.previous_store = getattr(self.app, "_mouser_screenshot_preferences", None)
        self.app._mouser_screenshot_preferences = self.store
        self.registrar = Registrar()
        self.service = KeyboardService(
            {"enabled": False, "bindings": {}}, lambda _: None, self.saved.append,
            lambda: self.store, registrar=self.registrar)
        self.dialog = None
        self.view = None

    def tearDown(self):
        if self.dialog:
            self.dialog.close()
        if self.service.dialog:
            self.service.dialog.reject()
        self.service.close()
        if self.view:
            self.view.close()
            self.view.deleteLater()
        self.app.processEvents()
        self.app._mouser_screenshot_preferences = self.previous_store
        self.sandbox.close()

    def open_dialog(self):
        self.dialog = self.service.open("zh_CN")
        self.app.processEvents()
        return self.dialog

    def nine_keys(self):
        return [f"Ctrl+Alt+F{i}" for i in range(1, MAX_BINDINGS_PER_ACTION + 2)]

    def test_ninth_binding_is_rejected_before_save_with_recovery_focus(self):
        dialog = self.open_dialog()
        action = dialog.action.currentData()
        for key in self.nine_keys():
            dialog.sequence.setKeySequence(QKeySequence(key))
            dialog.add_binding()
        self.assertEqual(dialog.list.count(), MAX_BINDINGS_PER_ACTION)
        self.assertIn("最多", dialog.error.text())
        self.assertIn("移除", dialog.error.text())
        self.assertIs(self.app.focusWidget(), dialog.list)
        self.assertEqual(dialog.sequence.keySequence().toString(), self.nine_keys()[-1])
        dialog.save()
        self.assertEqual(self.saved[-1]["bindings"][action], self.nine_keys()[:8])

    def test_service_rejects_oversized_update_without_writing_or_registering(self):
        previous = deepcopy(self.service.value)
        with self.assertRaises(ShortcutError):
            self.service.update({"enabled": True, "bindings": {"speech_to_text": self.nine_keys()}})
        self.assertEqual(self.service.value, previous)
        self.assertEqual(self.saved, [])
        self.assertEqual(self.registrar.bindings, {})

    def test_loading_oversized_data_preserves_it_for_explicit_correction(self):
        keys = self.nine_keys()
        value = keyboard_config({"keyboard_shortcuts": {
            "enabled": False, "bindings": {"speech_to_text": keys}}})
        self.assertEqual(value["bindings"]["speech_to_text"], keys)
        store = ScreenshotPreferences({"keys": {"pen": keys}})
        self.assertEqual(store.keys("pen"), keys)
        with self.assertRaises(ShortcutError):
            store.update({"keys": {"pen": keys}})
        self.assertEqual(store.keys("pen"), keys)

    def test_duplicate_at_limit_is_not_counted_as_a_ninth_binding(self):
        dialog = self.open_dialog()
        for key in [*self.nine_keys()[:8], self.nine_keys()[0]]:
            dialog.sequence.setKeySequence(QKeySequence(key))
            dialog.add_binding()
        self.assertEqual(dialog.list.count(), 8)
        self.assertFalse(dialog.error.text())

    def test_fields_have_visible_buddies_and_accessible_names(self):
        dialog = self.open_dialog()
        self.assertIs(dialog.action_label.buddy(), dialog.action)
        self.assertIs(dialog.sequence_label.buddy(), dialog.sequence)
        self.assertEqual(dialog.action.accessibleName(), "功能")
        self.assertEqual(dialog.sequence.accessibleName(), "快捷键")
        self.assertEqual(dialog.sequence.findChild(QLineEdit).accessibleName(), "快捷键")
        self.assertTrue(dialog.list.accessibleName())

    def test_invalid_key_focus_returns_to_input(self):
        dialog = self.open_dialog()
        dialog.add.setFocus()
        dialog.add_binding()
        self.assertIn("请使用", dialog.error.text())
        self.assertIs(self.app.focusWidget(), dialog.sequence)

    def test_conflict_error_focus_selects_the_failed_binding(self):
        dialog = self.open_dialog()
        dialog.action.setCurrentIndex(dialog.action.findData("speech_to_text"))
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+Alt+K"))
        dialog.add_binding()
        self.registrar.blocked.add("Ctrl+Alt+K")
        # A structured OS error identifies the field; no real registration.
        with patch.object(self.service, "update", side_effect=ShortcutError(
                "hotkey_unavailable", key="Ctrl+Alt+K", action="speech_to_text")):
            dialog.save()
        self.assertIn("更换组合键", dialog.error.text())
        self.assertIs(self.app.focusWidget(), dialog.sequence)
        self.assertEqual(dialog.action.currentData(), "speech_to_text")
        self.assertEqual(dialog.sequence.keySequence().toString(), "Ctrl+Alt+K")
        self.assertEqual(self.saved, [])

    def test_occupied_error_follows_all_three_languages(self):
        error = ShortcutError("hotkey_unavailable", key="Ctrl+Alt+K", action="speech_to_text")
        for language, phrase in (("en", "Choose another"), ("zh_CN", "更换组合键"), ("zh_TW", "更換組合鍵")):
            text = shortcut_error_text(error, language)
            self.assertIn("Ctrl+Alt+K", text)
            self.assertIn(phrase, text)
            self.assertNotIn("Windows hotkey unavailable /", text)

    def test_page_error_is_retranslated_instead_of_storing_display_text(self):
        cfg = deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["check_for_updates"] = False
        with (patch("ui.backend.load_config", return_value=cfg),
              patch("ui.backend.supports_login_startup", return_value=False),
              patch.object(Backend, "_consumeUpdateResultMarker"),
              patch.object(Backend, "_cleanupStaleUpdatePreparation")):
            backend = Backend()
        backend._keyboard_action_error = ShortcutError(
            "hotkey_unavailable", key="Ctrl+Alt+K", action="speech_to_text")
        for language, phrase in (("zh_CN", "更换组合键"), ("en", "Choose another"), ("zh_TW", "更換組合鍵")):
            backend._cfg["settings"]["language"] = language
            self.assertIn(phrase, backend.keyboardShortcutError)

    def test_imported_language_updates_future_registration_feedback(self):
        cfg = deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["check_for_updates"] = False
        with (patch("ui.backend.load_config", return_value=cfg),
              patch("ui.backend.supports_login_startup", return_value=False),
              patch.object(Backend, "_consumeUpdateResultMarker"),
              patch.object(Backend, "_cleanupStaleUpdatePreparation")):
            backend = Backend()
        backend._keyboard_service = self.service
        imported = deepcopy(cfg)
        imported["settings"]["language"] = "zh_TW"
        backend._sync_after_user_config_import(imported)
        self.assertEqual(self.service.language, "zh_TW")

    def test_screenshot_error_and_accessible_name_retranslate_together(self):
        def fail(_value):
            raise ShortcutError("hotkey_unavailable", key="Ctrl+Alt+K",
                                action="screenshot_region_clip")
        locale = LocaleManager("zh_CN")
        self.dialog = dialog = ScreenshotPreferencesDialog(
            ScreenshotPreferences(writer=fail), locale)
        dialog.save()
        self.assertIn("更换组合键", dialog.error.text())
        locale.setLanguage("en")
        self.assertIn("Choose another", dialog.error.text())
        self.assertEqual(dialog.error.accessibleName(), dialog.error.text())

    def test_toolbar_can_be_reordered_with_keyboard_buttons_and_saved(self):
        self.dialog = dialog = ScreenshotPreferencesDialog(self.store, LocaleManager("zh_CN"))
        dialog.show()
        self.app.processEvents()
        original = [dialog.bar.item(i).data(Qt.ItemDataRole.UserRole) for i in range(dialog.bar.count())]
        self.assertFalse(dialog.move_up.isEnabled())
        dialog.move_down.setFocus()
        QTest.keyClick(dialog.move_down, Qt.Key.Key_Space)
        self.assertEqual(dialog.bar.currentRow(), 1)
        self.assertEqual(dialog.bar.item(1).data(Qt.ItemDataRole.UserRole), original[0])
        dialog.move_up.setFocus()
        QTest.keyClick(dialog.move_up, Qt.Key.Key_Space)
        self.assertEqual(dialog.bar.currentRow(), 0)
        self.assertEqual(dialog.bar.item(0).data(Qt.ItemDataRole.UserRole), original[0])
        dialog.move_down.click()
        dialog.save()
        self.assertEqual(self.saved[-1]["toolbar"][:2], original[1::-1])

    def test_old_screenshot_binding_entry_has_same_limit_and_labels(self):
        self.dialog = dialog = ScreenshotPreferencesDialog(self.store, LocaleManager("zh_CN"))
        dialog.show()
        dialog.tabs.setCurrentIndex(1)
        dialog.command.setCurrentIndex(dialog.command.findData("pen"))
        self.app.processEvents()
        for key in self.nine_keys():
            dialog.sequence.setKeySequence(QKeySequence(key))
            dialog.bind_key()
        self.assertEqual(len(dialog.keys["pen"]), 8)
        self.assertIn("最多", dialog.error.text())
        self.assertIs(self.app.focusWidget(), dialog.key_list)
        self.assertIs(dialog.command_label.buddy(), dialog.command)
        self.assertTrue(dialog.sequence.accessibleName())

    def make_view(self):
        self.page_backend = PageBackend()
        self.locale = LocaleManager("zh_CN")
        self.ui_state = CheckState()
        self.view = QQuickView()
        self.view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
        for key, value in {"backend": self.page_backend, "lm": self.locale, "uiState": self.ui_state}.items():
            self.view.rootContext().setContextProperty(key, value)
        self.view.setSource(QUrl.fromLocalFile(str(ROOT / "ui/qml/KeyboardPage.qml")))
        self.assertEqual(self.view.status(), QQuickView.Status.Ready)
        self.view.resize(1000, 780)
        self.view.show()
        QTest.qWait(30)
        return self.view

    def test_switches_have_accessible_names_and_clickable_titles(self):
        view = self.make_view()
        for name, title in (("keyboard", "全局键盘快捷键"), ("mouse", "鼠标增强")):
            item = view.rootObject().findChild(QQuickItem, name + "ModuleSwitch")
            interface = QAccessible.queryAccessibleInterface(item)
            self.assertIsNotNone(interface)
            self.assertEqual(interface.text(QAccessible.Text.Name), title)
            label = view.rootObject().findChild(QQuickItem, name + "ModuleLabel")
            point = label.mapToScene(QPointF(label.width() / 2, label.height() / 2)).toPoint()
            previous = getattr(self.page_backend, name)
            QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
            self.assertIs(getattr(self.page_backend, name), not previous)

    def test_disabled_mouse_title_does_not_change_module(self):
        view = self.make_view()
        self.page_backend.busy = True
        self.page_backend.changed.emit()
        self.app.processEvents()
        label = view.rootObject().findChild(QQuickItem, "mouseModuleLabel")
        point = label.mapToScene(QPointF(label.width() / 2, label.height() / 2)).toPoint()
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        self.assertTrue(self.page_backend.mouse)

    def test_shortcut_text_contrast_meets_normal_text_target(self):
        js = QJSEngine()
        source = (ROOT / "ui/qml/Theme.js").read_text(encoding="utf-8").replace(".pragma library", "")
        result = js.evaluate("(function() {" + source + "; return [palette(false), palette(true)];})()")
        self.assertFalse(result.isError(), result.toString())

        def luminance(color):
            rgb = [int(color[i:i+2], 16) / 255 for i in (1, 3, 5)]
            rgb = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
            return sum(c * weight for c, weight in zip(rgb, (.2126, .7152, .0722)))

        for theme in result.toVariant():
            a, b = sorted([luminance(theme["accentText"]), luminance(theme["bg"])])
            self.assertGreaterEqual((b + .05) / (a + .05), 4.5)


if __name__ == "__main__":
    unittest.main()
