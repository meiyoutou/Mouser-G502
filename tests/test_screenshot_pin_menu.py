"""Pure-image pins and compact dropdowns; synthetic images and isolated settings."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QImage, QKeyEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSizeGrip, QToolButton, QStyle, QStyleOptionToolButton

from ui.locale_manager import LocaleManager
from ui.screenshot_editor import ScreenshotPin
from ui.screenshot_editor_check import CheckClipboard
from ui.screenshot_preferences import ScreenshotPreferences
from ui.screenshot_toolbar import BUTTON_SIZE, MENU_WIDTH, CaptureToolbar


class PinMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.previous = getattr(self.app, "_mouser_screenshot_preferences", None)
        self.store = ScreenshotPreferences()
        self.app._mouser_screenshot_preferences = self.store
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
        self.app.processEvents()
        self.app._mouser_screenshot_preferences = self.previous

    def pin(self):
        image = QImage(640, 360, QImage.Format.Format_RGB32)
        image.fill("#be3045")
        self.clipboard = CheckClipboard()
        pin = ScreenshotPin(image, LocaleManager("zh_CN"),
                            clipboard_factory=lambda: self.clipboard)
        self.windows.append(pin)
        pin.resize(640, 360)
        pin.show()
        self.app.processEvents()
        return pin

    def toolbar(self):
        toolbar = CaptureToolbar(scroll_enabled=True)
        self.windows.append(toolbar)
        toolbar.show()
        self.app.processEvents()
        return toolbar

    def test_hover_keeps_top_right_image_unobstructed(self):
        pin = self.pin()
        point = QPoint(pin.view.width()-30, 20)
        QTest.mouseMove(pin.view, point)
        self.app.processEvents()
        self.assertFalse(pin.context_menu.isVisible())
        self.assertEqual(pin.findChildren(QToolButton), [])
        self.assertEqual(pin.findChildren(QSizeGrip), [])
        self.assertFalse(pin.toolTip())
        self.assertFalse(pin.view.toolTip())
        snapshot = pin.grab().toImage()
        dpr = snapshot.devicePixelRatio()
        self.assertEqual(snapshot.pixelColor(round(point.x()*dpr), round(point.y()*dpr)),
                         pin.image.pixelColor(point))

    def test_context_menu_opens_on_image_viewport_and_window_without_closing_pin(self):
        pin = self.pin()
        closed = []
        pin.closed.connect(closed.append)
        for surface in (pin.view, pin.scroll.viewport(), pin):
            with self.subTest(surface=surface):
                point = QPoint(50, 50)
                event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point,
                                          surface.mapToGlobal(point))
                QApplication.sendEvent(surface, event)
                self.app.processEvents()
                self.assertTrue(pin.context_menu.isVisible())
                self.assertTrue(pin.isVisible())
                pin.context_menu.close()
                self.app.processEvents()
                self.assertTrue(pin.isVisible())
        self.assertEqual(closed, [])

    def test_right_mouse_press_no_longer_closes_the_pin(self):
        pin = self.pin()
        for surface in (pin.view, pin):
            with self.subTest(surface=surface):
                QTest.mouseClick(surface, Qt.MouseButton.RightButton,
                                 pos=QPoint(40, 40))
                self.app.processEvents()
                pin.context_menu.close()
                self.assertTrue(pin.isVisible())

    def test_menu_displays_and_updates_only_user_pin_bindings(self):
        pin = self.pin()
        self.assertNotIn("\t", pin.actions["copy"].text())
        self.store.update({"pin_keys": {"copy": ["C", "Ctrl+C"], "cancel": []}})
        self.assertTrue(pin.actions["copy"].text().endswith("\tC / Ctrl+C"))
        self.assertNotIn("\t", pin.actions["cancel"].text())
        self.assertTrue(all(action.shortcut().isEmpty() for action in pin.actions.values()))
        pin.locale.setLanguage("en")
        self.assertTrue(pin.actions["copy"].text().startswith("Copy"))
        self.assertTrue(pin.actions["copy"].text().endswith("\tC / Ctrl+C"))

    def test_double_click_fullscreen_and_escape_restore_without_closing(self):
        pin = self.pin()
        before = pin.geometry()
        self.store.update({"pin_keys": {}})
        QTest.mouseDClick(pin.view, Qt.MouseButton.LeftButton, pos=QPoint(70, 70))
        self.app.processEvents()
        self.assertTrue(pin.isFullScreen())
        QTest.keyClick(pin, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertFalse(pin.isFullScreen())
        self.assertTrue(pin.isVisible())
        self.assertEqual(pin.geometry(), before)
        self.assertIsNone(pin._drag_offset)

    def test_double_click_viewport_restores_fullscreen(self):
        pin = self.pin()
        QTest.mouseDClick(pin.scroll.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(80, 80))
        self.app.processEvents()
        self.assertTrue(pin.isFullScreen())
        QTest.mouseDClick(pin.scroll.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(80, 80))
        self.app.processEvents()
        self.assertFalse(pin.isFullScreen())

    def test_edge_resize_remains_available_without_visible_grip(self):
        pin = self.pin()
        point = QPoint(pin.width()-2, pin.height()//2)
        event = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(point),
                            QPointF(pin.mapToGlobal(point)), Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        for surface in (pin.view, pin.scroll.viewport(), pin.scroll,
                        pin.scroll.verticalScrollBar(), pin.scroll.horizontalScrollBar()):
            with self.subTest(surface=surface):
                with patch.object(type(pin.windowHandle()), "startSystemResize", return_value=True) as resize:
                    self.assertTrue(pin.eventFilter(surface, event))
                resize.assert_called_once_with(Qt.Edge.RightEdge)
        self.assertIsNone(pin._drag_offset)

    def test_long_image_scrollbar_forwards_outer_edge_to_window_resize(self):
        pin = self.pin()
        pin.image = QImage(640, 3600, QImage.Format.Format_RGB32)
        pin.image.fill("#be3045")
        pin.fit_image()
        self.app.processEvents()
        bar = pin.scroll.verticalScrollBar()
        self.assertTrue(bar.isVisible())
        point = QPoint(bar.width()-2, bar.height()//2)
        event = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(point),
                            QPointF(bar.mapToGlobal(point)), Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        with patch.object(type(pin.windowHandle()), "startSystemResize", return_value=True) as resize:
            QApplication.sendEvent(bar, event)
        resize.assert_called_once_with(Qt.Edge.RightEdge)

    def test_menu_copy_is_full_resolution_and_minimize_is_recoverable(self):
        pin = self.pin()
        pin.actions["zoom_out"].trigger()
        self.app.processEvents()
        pin.actions["copy"].trigger()
        self.assertEqual(self.clipboard.image, pin.image)
        pin.actions["minimize"].trigger()
        self.app.processEvents()
        self.assertTrue(pin.isMinimized())
        self.assertEqual(pin.windowType(), Qt.WindowType.Window)
        pin.showNormal()
        self.app.processEvents()
        self.assertTrue(pin.isVisible())

    def test_repeated_fullscreen_key_does_not_toggle_repeatedly(self):
        pin = self.pin()
        self.store.update({"pin_keys": {"fullscreen": ["F"]}})
        QTest.keyClick(pin, Qt.Key.Key_F)
        self.app.processEvents()
        self.assertTrue(pin.isFullScreen())
        pin.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F,
                                    Qt.KeyboardModifier.NoModifier, "f", True))
        self.assertTrue(pin.isFullScreen())

    def test_dropdowns_share_compact_dimensions_and_stay_aligned(self):
        toolbar = self.toolbar()
        for key in ("shape", "save"):
            button = toolbar.buttons[key]
            self.assertEqual(button.width(), BUTTON_SIZE + MENU_WIDTH)
            self.assertEqual(button.height(), BUTTON_SIZE)
            self.assertEqual(button.y(), toolbar.buttons["pen"].y())
            self.assertEqual(button.iconSize(), toolbar.buttons["pen"].iconSize())
            self.assertFalse(button.grab().isNull())

    def test_save_main_click_saves_and_arrow_opens_menu_without_saving(self):
        toolbar = self.toolbar()
        button = toolbar.buttons["save"]
        invoked, opened = [], []
        toolbar.invoked.connect(invoked.append)
        toolbar.save_menu.aboutToShow.connect(lambda: opened.append(True))
        QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=QPoint(BUTTON_SIZE//2, BUTTON_SIZE//2))
        self.assertEqual(invoked, ["save"])
        self.assertEqual(opened, [])
        option = QStyleOptionToolButton()
        button.initStyleOption(option)
        arrow = button.style().subControlRect(QStyle.ComplexControl.CC_ToolButton, option,
                                              QStyle.SubControl.SC_ToolButtonMenu, button)
        self.assertGreaterEqual(arrow.width(), MENU_WIDTH)
        QTimer.singleShot(0, toolbar.save_menu.close)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=arrow.center())
        self.assertEqual(opened, [True])
        self.assertEqual(invoked, ["save"])

    def test_shape_dropdown_still_selects_and_displays_active_shape(self):
        toolbar = self.toolbar()
        button = toolbar.buttons["shape"]
        opened = []
        button.menu().aboutToShow.connect(lambda: opened.append(True))
        QTimer.singleShot(0, button.menu().close)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())
        self.assertEqual(opened, [True])
        toolbar.actions["ellipse"].trigger()
        self.assertEqual(toolbar.tool, "ellipse")
        self.assertTrue(toolbar.actions["ellipse"].isChecked())
        self.assertEqual(button.width(), BUTTON_SIZE + MENU_WIDTH)


if __name__ == "__main__":
    unittest.main()
