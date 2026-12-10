"""Isolated native/frozen smoke test. Synthetic pixels and temporary config only."""
import json
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QImage, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QToolButton, QSizeGrip

from core.version import APP_VERSION
from ui.locale_manager import LocaleManager
from ui.screenshot_common import SCREENSHOT_FULL_CLIP
from ui.screenshot_editor import Annotation, ScreenshotEditor, ScreenshotPin
from ui.screenshot_editor_check import CheckClipboard, synthetic_image
from ui.screenshot_preferences import ScreenshotPreferences, ScreenshotPreferencesDialog, GlobalScreenshotKeys


def run_check(path):
    app = QApplication.instance() or QApplication([])
    root = Path(path).resolve().parent
    root.mkdir(parents=True, exist_ok=True)
    persisted = []
    app._mouser_screenshot_preferences = store = ScreenshotPreferences(writer=persisted.append, parent=app)
    clipboard = CheckClipboard()
    locale = LocaleManager("zh_CN")
    editor = ScreenshotEditor(synthetic_image(), SCREENSHOT_FULL_CLIP, locale=locale,
                              clipboard_factory=lambda: clipboard)
    editor.show()
    editor.toolbar.select_tool("text")
    editor._add_text(QPointF(130, 180))
    box = editor._text_box
    box.insertPlainText("可持续调整字号和颜色")
    editor.toolbar.spins["font"].setValue(36)
    editor._set_option("color", "#1677ff")
    editor.toolbar.spins["font"].setFocus()
    app.processEvents()
    assert editor._text_box is box and not box._ended
    assert box.edit_annotation.font_size == 36
    editor.grab().save(str(root/"interaction-text.png"))
    editor._commit_text()
    assert editor.document.annotations[-1].font_size == 36
    editor.document.add(Annotation("arrow", ((100, 210), (700, 210))))
    expected = editor._output_image().copy()
    editor._invoke("undo")
    editor._invoke("redo")
    assert editor._output_image() == expected
    assert editor.copy_image() and clipboard.image == expected
    dialog = ScreenshotPreferencesDialog(store, locale)
    dialog.show()
    app.processEvents()
    original_tool = dialog.bar.item(0).data(Qt.ItemDataRole.UserRole)
    dialog.move_down.click()
    assert dialog.bar.item(1).data(Qt.ItemDataRole.UserRole) == original_tool
    dialog.move_up.click()
    assert dialog.bar.item(0).data(Qt.ItemDataRole.UserRole) == original_tool
    dialog.grab().save(str(root/"interaction-toolbar.png"))
    dialog.tabs.setCurrentIndex(1)
    dialog.command.setCurrentIndex(dialog.command.findData("pen"))
    from PySide6.QtGui import QKeySequence
    dialog.sequence.setKeySequence(QKeySequence("Ctrl+Alt+B"))
    dialog.bind_key()
    app.processEvents()
    dialog.grab().save(str(root/"interaction-keys.png"))
    dialog.save()
    assert persisted and store.keys("pen") == ["Ctrl+Alt+B"]
    editor.toolbar.select_tool("select")
    app.processEvents()
    editor.toolbar.grab().save(str(root/"capture-toolbar.png"))
    save_button = editor.toolbar.buttons["save"]
    shape_button = editor.toolbar.buttons["shape"]
    assert save_button.size() == shape_button.size()
    editor.toolbar.save_menu.popup(save_button.mapToGlobal(QPoint(0, save_button.height())))
    app.processEvents()
    editor.toolbar.save_menu.grab().save(str(root/"capture-save-menu.png"))
    editor.toolbar.save_menu.close()
    pin = ScreenshotPin(expected, locale, clipboard_factory=lambda: clipboard)
    pin.show()
    app.processEvents()
    assert len(pin.actions) == 6 and not pin.context_menu.isVisible() and not pin.toolTip()
    assert not pin.findChildren(QToolButton) and not pin.findChildren(QSizeGrip)
    assert pin.layout().contentsMargins().left() == 0
    pin.grab().save(str(root/"interaction-pin.png"))
    point = QPoint(50, 50)
    QApplication.sendEvent(pin.view, QContextMenuEvent(
        QContextMenuEvent.Reason.Mouse, point, pin.view.mapToGlobal(point)))
    app.processEvents()
    assert pin.context_menu.isVisible() and pin.isVisible()
    pin.context_menu.grab().save(str(root/"pin-context-menu.png"))
    pin.context_menu.close()
    app.processEvents()
    assert pin.isVisible()
    QApplication.sendEvent(pin.view, QMouseEvent(
        QEvent.Type.MouseButtonDblClick, QPointF(point), QPointF(pin.view.mapToGlobal(point)),
        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    app.processEvents()
    assert pin.isFullScreen()
    QApplication.sendEvent(pin, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape,
                                        Qt.KeyboardModifier.NoModifier))
    app.processEvents()
    assert not pin.isFullScreen() and pin.isVisible()
    pin.showMinimized()
    app.processEvents()
    assert pin.isMinimized()
    pin.showNormal()
    pin.toggle_fullscreen()
    app.processEvents()
    assert pin.isFullScreen()
    pin.toggle_fullscreen()
    app.processEvents()
    assert not pin.isFullScreen()
    assert pin.copy_image() and clipboard.image == expected
    registration = "offscreen / skipped"
    if sys.platform == "win32" and app.platformName() != "offscreen":
        one, two = GlobalScreenshotKeys(lambda _action: None), GlobalScreenshotKeys(lambda _action: None)
        try:
            bindings = {"screenshot_region_clip": ["Ctrl+Alt+Shift+F21"]}
            one.apply(bindings)
            assert len(one.registered) == 1
            try:
                two.apply(bindings)
            except ValueError:
                pass
            else:
                raise AssertionError("Windows did not reject duplicate global hotkey")
            assert len(one.registered) == 1 and not two.registered
            one.apply({})
            assert not one.registered
            registration = "register / conflict / unregister passed"
        finally:
            one.close()
            two.close()
    pin.close()
    editor.close()
    app.processEvents()
    Path(path).write_text(json.dumps({
        "ok": True, "version": APP_VERSION, "frozen": bool(getattr(sys, "frozen", False)),
        "platform": app.platformName(), "synthetic_only": True, "user_config_loaded": False,
        "system_clipboard_changed": False, "font_parameter_focus_keeps_editor": True,
        "undo_redo_pixels_match": True, "toolbar_keyboard_settings_saved": True,
        "pin_minimize_fullscreen_restore": True, "pin_copy_full_resolution": True,
        "toolbar_move_buttons_preserve_order": True,
        "pin_context_menu_without_overlays": True,
        "pin_right_click_keeps_image_open": True, "pin_double_click_escape_fullscreen": True,
        "compact_icon_chevron_dropdowns": True,
        "global_hotkeys": registration,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0
