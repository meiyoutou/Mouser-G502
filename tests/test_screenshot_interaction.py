"""Interaction regressions using synthetic images; never real user config."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QFocusEvent, QImage, QKeyEvent, QKeySequence
from PySide6.QtWidgets import QApplication, QLineEdit
from PySide6.QtTest import QTest

from ui.locale_manager import LocaleManager
from ui.screenshot_common import SCREENSHOT_REGION_CLIP
from ui.screenshot_editor import Annotation, ScreenshotDocument, ScreenshotEditor, ScreenshotPin
from ui.screenshot_interaction import estimate_font_size, tool_cursor
from ui.screenshot_preferences import (
    COMMANDS, GLOBAL_ACTIONS, ScreenshotPreferences, ScreenshotPreferencesDialog,
    command_for_event, native_key,
)
from ui.screenshot_session import ScreenshotSession
from ui.screenshot_toolbar import CaptureToolbar
from ui.screenshot_overlay import RegionSelectionOverlay, IntRect
from tests.test_screenshot_session import capture


class InteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.previous = getattr(self.app, "_mouser_screenshot_preferences", None)
        self.store = ScreenshotPreferences()
        self.app._mouser_screenshot_preferences = self.store

    def tearDown(self):
        for widget in list(self.app.topLevelWidgets()):
            widget.close()
        self.app.processEvents()
        self.app._mouser_screenshot_preferences = self.previous

    def image(self):
        image = QImage(800, 400, QImage.Format.Format_RGB32)
        image.fill(QColor("#c5d5e5"))
        return image

    def editor(self):
        return ScreenshotEditor(self.image(), SCREENSHOT_REGION_CLIP, locale=LocaleManager("zh_CN"))

    def session(self):
        session = ScreenshotSession(capture(), SCREENSHOT_REGION_CLIP, locale=LocaleManager("zh_CN"))
        session._start, session._current = QPoint(20, 20), QPoint(300, 240)
        return session

    def key(self, key, mods=Qt.KeyboardModifier.NoModifier):
        return QKeyEvent(QEvent.Type.KeyPress, key, mods)

    def test_new_functions_unbound_legacy_retained(self):
        for key in ("pen", "text", "rect", "save_as"):
            self.assertEqual(self.store.keys(key), [])
        self.assertIn("Ctrl+C", self.store.keys("copy"))
        self.assertEqual(self.store.value.get("global_keys", {}), {})

    def test_shortcut_clear_replace_and_label(self):
        self.store.update({"keys": {"pen": ["Ctrl+Alt+B"], "copy": []}})
        toolbar = CaptureToolbar()
        self.assertIn("Ctrl+Alt+B", toolbar.actions["pen"].toolTip())
        self.assertNotIn("Ctrl+C", toolbar.actions["copy"].toolTip())
        self.assertEqual(command_for_event(self.key(Qt.Key.Key_B, Qt.ControlModifier | Qt.AltModifier)), "pen")
        self.assertIsNone(command_for_event(self.key(Qt.Key.Key_C, Qt.ControlModifier)))

    def test_local_shortcut_switches_tools_but_not_while_typing(self):
        self.store.update({"keys": {"pen": ["B"]}})
        editor = self.editor()
        editor.show()
        editor.canvas.setFocus()
        self.app.processEvents()
        self.assertTrue(editor.toolbar.handle_key(self.key(Qt.Key.Key_B)))
        self.assertEqual(editor.canvas.tool, "pen")
        editor._add_text(QPointF(30, 30))
        editor._text_box.setFocus()
        self.app.processEvents()
        self.assertFalse(editor.toolbar.handle_key(self.key(Qt.Key.Key_B)))

    def test_native_selection_does_not_intercept_keys(self):
        toolbar = CaptureToolbar()
        toolbar.native_selection = True
        self.assertFalse(toolbar.handle_key(self.key(Qt.Key.Key_C, Qt.ControlModifier)))
        self.assertFalse(toolbar.handle_key(self.key(Qt.Key.Key_Return)))

    def test_preferences_persist_and_reload_without_losing_other_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"prefs.json"
            def writer(value):
                path.write_text(json.dumps(value), encoding="utf-8")
            store = ScreenshotPreferences({"font_size": 19}, writer)
            store.update({"keys": {"pen": ["B"]}, "toolbar": ["text", "pen", "save"]})
            reloaded = ScreenshotPreferences(json.loads(path.read_text(encoding="utf-8")))
            self.assertEqual(reloaded.keys("pen"), ["B"])
            self.assertEqual(reloaded.value["font_size"], 19)
            self.assertEqual(reloaded.value["toolbar"], ["text", "pen", "save"])

    def test_failed_save_keeps_previous_preferences(self):
        def writer(value):
            raise OSError("read-only")
        store = ScreenshotPreferences({"font_size": 20}, writer)
        with self.assertRaises(OSError):
            store.update({"font_size": 40})
        self.assertEqual(store.value, {"font_size": 20})

    def test_dialog_conflict_and_no_silent_overwrite(self):
        dialog = ScreenshotPreferencesDialog(self.store, LocaleManager("zh_CN"))
        dialog.command.setCurrentIndex(dialog.command.findData("pen"))
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+C"))
        dialog.bind_key()
        self.assertIn("已绑定", dialog.error.text())
        self.assertEqual(dialog.keys["pen"], [])
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+Alt+B"))
        dialog.bind_key()
        dialog.save()
        self.assertEqual(self.store.keys("pen"), ["Ctrl+Alt+B"])

    def test_shortcut_placeholder_and_language_change_keep_unsaved_bindings(self):
        locale = LocaleManager("zh_CN")
        dialog = ScreenshotPreferencesDialog(self.store, locale)
        dialog.show()
        dialog.command.setCurrentIndex(dialog.command.findData("pen"))
        dialog.sequence.setKeySequence(QKeySequence("B"))
        dialog.bind_key()
        self.app.processEvents()
        self.assertIn("组合键", dialog.sequence.findChild(QLineEdit).placeholderText())
        locale.setLanguage("en")
        self.app.processEvents()
        self.assertEqual(dialog.windowTitle(), "Screenshot interaction · Toolbar / Keyboard")
        self.assertEqual(dialog.keys["pen"], ["B"])

    def test_select_pointer_double_click_reopens_text_with_parameters(self):
        editor = self.editor()
        editor.document.add(Annotation("text", ((40, 30),), text="再次编辑", font_size=25))
        editor.show()
        self.app.processEvents()
        editor.toolbar.select_tool("select")
        point = QPoint(round(50*editor.canvas.scale), round(40*editor.canvas.scale))
        QTest.mouseDClick(editor.canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        self.assertIsNotNone(editor._text_box)
        self.assertEqual(editor._text_box.toPlainText(), "再次编辑")
        self.assertEqual(editor.canvas.tool, "text")
        self.assertFalse(editor.toolbar.spins["font"].isHidden())
        self.assertEqual(editor.toolbar.spins["font"].value(), 25)

    def test_selected_window_click_keeps_snap_candidate_after_press(self):
        overlay = RegionSelectionOverlay(IntRect(0, 0, 400, 300),
            confirm_on_release=True, window_rects=(QRect(20, 20, 180, 160),))
        overlay.show()
        self.app.processEvents()
        pane = overlay._panes[0]
        QTest.mouseClick(pane, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(70, 70))
        self.assertEqual(overlay._selection_global_rect(), QRect(20, 20, 180, 160))
        overlay.close()

    def test_selection_resize_cursor_is_visible_before_dragging(self):
        session = self.session()
        session._pointer = session._selection_global_rect().topLeft()
        session._refresh_cursors()
        self.assertEqual(session._panes[1].cursor().shape(), Qt.CursorShape.SizeFDiagCursor)

    def test_global_keys_require_modifier(self):
        for text in ("B", "Shift+B", "Escape", "Ctrl+Left"):
            with self.assertRaises(ValueError):
                native_key(text)
        self.assertEqual(native_key("Ctrl+Alt+B"), (0x4003, ord("B")))
        self.assertEqual(native_key("Ctrl+F8"), (0x4002, 0x77))

    def test_global_and_local_keys_cannot_shadow_each_other(self):
        dialog = ScreenshotPreferencesDialog(self.store, LocaleManager("zh_CN"))
        dialog.scope.setCurrentIndex(1)
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+C"))
        dialog.bind_key()
        self.assertIn("已绑定", dialog.error.text())
        self.assertFalse(dialog.global_keys)
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+Alt+B"))
        dialog.bind_key()
        self.assertEqual(dialog.global_keys["screenshot_region_clip"], ["Ctrl+Alt+B"])
        dialog.scope.setCurrentIndex(0)
        dialog.command.setCurrentIndex(dialog.command.findData("pen"))
        dialog.sequence.setKeySequence(QKeySequence("Ctrl+Alt+B"))
        dialog.bind_key()
        self.assertIn("已绑定", dialog.error.text())
        self.assertEqual(dialog.keys["pen"], [])

    def test_toolbar_reorder_hidden_tools_and_fixed_exits(self):
        toolbar = CaptureToolbar(scroll_enabled=True, zoom_enabled=True)
        self.store.update({"toolbar": ["text", "redo", "save", "arrow"]})
        self.assertEqual(tuple(toolbar.buttons), ("text", "redo", "save", "arrow", "more", "cancel", "done"))
        self.assertNotIn(toolbar.actions["text"], toolbar.more.actions())
        self.assertIn(toolbar.actions["pen"], toolbar.more.actions())
        self.assertNotIn(toolbar.actions["save_as"], toolbar.more.actions())
        self.assertIn(toolbar.actions["save_as"], toolbar.save_menu.actions())
        self.assertIn(toolbar.actions["keyboard_shortcuts"], toolbar.more.actions())

    def test_save_remains_accessible_when_removed_from_bar(self):
        self.store.update({"toolbar": ["pen"]})
        toolbar = CaptureToolbar()
        self.assertIn(toolbar.actions["save"], toolbar.save_menu.actions())
        self.assertTrue(any(action.menu() is toolbar.save_menu for action in toolbar.more.actions()))

    def test_font_size_is_applied_live_in_editor_and_session(self):
        for owner in (self.editor(), self.session()):
            with self.subTest(owner=type(owner).__name__):
                if isinstance(owner, ScreenshotEditor):
                    owner._add_text(QPointF(50, 40))
                else:
                    owner._edit_text(owner._panes[1], QPoint(50, 40), QPointF(450, 40))
                box = owner._text_box
                box.setPlainText("调整字号后仍保留")
                owner.toolbar.spins["font"].setValue(43)
                self.assertIs(owner._text_box, box)
                self.assertEqual(box.edit_annotation.font_size, 43)
                self.assertAlmostEqual(box.font().pixelSize(), round(43*box.display_scale), delta=1)
                box.focusOutEvent(QFocusEvent(QEvent.Type.FocusOut))
                self.app.processEvents()
                self.assertFalse(box._ended)
                self.assertEqual(box.toPlainText(), "调整字号后仍保留")
                owner._set_option("color", "#22c55e")
                owner._commit_text()
                self.assertEqual(owner.document.annotations[-1].font_size, 43)
                self.assertEqual(owner.document.annotations[-1].color, "#22c55e")

    def test_reopening_unchanged_text_does_not_clear_redo(self):
        editor = self.editor()
        text = Annotation("text", ((40, 30),), text="原有文字", font_size=20)
        editor.document.add(text)
        editor.document.add(Annotation("arrow", ((80, 90), (200, 190))))
        editor.document.undo()
        editor._add_text(QPointF(43, 35))
        editor._commit_text()
        self.assertEqual(len(editor.document._redo), 1)
        editor._invoke("redo")
        self.assertEqual(len(editor.document.annotations), 2)

    def test_menu_redo_does_not_apply_pending_crop(self):
        editor = self.editor()
        annotation = Annotation("rect", ((30, 30), (100, 100)))
        editor.document.add(annotation)
        editor.document.undo()
        editor.canvas.selection = QRect(5, 5, 100, 100)
        editor._invoke("redo")
        self.assertEqual(editor.document.annotations, (annotation,))
        self.assertEqual(editor.document.crop, editor.document.base.rect())

    def test_text_undo_redo_does_not_touch_image_history(self):
        editor = self.editor()
        editor._add_text(QPointF(30, 30))
        box = editor._text_box
        box.insertPlainText("abc")
        editor._invoke("undo")
        self.assertEqual(box.toPlainText(), "")
        editor._invoke("redo")
        self.assertEqual(box.toPlainText(), "abc")
        self.assertEqual(editor.document.annotations, ())
        self.assertIs(editor._text_box, box)

    def test_cursors_have_precise_hotspot_and_distinct_geometry(self):
        self.assertEqual(tool_cursor("text").shape(), Qt.CursorShape.IBeamCursor)
        self.assertEqual(tool_cursor("select").shape(), Qt.CursorShape.ArrowCursor)
        self.assertEqual(tool_cursor("hand").shape(), Qt.CursorShape.OpenHandCursor)
        for density in (1, 1.25, 2):
            for tool in ("pen", "arrow", "rect", "ellipse", "mosaic"):
                cursor = tool_cursor(tool, density)
                self.assertEqual(cursor.hotSpot(), QPoint(7, 7))
                self.assertFalse(cursor.pixmap().isNull())
        self.assertNotEqual(tool_cursor("pen").pixmap().toImage(),
                            tool_cursor("arrow").pixmap().toImage())

    def test_font_estimate_reuses_geometry_and_has_safe_fallback(self):
        class Layer:
            boxes = [QRect(20, 20, 15, 18), QRect(40, 20, 15, 18)]
        image = self.image()
        self.assertEqual(estimate_font_size(image, QPointF(30, 30), 28, Layer()), 21)
        self.assertEqual(estimate_font_size(image, QPointF(30, 30), 24), 24)

    def test_noop_history_replacement_does_not_erase_redo(self):
        doc = ScreenshotDocument(self.image())
        a = Annotation("text", ((20, 20),), text="same")
        doc.add(a)
        doc.add(Annotation("rect", ((20, 20), (50, 50))))
        doc.undo()
        doc.replace_annotation(0, a)
        self.assertTrue(doc.redo())

    def test_window_candidate_cycling_and_manual_selection_is_not_overwritten(self):
        class Candidate(QRect):
            def children_at(self, point):
                return (QRect(20, 20, 100, 80),)
        self.store.value.update({"child_windows": True})
        overlay = RegionSelectionOverlay(IntRect(0, 0, 400, 300),
            confirm_on_release=True, window_rects=(Candidate(0, 0, 400, 300),))
        overlay._pointer = QPoint(40, 40)
        overlay._update_hover()
        self.assertEqual(overlay._hover_rect, QRect(20, 20, 100, 80))
        overlay._cycle_hover(1)
        self.assertEqual(overlay._hover_rect, QRect(0, 0, 400, 300))
        overlay._start, overlay._current = QPoint(35, 35), QPoint(80, 90)
        overlay._update_hover()
        self.assertIsNone(overlay._hover_rect)
        self.assertEqual(overlay._selection_global_rect(), QRect(35, 35, 46, 56))
        overlay.close()

    def test_auto_window_can_be_disabled(self):
        self.store.value["auto_window"] = False
        overlay = RegionSelectionOverlay(IntRect(0, 0, 400, 300), window_rects=(QRect(0, 0, 400, 300),))
        overlay._pointer = QPoint(20, 20)
        overlay._update_hover()
        self.assertIsNone(overlay._hover_rect)
        overlay.close()

    def test_pin_has_only_six_menu_actions_zero_margins_and_taskbar(self):
        pin = ScreenshotPin(self.image(), LocaleManager("zh_CN"))
        pin.show()
        self.app.processEvents()
        self.assertEqual(pin.layout().contentsMargins().left(), 0)
        self.assertEqual(pin.layout().contentsMargins().bottom(), 0)
        self.assertEqual(pin.layout().count(), 1)
        self.assertEqual(len(pin.actions), 6)
        self.assertFalse(pin.context_menu.isVisible())
        self.assertEqual(pin.toolTip(), "")
        self.assertTrue(pin.windowFlags() & Qt.WindowType.Window)
        self.assertTrue(pin.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self.assertEqual(pin.windowType(), Qt.WindowType.Window)

    def test_pin_custom_shortcuts_copy_and_restore_fullscreen(self):
        class Clipboard:
            image = None
            def setImage(self, image):
                self.image = image
        clipboard = Clipboard()
        self.store.value["pin_keys"] = {"copy": ["C"], "fullscreen": ["F"], "cancel": ["Esc"]}
        pin = ScreenshotPin(self.image(), clipboard_factory=lambda: clipboard)
        pin.show()
        self.app.processEvents()
        original = pin.image.copy()
        pin.keyPressEvent(self.key(Qt.Key.Key_C))
        self.assertEqual(clipboard.image, original)
        pin.keyPressEvent(self.key(Qt.Key.Key_F))
        self.assertTrue(pin.isFullScreen())
        pin.keyPressEvent(self.key(Qt.Key.Key_Escape))
        self.assertFalse(pin.isFullScreen())
        self.assertEqual(pin.image, original)


if __name__ == "__main__":
    unittest.main()
