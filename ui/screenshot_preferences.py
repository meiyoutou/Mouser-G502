"""Screenshot preferences share the app's config writer, never a second file."""
from copy import deepcopy
import sys

from PySide6.QtCore import QObject, QAbstractNativeEventFilter, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QKeySequenceEdit, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QTabWidget, QVBoxLayout, QWidget, QAbstractItemView, QLineEdit,
)
from ui.screenshot_locale import screenshot_text


DEFAULT_BAR = ("select", "hand", "shape", "arrow", "pen", "mosaic", "undo",
               "zoom_out", "zoom_in", "scroll", "pin", "save")
TOOLS = ("select", "hand", "rect", "ellipse", "arrow", "pen", "text", "mosaic", "redact")
COMMANDS = (*TOOLS, "undo", "redo", "copy", "save", "save_as", "pin", "scroll",
            "text_select", "zoom_in", "zoom_out", "fit", "actual", "done", "cancel",
            "auto_window", "magnifier", "window_next", "window_previous")
GLOBAL_ACTIONS = ("screenshot_region_clip", "screenshot_full_clip",
                  "screenshot_region_file", "screenshot_full_file")
PIN_COMMANDS = ("zoom_in", "zoom_out", "fullscreen", "copy", "minimize", "cancel")
MAX_BINDINGS_PER_ACTION = 8
# Retain existing commands; every newly introduced tool binding is empty.
LEGACY_KEYS = {"done": ["Return", "Enter"], "cancel": ["Esc"], "undo": ["Ctrl+Z"],
               "redo": ["Ctrl+Y", "Ctrl+Shift+Z"], "copy": ["Ctrl+C"],
               "save": ["Ctrl+S"], "scroll": ["S"],
               "auto_window": ["A"], "magnifier": ["M"]}


def portable(sequence):
    return QKeySequence(sequence).toString(QKeySequence.SequenceFormat.PortableText)


class ShortcutError(ValueError):
    """Keep error data independent of the UI language and global registry."""
    def __init__(self, code, **values):
        self.code, self.values = code, values
        super().__init__(code)

    def __str__(self):
        return shortcut_error_text(self)


def shortcut_error_text(error, language="en"):
    if not isinstance(error, ShortcutError):
        return str(error)
    from ui.locale_manager import translate_action_label, translate_string
    values = dict(error.values)
    if "action" in values:
        from core.key_simulator import ACTIONS
        action = values["action"]
        values["action"] = translate_action_label(
            language, ACTIONS.get(action, {}).get("label", action))
        if values["action"] == action:
            values["action"] = translate_string(language, "screenshot." + action, action)
    return translate_string(language, "keyboard." + error.code).format(**values)


def validate_binding_counts(bindings, scope=None):
    for action, keys in bindings.items():
        if len(keys) > MAX_BINDINGS_PER_ACTION:
            raise ShortcutError("limit", action=action, limit=MAX_BINDINGS_PER_ACTION, scope=scope)


