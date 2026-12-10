"""Synthetic quick-copy checks, with a replacement clipboard and no OCR."""
from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QImage, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication
from ui.locale_manager import LocaleManager
from ui.screenshot_common import SCREENSHOT_FULL_CLIP
from ui.screenshot_editor import ScreenshotEditor
from ui.screenshot_editor_check import CheckClipboard
from ui.screenshot_overlay import IntRect
from ui.screenshot_session import ScreenshotSession
from ui.screenshot_text_layer import FrozenTextLayer
from ui.windows_screenshot import MonitorMap, VirtualCapture


def layer(origin=QPointF(0, 0)):
    return FrozenTextLayer([{"text":char,"prefix":"","box":[80+i*20,80,100+i*20,110]}
                            for i,char in enumerate("快速复制")], origin)


def run_quick_copy_checks(root=None):
    app = QApplication.instance() or QApplication([])
    clipboard, locale = CheckClipboard(), LocaleManager("zh_CN")
    image = QImage(500, 1000, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    editor = ScreenshotEditor(image, SCREENSHOT_FULL_CLIP, locale=locale,
                              clipboard_factory=lambda: clipboard)
    editor.show()
    app.processEvents()
    editor.canvas.set_scale(1)
    editor.canvas.text_layer = layer()
    for kind, point in ((QMouseEvent.Type.MouseButtonPress,QPoint(82,95)),
                        (QMouseEvent.Type.MouseMove,QPoint(159,95)),
                        (QMouseEvent.Type.MouseButtonRelease,QPoint(159,95))):
        event = QMouseEvent(kind, QPointF(point), QPointF(editor.canvas.mapToGlobal(point)),
                            Qt.MouseButton.NoButton if kind == QMouseEvent.Type.MouseMove else Qt.MouseButton.LeftButton,
                            Qt.MouseButton.NoButton if kind == QMouseEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(editor.canvas, event)
    assert editor._copy_popup.isVisible()
    assert clipboard.text is None and clipboard.image is None
    assert editor._copy_popup.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    if root:
        editor.grab().save(str(root / "quick-copy-editor.png"))
        editor._copy_popup.grab().save(str(root / "quick-copy-button.png"))
    editor._copy_popup.button.click()
    assert clipboard.text == "快速复制" and clipboard.image is None and not editor._closing
    assert editor.document.render() == image
    for code, label in (("en","Copy"),("zh_TW","複製"),("zh_CN","复制")):
        locale.setLanguage(code)
        assert editor._copy_popup.button.text() == label
    editor.canvas.set_scale(.7)
    assert editor._copy_popup.isVisible()
    editor.canvas.set_scale(1.5)
    app.processEvents()
    assert editor.scroll.verticalScrollBar().maximum() > 0
    editor.scroll.verticalScrollBar().setValue(editor.scroll.verticalScrollBar().maximum())
    assert not editor._copy_popup.isVisible()
    editor.scroll.verticalScrollBar().setValue(0)
    assert editor._copy_popup.isVisible()
    editor.toolbar.buttons["hand"].click() if "hand" in editor.toolbar.buttons else editor.toolbar.buttons["pen"].click()
    assert not editor._copy_popup.isVisible()
    editor.toolbar.buttons["done"].click()
    assert clipboard.image == image and editor._closing
    app.processEvents()

    bounds = IntRect(0,0,500,400)
    capture = VirtualCapture(Image.new("RGB",(500,400),"white"),bounds,(MonitorMap(bounds,bounds),))
    clipboard = CheckClipboard()
    session = ScreenshotSession(capture, SCREENSHOT_FULL_CLIP, locale=locale,
                                clipboard_factory=lambda: clipboard)
    session._start, session._current = QPoint(40,40), QPoint(400,300)
    session.show()
    session._text_layer = layer()
    session._text_layer.select_all()
    session._update_panes()
    assert session._copy_popup.isVisible() and clipboard.text is None
    session._copy_popup.button.click()
    assert clipboard.text == "快速复制" and clipboard.image is None and not session._closing
    session.toolbar.buttons["done"].click()
    assert session._closing and clipboard.image is not None and session._copy_popup.isHidden()
    app.processEvents()
    return {"quick_copy_text_only":True,"no_copy_on_selection_release":True,
            "checkmark_outputs_image":True,"copy_keeps_editor":True,
            "copy_popup_zoom_scroll":True,"copy_popup_locale":True,
            "copy_popup_no_focus":True,"copy_popup_closed_with_session":True}
