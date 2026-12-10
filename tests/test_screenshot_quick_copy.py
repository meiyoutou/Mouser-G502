"""Synthetic only: no document/clipboard reads, no real input injection."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtWidgets import QApplication, QWidget
from core.speech_anchor import InputAnchor
from ui.screenshot_native_selection import (NativeSelection, NativeSelectionObserver,
                                          copy_native_selection, selection_boxes, _PROVIDER_SLOT)
from ui.screenshot_quick_copy import TextCopyPopup, copy_popup_position
from ui.screenshot_quick_copy_check import run_quick_copy_checks
from ui.locale_manager import LocaleManager


class QuickCopyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_editor_and_session_copy_without_automatic_clipboard_changes(self):
        report = run_quick_copy_checks()
        self.assertTrue(all(report.values()))

    def test_position_clamps_on_negative_and_positive_monitors(self):
        for bounds in (QRect(-1920,-300,1920,1080),QRect(0,0,2560,1440)):
            for corner in (bounds.topLeft(),bounds.bottomRight()):
                point = copy_popup_position(QRect(corner,QSize(40,20)),QSize(90,34),bounds)
                self.assertTrue(bounds.contains(QRect(point,QSize(90,34))))

    def test_popup_does_not_show_without_selection_or_in_tiny_viewport(self):
        owner, callback = QWidget(), Mock()
        popup = TextCopyPopup(owner,callback,LocaleManager("zh_CN"))
        self.addCleanup(owner.close)
        self.assertFalse(popup.show_for([]))
        self.assertFalse(popup.show_for([QRectF(10,10,40,20)],QRect(0,0,2,2)))
        callback.assert_not_called()

    def test_popup_has_no_focus_and_translates(self):
        owner, callback = QWidget(), Mock()
        locale = LocaleManager("zh_CN")
        popup = TextCopyPopup(owner,callback,locale)
        self.addCleanup(owner.close)
        self.assertTrue(popup.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        for code,label in (("en","Copy"),("zh_CN","复制"),("zh_TW","複製")):
            locale.setLanguage(code)
            popup.refresh_language()
            self.assertEqual(popup.button.text(),label)
        self.assertEqual(popup.button.focusPolicy(),Qt.FocusPolicy.NoFocus)

    def test_native_popup_refuses_unsafe_capture_exclusion(self):
        owner, callback = QWidget(), Mock()
        popup = TextCopyPopup(owner,callback)
        self.addCleanup(owner.close)
        with patch("ui.screenshot_live.no_activate",return_value=True), patch(
                "ui.screenshot_scroll.exclude_capture_window",return_value=False):
            self.assertFalse(popup.show_for([QRectF(20,50,60,20)],native=True))
        self.assertFalse(popup.isVisible())

    def fake_pattern(self,collapsed=False):
        auto = SimpleNamespace(PatternId=SimpleNamespace(TextPattern=1),
                               TextPatternRangeEndpoint=SimpleNamespace(Start=0,End=1))
        selected = Mock()
        selected.CompareEndpoints.return_value = 0 if collapsed else -4
        selected.GetBoundingRectangles.return_value = [SimpleNamespace(left=10,top=20,right=50,bottom=40)]
        control = Mock(IsPassword=False)
        control.GetPattern.return_value.GetSelection.return_value = [selected]
        return auto,control,selected

    def test_uia_uses_geometry_only_and_passes_raw_range(self):
        auto,control,selected = self.fake_pattern()
        self.assertEqual(selection_boxes(control,auto),((10.,20.,50.,40.),))
        selected.CompareEndpoints.assert_called_once_with(0,selected.textRange,1)
        selected.GetText.assert_not_called()
        control.GetText.assert_not_called()

    def test_uia_caret_password_and_multiple_selections_are_not_text(self):
        auto,control,selected = self.fake_pattern(collapsed=True)
        self.assertEqual(selection_boxes(control,auto),())
        selected.GetBoundingRectangles.assert_not_called()
        control.IsPassword=True
        control.GetPattern.reset_mock()
        self.assertEqual(selection_boxes(control,auto),())
        control.GetPattern.assert_not_called()
        control.IsPassword=False
        control.GetPattern.return_value.GetSelection.return_value=[selected,selected]
        self.assertEqual(selection_boxes(control,auto),())

    def test_snapshot_expires_and_rechecks_focus(self):
        observer = NativeSelectionObserver(100)
        observer._latest = NativeSelection(100,9,((10,20,50,40),),time.monotonic())
        with patch("ui.screenshot_native_selection.read_native_anchor",return_value=InputAnchor(100,9)):
            self.assertIsNotNone(observer.snapshot())
        with patch("ui.screenshot_native_selection.read_native_anchor",return_value=InputAnchor(101,9)):
            self.assertIsNone(observer.snapshot())
        observer._latest=NativeSelection(100,9,(),time.monotonic()-1)
        self.assertIsNone(observer.snapshot())
        observer.close()
        self.assertIsNone(observer.snapshot())

    def test_stalled_provider_slot_does_not_prevent_close(self):
        self.assertTrue(_PROVIDER_SLOT.acquire(timeout=.1))
        observer=NativeSelectionObserver(100)
        try:
            observer.start()
            observer.close()
            observer._thread.join(.5)
            self.assertFalse(observer._thread.is_alive())
        finally:
            _PROVIDER_SLOT.release()

    def test_native_copy_is_explicit_checked_and_stale_focus_refused(self):
        selected=NativeSelection(100,9,((10,20,50,40),),time.monotonic())
        with patch("ui.screenshot_native_selection.read_native_anchor",return_value=InputAnchor(100,9)), patch(
                "ctypes.windll.user32.GetAsyncKeyState",return_value=0), patch(
                "core.key_simulator.send_copy_checked") as send:
            send.assert_not_called()
            self.assertTrue(copy_native_selection(selected))
            send.assert_called_once()
        for current in (InputAnchor(101,9),InputAnchor(100,10),InputAnchor(100,9,password=True)):
            with patch("ui.screenshot_native_selection.read_native_anchor",return_value=current), patch(
                    "core.key_simulator.send_copy_checked") as send:
                self.assertFalse(copy_native_selection(selected))
                send.assert_not_called()

    def test_native_copy_refuses_modifiers_and_injection_failure(self):
        selected=NativeSelection(100,9,((10,20,50,40),),time.monotonic())
        with patch("ui.screenshot_native_selection.read_native_anchor",return_value=InputAnchor(100,9)), patch(
                "ctypes.windll.user32.GetAsyncKeyState",return_value=0x8000), patch(
                "core.key_simulator.send_copy_checked") as send:
            self.assertFalse(copy_native_selection(selected))
            send.assert_not_called()
        with patch("ui.screenshot_native_selection.read_native_anchor",return_value=InputAnchor(100,9)), patch(
                "ctypes.windll.user32.GetAsyncKeyState",return_value=0), patch(
                "core.key_simulator.send_copy_checked",side_effect=RuntimeError):
            self.assertFalse(copy_native_selection(selected))

    def test_session_rejects_native_text_outside_frame_and_from_other_window(self):
        from ui.screenshot_session import ScreenshotSession
        from ui.windows_screenshot import VirtualCapture,MonitorMap
        from ui.screenshot_overlay import IntRect
        from ui.screenshot_common import SCREENSHOT_FULL_CLIP
        from PIL import Image
        bounds=IntRect(-500,0,500,400)
        logical=IntRect(-250,0,250,200)
        capture=VirtualCapture(Image.new("RGB",(500,400)),bounds,(MonitorMap(logical,bounds),))
        s=ScreenshotSession(capture,SCREENSHOT_FULL_CLIP)
        self.addCleanup(s.close)
        s._start,s._current=QPoint(-240,10),QPoint(-10,180)
        s._live=True
        s._live_source=(100,(-500,0,0,400))
        valid=NativeSelection(100,9,((-400,80,-200,120),),time.monotonic())
        self.assertEqual(s._native_selected_boxes(valid),[QRectF(-200,40,100,20)])
        for invalid in (NativeSelection(101,9,valid.boxes,time.monotonic()),
                        NativeSelection(100,9,((-520,80,-200,120),),time.monotonic()),
                        NativeSelection(100,9,((-480,5,-200,120),),time.monotonic())):
            self.assertEqual(s._native_selected_boxes(invalid),[])

    def test_checked_copy_releases_keys_after_partial_send(self):
        from core import key_simulator
        with patch.object(key_simulator,"SendInput",side_effect=[2,2]) as send:
            with self.assertRaises(RuntimeError):
                key_simulator.send_copy_checked()
        self.assertEqual(send.call_count,2)

    def test_session_native_button_keeps_capture_and_does_not_copy_image(self):
        from tests.test_screenshot_live import frame
        from ui.screenshot_session import ScreenshotSession
        from ui.screenshot_common import SCREENSHOT_FULL_CLIP
        s=ScreenshotSession(frame(),SCREENSHOT_FULL_CLIP)
        self.addCleanup(s.close)
        s._live=True
        s._live_source=(100,(0,0,500,400))
        s._start,s._current=QPoint(30,30),QPoint(450,350)
        snapshot=NativeSelection(100,9,((80,80,180,110),),time.monotonic())
        s._native_selection=Mock()
        s._native_selection.snapshot.return_value=snapshot
        with patch("ui.screenshot_native_selection.copy_native_selection",return_value=True) as send, patch.object(
                s,"copy_image") as image:
            s._quick_copy_text()
            send.assert_called_once_with(snapshot)
            image.assert_not_called()
            self.assertFalse(s._closing)
            self.assertFalse(s._completed)


if __name__ == "__main__":
    unittest.main()