class ScreenshotPreferences(QObject):
    changed = Signal()

    def __init__(self, value=None, writer=None, parent=None):
        super().__init__(parent)
        self.value = self.normalized(value)
        self.writer = writer
        self.hotkeys = None
        self.dialog = None

    @staticmethod
    def normalized(value):
        value = deepcopy(value) if isinstance(value, dict) else {}
        for field in ("keys", "global_keys", "pin_keys"):
            mapping = value.get(field)
            if mapping is None:
                continue
            names = GLOBAL_ACTIONS if field == "global_keys" else PIN_COMMANDS if field == "pin_keys" else COMMANDS
            value[field] = {name: list(dict.fromkeys(portable(key) for key in keys
                                                   if isinstance(key, str) and key and len(key) <= 80))
                            for name, keys in mapping.items() if name in names and isinstance(keys, list)} if isinstance(mapping, dict) else {}
        if "toolbar" in value:
            allowed = {*COMMANDS, "shape"} - {"auto_window", "magnifier", "window_next", "window_previous"}
            value["toolbar"] = list(dict.fromkeys(key for key in value["toolbar"]
                if isinstance(key, str) and key in allowed)) if isinstance(value["toolbar"], list) else list(DEFAULT_BAR)
        if "font_size" in value:
            try:
                value["font_size"] = max(8, min(144, int(value["font_size"])))
            except (TypeError, ValueError, OverflowError):
                value["font_size"] = 28
        return value

    def keys(self, command):
        keys = self.value.get("keys", {})
        return keys.get(command, LEGACY_KEYS.get(command, []))

    def update(self, values):
        updated = deepcopy(self.value)
        updated.update(values)
        updated = self.normalized(updated)
        for field in ("keys", "global_keys", "pin_keys"):
            validate_binding_counts(updated.get(field, {}), scope=field)
        if self.hotkeys and hasattr(self.hotkeys, "validate_screenshot"):
            self.hotkeys.validate_screenshot(updated)
        previous = self.value
        previous_hotkeys = deepcopy(self.hotkeys.bindings) if self.hotkeys else {}
        keys_changed = updated.get("global_keys", {}) != previous_hotkeys
        if self.hotkeys and keys_changed:
            self.hotkeys.apply(updated.get("global_keys", {}))
        try:
            if self.writer:
                self.writer(updated)
        except Exception:
            if self.hotkeys and keys_changed:
                self.hotkeys.apply(previous_hotkeys)
            raise
        self.value = updated
        self.changed.emit()

    def open(self, locale=None, tab=0):
        if self.dialog is not None:
            self.dialog.tabs.setCurrentIndex(tab)
            self.dialog.show()
            self.dialog.raise_()
            self.dialog.activateWindow()
            return self.dialog
        self.dialog = ScreenshotPreferencesDialog(self, locale)
        if self.hotkeys and hasattr(self.hotkeys, "suspend"):
            self.hotkeys.suspend()
        def closed(_result):
            self.dialog = None
            if self.hotkeys and hasattr(self.hotkeys, "resume"):
                self.hotkeys.resume()
            self.changed.emit()
        self.dialog.finished.connect(closed)
        self.dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.dialog.tabs.setCurrentIndex(tab)
        self.dialog.show()
        self.changed.emit()
        return self.dialog


def preferences():
    app = QApplication.instance()
    store = getattr(app, "_mouser_screenshot_preferences", None)
    if store is None:
        store = ScreenshotPreferences(parent=app)
        app._mouser_screenshot_preferences = store
    return store


def command_for_event(event):
    if event.isAutoRepeat():
        return None
    key = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
    return next((name for name in COMMANDS if key in preferences().keys(name)), None)


