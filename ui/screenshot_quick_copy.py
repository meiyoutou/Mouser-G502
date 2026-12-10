"""One small explicit-copy button; never writes the clipboard on selection."""
from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QToolButton, QWidget
from ui.screenshot_locale import screenshot_text
from ui.screenshot_toolbar import tool_icon


def copy_popup_position(selection, size, bounds):
    """Keep the button on its monitor/viewport, preferably above the text."""
    x = selection.right() - size.width() + 1
    y = selection.top() - size.height() - 6
    if y < bounds.top() + 3:
        y = selection.bottom() + 7
    x = max(bounds.left() + 3, min(x, bounds.right() - size.width() - 2))
    y = max(bounds.top() + 3, min(y, bounds.bottom() - size.height() - 2))
    return QPoint(x, y)


class TextCopyPopup(QWidget):
    def __init__(self, owner, callback, locale=None):
        super().__init__(owner, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setObjectName("screenshotTextCopy")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.locale = locale
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        self.button = QToolButton(self)
        self.button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.button.setIcon(tool_icon("copy"))
        self.button.setIconSize(QSize(18, 18))
        self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.button.clicked.connect(callback)
        layout.addWidget(self.button)
        self.setStyleSheet("#screenshotTextCopy {background:#ffffff; border:1px solid #ccd5df;"
                          "border-radius:6px;} QToolButton {border:0; padding:4px 8px;"
                          "color:#1f2937; background:transparent;}"
                          "QToolButton:hover {background:#eaf2ff; border-radius:4px;}")
        self.refresh_language()

    def refresh_language(self):
        self.button.setText(screenshot_text("copy", self.locale))
        label = screenshot_text("quick_copy_text", self.locale)
        self.button.setToolTip(label + " · Ctrl+C")
        self.button.setAccessibleName(label)
        self.adjustSize()

    def show_for(self, boxes, bounds=None, native=False):
        boxes = [b for b in boxes if not b.isEmpty()]
        if not boxes:
            self.hide()
            return False
        selection = boxes[-1].toAlignedRect()
        screen = QApplication.screenAt(selection.center()) or QApplication.primaryScreen()
        bounds = screen.availableGeometry() if bounds is None else bounds.intersected(screen.availableGeometry())
        if bounds.width() < self.width() + 6 or bounds.height() < self.height() + 6:
            self.hide()
            return False
        if native:
            from ui.screenshot_live import no_activate
            from ui.screenshot_scroll import exclude_capture_window
            if not no_activate(int(self.winId()), True) or not exclude_capture_window(int(self.winId())):
                self.hide()
                return False
        self.move(copy_popup_position(selection, self.size(), bounds))
        self.show()
        return True