class ScreenshotPreferencesDialog(QDialog):
    def __init__(self, store, locale=None):
        super().__init__()
        self.store, self.locale = store, locale
        self.t = lambda key: screenshot_text(key, locale)
        self._text_widgets = {}
        self.setWindowTitle(self.t("interaction_settings"))
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.resize(650, 660)
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        toolbar = QWidget()
        bar_layout = QVBoxLayout(toolbar)
        hint = QLabel(self.t("toolbar_edit_hint"))
        self._text_widgets["toolbar_edit_hint"] = hint
        hint.setWordWrap(True)
        bar_layout.addWidget(hint)
        self.bar = QListWidget()
        self.bar.setAccessibleName(self.t("edit_toolbar"))
        self.bar.setAccessibleDescription(self.t("toolbar_edit_hint"))
        self.bar.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        selected = store.value.get("toolbar", DEFAULT_BAR)
        options = list(dict.fromkeys([*selected, *DEFAULT_BAR, *COMMANDS]))
        for key in options:
            if key in ("done", "cancel", "save_as", "auto_window", "magnifier", "window_next", "window_previous"):
                continue
            item = QListWidgetItem(self.t(key))
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if key in selected else Qt.CheckState.Unchecked)
            self.bar.addItem(item)
        bar_layout.addWidget(self.bar)
        move_row = QHBoxLayout()
        self.move_up = QPushButton(self.t("move_up"))
        self.move_down = QPushButton(self.t("move_down"))
        self.move_up.clicked.connect(lambda: self.move_tool(-1))
        self.move_down.clicked.connect(lambda: self.move_tool(1))
        self._text_widgets.update({"move_up": self.move_up, "move_down": self.move_down})
        move_row.addWidget(self.move_up)
        move_row.addWidget(self.move_down)
        move_row.addStretch()
        bar_layout.addLayout(move_row)
        self.bar.currentRowChanged.connect(self.update_move_buttons)
        self.bar.model().rowsMoved.connect(self.update_move_buttons)
        self.bar.setCurrentRow(0)
        self.update_move_buttons()
        reset = QPushButton(self.t("restore_toolbar"))
        self._text_widgets["restore_toolbar"] = reset
        reset.clicked.connect(self.reset_bar)
        bar_layout.addWidget(reset)
        self.tabs.addTab(toolbar, self.t("edit_toolbar"))
        self.key_page = QWidget()
        key_layout = QVBoxLayout(self.key_page)
        hint = QLabel(self.t("keys_hint"))
        self._text_widgets["keys_hint"] = hint
        hint.setWordWrap(True)
        key_layout.addWidget(hint)
        self.scope = QComboBox()
        self.scope.addItems([self.t("keys_local"), self.t("keys_global"), self.t("keys_pin")])
        fields = QFormLayout()
        self.scope_label = QLabel(self.t("key_scope"))
        self.scope_label.setBuddy(self.scope)
        fields.addRow(self.scope_label, self.scope)
        key_layout.addLayout(fields)
        from ui.locale_manager import translate_string
        language = getattr(locale, "language", "en")
        self.global_hint = QLabel(translate_string(language, "keyboard.global_note"))
        self.global_hint.setWordWrap(True)
        key_layout.addWidget(self.global_hint)
        self.command = QComboBox()
        self.command_label = QLabel(self.t("key_function"))
        self.command_label.setBuddy(self.command)
        fields.addRow(self.command_label, self.command)
        self.sequence = QKeySequenceEdit()
        self.sequence.editingFinished.connect(self._localize_shortcut)
        self.sequence.keySequenceChanged.connect(
            lambda _sequence: QTimer.singleShot(0, self._localize_shortcut))
        self._localize_shortcut()
        self.sequence_label = QLabel(self.t("key_combination"))
        self.sequence_label.setBuddy(self.sequence)
        fields.addRow(self.sequence_label, self.sequence)
        self._text_widgets.update({"key_scope": self.scope_label, "key_function": self.command_label,
                                   "key_combination": self.sequence_label})
        self.key_list = QListWidget()
        self._label_shortcut_fields()
        key_layout.addWidget(self.key_list)
        row = QHBoxLayout()
        add, remove, clear = [QPushButton(self.t(k)) for k in ("bind_key", "remove_key", "clear_keys")]
        add.clicked.connect(self.bind_key)
        remove.clicked.connect(self.remove_key)
        clear.clicked.connect(self.clear_keys)
        for button in (add, remove, clear):
            row.addWidget(button)
        self._text_widgets.update(dict(zip(("bind_key", "remove_key", "clear_keys"), (add, remove, clear))))
        key_layout.addLayout(row)
        self.keys = {name: list(store.keys(name)) for name in COMMANDS}
        self.global_keys = deepcopy(store.value.get("global_keys", {}))
        self.pin_keys = deepcopy(store.value.get("pin_keys", {"cancel": ["Esc"]}))
        self.scope.currentIndexChanged.connect(self.fill_commands)
        self.command.currentIndexChanged.connect(self.fill_keys)
        self.tabs.addTab(self.key_page, self.t("keyboard_shortcuts"))
        window = QWidget()
        window_layout = QVBoxLayout(window)
        self.auto_window = QCheckBox(self.t("auto_window"))
        self._text_widgets["auto_window"] = self.auto_window
        self.auto_window.setChecked(store.value.get("auto_window", True))
        window_layout.addWidget(self.auto_window)
        self.child_windows = QCheckBox(self.t("child_windows"))
        self._text_widgets["child_windows"] = self.child_windows
        self.child_windows.setChecked(store.value.get("child_windows", False))
        window_layout.addWidget(self.child_windows)
        self.auto_font = QCheckBox(self.t("auto_font"))
        self._text_widgets["auto_font"] = self.auto_font
        self.auto_font.setChecked(store.value.get("auto_font", True))
        window_layout.addWidget(self.auto_font)
        info = QLabel(self.t("window_detection_hint"))
        self._text_widgets["window_detection_hint"] = info
        info.setWordWrap(True)
        window_layout.addWidget(info)
        window_layout.addStretch()
        self.tabs.addTab(window, self.t("detection_settings"))
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color:#b91c1c;")
        self.error.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                           | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.error.hide()
        self._last_save_error = None
        root.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(self.t("save"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.t("cancel"))
        self._text_widgets["save"] = buttons.button(QDialogButtonBox.StandardButton.Save)
        self._text_widgets["cancel"] = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.fill_commands()
        if locale:
            locale.languageChanged.connect(self.retranslate)

    def retranslate(self):
        from ui.locale_manager import translate_string
        self.global_hint.setText(translate_string(getattr(self.locale, "language", "en"), "keyboard.global_note"))
        self.setWindowTitle(self.t("interaction_settings"))
        for key, widget in self._text_widgets.items():
            widget.setText(self.t(key))
        for index, key in enumerate(("edit_toolbar", "keyboard_shortcuts", "detection_settings")):
            self.tabs.setTabText(index, self.t(key))
        for index, key in enumerate(("keys_local", "keys_global", "keys_pin")):
            self.scope.setItemText(index, self.t(key))
        for index in range(self.command.count()):
            self.command.setItemText(index, self.t(self.command.itemData(index)))
        for index in range(self.bar.count()):
            item = self.bar.item(index)
            item.setText(self.t(item.data(Qt.ItemDataRole.UserRole)))
        self.bar.setAccessibleName(self.t("edit_toolbar"))
        self.bar.setAccessibleDescription(self.t("toolbar_edit_hint"))
        self._label_shortcut_fields()
        if self._last_save_error is not None:
            self.error.setText(self.t("settings_failed").format(
                error=shortcut_error_text(self._last_save_error, self._language())))
            self.error.setAccessibleName(self.error.text())
        self._localize_shortcut()

    def _language(self):
        return getattr(self.locale, "language", "en")

    def _label_shortcut_fields(self):
        for widget, key in ((self.scope, "key_scope"), (self.command, "key_function"),
                            (self.sequence, "key_combination")):
            widget.setAccessibleName(self.t(key))
        self.sequence.findChild(QLineEdit).setAccessibleName(self.t("key_combination"))
        self.key_list.setAccessibleName(self.t("keyboard_shortcuts"))

    def update_move_buttons(self, *_args):
        row = self.bar.currentRow()
        self.move_up.setEnabled(row > 0)
        self.move_down.setEnabled(0 <= row < self.bar.count() - 1)

    def move_tool(self, delta):
        row = self.bar.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < self.bar.count():
            return
        item = self.bar.takeItem(row)
        self.bar.insertItem(target, item)
        self.bar.setCurrentItem(item)
        self.update_move_buttons()

    def _show_error(self, message, focus=None):
        self.error.setText(message)
        self.error.setAccessibleName(message)
        self.error.show()
        (focus or self.sequence).setFocus(Qt.FocusReason.OtherFocusReason)

    def _localize_shortcut(self):
        line_edit = self.sequence.findChild(QLineEdit)
        if line_edit is not None:
            line_edit.setPlaceholderText(self.t("press_shortcut"))

    def reset_bar(self):
        for key in reversed(DEFAULT_BAR):
            item = next((self.bar.item(i) for i in range(self.bar.count())
                         if self.bar.item(i).data(Qt.ItemDataRole.UserRole) == key), None)
            if item:
                self.bar.takeItem(self.bar.row(item))
                self.bar.insertItem(0, item)
        for i in range(self.bar.count()):
            item = self.bar.item(i)
            item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in DEFAULT_BAR
                               else Qt.CheckState.Unchecked)
        self.update_move_buttons()

    def fill_commands(self):
        self.command.blockSignals(True)
        self.command.clear()
        for key in (GLOBAL_ACTIONS if self.scope.currentIndex() == 1
                    else PIN_COMMANDS if self.scope.currentIndex() == 2 else COMMANDS):
            self.command.addItem(self.t(key), key)
        self.command.blockSignals(False)
        self.fill_keys()

    def binding_map(self):
        return (self.global_keys if self.scope.currentIndex() == 1
                else self.pin_keys if self.scope.currentIndex() == 2 else self.keys)

    def fill_keys(self):
        self.key_list.clear()
        self.key_list.addItems(self.binding_map().get(self.command.currentData(), []))
        self.sequence.clear()
        self._localize_shortcut()

    def bind_key(self):
        self._last_save_error = None
        sequence = self.sequence.keySequence()
        if sequence.isEmpty():
            return
        if sequence.count() != 1:
            self._show_error(self.t("key_single_only"))
            return
        key = portable(sequence)
        bindings, command = self.binding_map(), self.command.currentData()
        conflict = next((name for name, keys in bindings.items() if key in keys and name != command), None)
        # A registered global key wins before focused-widget key events.
        # Editor and pin scopes may share keys; neither may shadow a global key.
        other_maps = (self.keys, self.pin_keys) if self.scope.currentIndex() == 1 else (self.global_keys,)
        if conflict is None:
            conflict = next((name for mapping in other_maps for name, keys in mapping.items()
                             if key in keys), None)
        if conflict:
            self._show_error(self.t("key_conflict").format(key=key, action=self.t(conflict)))
            return
        if self.scope.currentIndex() == 1:
            try:
                native_key(key)
            except ValueError:
                self._show_error(self.t("key_global_modifier"))
                return
        if key not in bindings.get(command, []) and len(bindings.get(command, [])) >= MAX_BINDINGS_PER_ACTION:
            self._show_error(shortcut_error_text(
                ShortcutError("limit", action=command, limit=MAX_BINDINGS_PER_ACTION),
                self._language()), self.key_list)
            return
        if key not in bindings.setdefault(command, []):
            bindings[command].append(key)
        self.error.clear()
        self.error.hide()
        self.fill_keys()

    def remove_key(self):
        item = self.key_list.currentItem()
        if item:
            self.binding_map()[self.command.currentData()].remove(item.text())
            self.fill_keys()

    def clear_keys(self):
        self.binding_map()[self.command.currentData()] = []
        self.fill_keys()

    def save(self):
        toolbar = [self.bar.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.bar.count())
                   if self.bar.item(i).checkState() == Qt.CheckState.Checked]
        try:
            self.store.update({"toolbar": toolbar, "keys": self.keys, "global_keys": self.global_keys,
                               "pin_keys": self.pin_keys,
                               "auto_window": self.auto_window.isChecked(),
                               "child_windows": self.child_windows.isChecked(),
                               "auto_font": self.auto_font.isChecked()})
        except Exception as error:
            self._last_save_error = error
            if isinstance(error, ShortcutError) and error.values.get("action"):
                self.tabs.setCurrentWidget(self.key_page)
                action = error.values["action"]
                scope = error.values.get("scope")
                if scope in ("keys", "global_keys", "pin_keys"):
                    self.scope.setCurrentIndex(("keys", "global_keys", "pin_keys").index(scope))
                else:
                    for index, commands in enumerate((COMMANDS, GLOBAL_ACTIONS, PIN_COMMANDS)):
                        if action in commands:
                            self.scope.setCurrentIndex(index)
                            break
                self.command.setCurrentIndex(self.command.findData(action))
                if error.values.get("key"):
                    self.sequence.setKeySequence(QKeySequence(error.values["key"]))
            self._show_error(self.t("settings_failed").format(
                error=shortcut_error_text(error, self._language())),
                self.sequence if isinstance(error, ShortcutError) else self.error)
            return
        self.accept()


def native_key(text):
    sequence = QKeySequence(text)
    if sequence.count() != 1:
        raise ValueError(text)
    combination = sequence[0]
    mods = combination.keyboardModifiers()
    modifier = (int(bool(mods & Qt.KeyboardModifier.AltModifier)) |
                int(bool(mods & Qt.KeyboardModifier.ControlModifier))*2 |
                int(bool(mods & Qt.KeyboardModifier.ShiftModifier))*4 |
                int(bool(mods & Qt.KeyboardModifier.MetaModifier))*8)
    key = combination.key()
    specials = {Qt.Key.Key_Print: 0x2C, Qt.Key.Key_Space: 0x20}
    vk = (0x70+int(key)-int(Qt.Key.Key_F1) if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24
          else specials.get(key, int(key) if 0x30 <= int(key) <= 0x5A else 0))
    # Require Ctrl/Alt/Win; plain characters and Shift-only must remain typing.
    if not modifier & (1 | 2 | 8) or not vk:
        raise ValueError(text)
    return modifier | 0x4000, vk


class GlobalScreenshotKeys(QAbstractNativeEventFilter):
    """Only explicitly configured capture hotkeys are registered on Windows."""
    def __init__(self, callback, allowed_actions=None):
        super().__init__()
        self.allowed_actions = GLOBAL_ACTIONS if allowed_actions is None else tuple(allowed_actions)
        self.callback, self.registered, self.bindings = callback, {}, {}
        self._next_id = 0x4D80
        self.window = QWidget()
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window_id = int(self.window.winId())
        QApplication.instance().installNativeEventFilter(self)
        QApplication.instance().aboutToQuit.connect(self.close)

    def apply(self, bindings):
        previous = deepcopy(self.bindings)
        self._unregister()
        try:
            self._register(bindings)
        except Exception:
            self._unregister()
            self._register(previous)
            raise
        self.bindings = deepcopy(bindings)

    def _register(self, bindings):
        if sys.platform != "win32" or QApplication.platformName() == "offscreen":
            return
        import ctypes
        from ctypes import wintypes as w
        api = ctypes.WinDLL("user32", use_last_error=True)
        api.RegisterHotKey.argtypes, api.RegisterHotKey.restype = [w.HWND, ctypes.c_int, w.UINT, w.UINT], w.BOOL
        for command, sequences in bindings.items():
            if command not in self.allowed_actions:
                continue
            for text in sequences:
                mods, vk = native_key(text)
                ident = self._next_id
                self._next_id = 0x4D80 if self._next_id >= 0xBFFF else self._next_id + 1
                if not api.RegisterHotKey(self.window_id, ident, mods, vk):
                    raise ShortcutError("hotkey_unavailable", key=text, action=command)
                self.registered[ident] = command

    def _unregister(self):
        if self.registered:
            import ctypes
            from ctypes import wintypes as w
            api = ctypes.windll.user32
            api.UnregisterHotKey.argtypes = [w.HWND, ctypes.c_int]
            for ident in self.registered:
                api.UnregisterHotKey(self.window_id, ident)
        self.registered.clear()

    def nativeEventFilter(self, kind, message):
        from ctypes import wintypes as w
        msg = w.MSG.from_address(int(message))
        if msg.message == 0x0312 and msg.hWnd == self.window_id and msg.wParam in self.registered:
            ident = int(msg.wParam)
            command = self.registered[ident]
            QTimer.singleShot(0, lambda: self.callback(command)
                              if self.registered.get(ident) == command else None)
            return True, 0
        return False, 0

    def close(self):
        self._unregister()
        QApplication.instance().removeNativeEventFilter(self)
        self.window.close()
