"""One global registry for keyboard-only screenshot and speech actions."""
from copy import deepcopy

from PySide6.QtCore import QObject, Signal, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QKeySequenceEdit,
    QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from ui.locale_manager import translate_action_label, translate_string
from ui.screenshot_preferences import (
    GLOBAL_ACTIONS, COMMANDS, GlobalScreenshotKeys,
    MAX_BINDINGS_PER_ACTION, ShortcutError, native_key, portable,
    shortcut_error_text, validate_binding_counts,
)

KEYBOARD_ACTIONS = (*GLOBAL_ACTIONS, "speech_to_text")


def keyboard_config(settings):
    """Migrate previous capture keys in memory; no writes on app startup."""
    raw = settings.get("keyboard_shortcuts")
    if not isinstance(raw, dict):
        screenshot = settings.get("screenshot_interaction", {})
        screenshot = screenshot if isinstance(screenshot, dict) else {}
        keys = screenshot.get("global_keys", {})
        keys = deepcopy(keys) if isinstance(keys, dict) else {}
        raw = {"enabled": bool(any(keys.values())), "bindings": keys}
    bindings = raw.get("bindings", {})
    bindings = bindings if isinstance(bindings, dict) else {}
    return {
        "enabled": raw.get("enabled", False) is True,
        "bindings": {
            action: list(dict.fromkeys(portable(key) for key in keys
                                      if isinstance(key, str) and 0 < len(key) <= 80))
            for action, keys in bindings.items()
            if action in KEYBOARD_ACTIONS and isinstance(keys, list)
        },
    }


def action_label(action, language):
    from core.key_simulator import ACTIONS
    return translate_action_label(language, ACTIONS.get(action, {}).get("label", action))


class KeyboardService(QObject):
    changed = Signal()
    failed = Signal(str)

    def __init__(self, value, callback, writer, local_store, registrar=None, parent=None):
        super().__init__(parent)
        self.value = keyboard_config({"keyboard_shortcuts": value})
        self.callback, self.writer, self.local_store = callback, writer, local_store
        self.registrar = registrar or GlobalScreenshotKeys(self.dispatch, allowed_actions=KEYBOARD_ACTIONS)
        self.dialog = None
        self.error = ""
        self.language = "en"
        self._suspended = 0
        self._closed = False

    @property
    def effective(self):
        return self.value["bindings"] if self.value["enabled"] else {}

    def validate(self, value, local=None):
        validate_binding_counts(value["bindings"])
        used = {}
        local = self.local_store() if local is None else local
        local_keys = set()
        if local is not False:
            local_keys = {key for name in COMMANDS for key in local.keys(name)}
            local_keys.update(key for keys in local.value.get("pin_keys", {"cancel": ["Esc"]}).values()
                              for key in keys)
        for action, keys in value["bindings"].items():
            for key in keys:
                try:
                    native_key(key)
                except ValueError as error:
                    raise ShortcutError("invalid", key=key, action=action) from error
                if key in used and used[key] != action:
                    raise ShortcutError("conflict", key=key, action=used[key])
                if key in local_keys:
                    raise ShortcutError("scope_conflict", key=key, action=action)
                used[key] = action

    def start(self):
        if self._closed:
            return
        try:
            if self.value["enabled"]:
                self.validate(self.value)
            self.registrar.apply(self.effective)
            self.error = ""
        except Exception as error:
            self.error = error
            self.failed.emit(shortcut_error_text(error, self.language))
        self.changed.emit()

    def dispatch(self, action):
        if not self._closed and not self._suspended and not self.error and self.value["enabled"] and self.value["bindings"].get(action):
            self.callback(action)

    def update(self, value, persist=True, local=None):
        if self._closed:
            raise RuntimeError("Keyboard service is closed")
        value = keyboard_config({"keyboard_shortcuts": value})
        if value["enabled"] or value["bindings"] != self.value["bindings"]:
            self.validate(value, local)
        previous_error = self.error
        previous_live = deepcopy(self.registrar.bindings)
        desired = value["bindings"] if value["enabled"] else {}
        try:
            self.registrar.apply(desired)
            if self._suspended:
                self.registrar.apply({})
            if persist:
                self.writer(value)
        except Exception:
            self.registrar.apply(previous_live)
            self.error = previous_error
            raise
        self.value = value
        self.error = ""
        self.changed.emit()

    def suspend(self):
        if not self._suspended:
            self.registrar.apply({})
        self._suspended += 1

    def resume(self):
        self._suspended = max(0, self._suspended - 1)
        if not self._suspended:
            self.start()

    def close(self):
        self._closed = True
        self.registrar.close()

    def open(self, language):
        self.language = language
        if self.dialog:
            self.dialog.show()
            self.dialog.raise_()
            self.dialog.activateWindow()
            return self.dialog
        self.suspend()
        try:
            self.dialog = KeyboardSettingsDialog(self, language)
            self.dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.dialog.finished.connect(self._dialog_closed)
            self.dialog.show()
        except Exception:
            self.dialog = None
            self.resume()
            raise
        self.changed.emit()
        return self.dialog

    def _dialog_closed(self, _result):
        self.dialog = None
        self.resume()
        self.changed.emit()


class ScreenshotKeysAdapter:
    """Legacy screenshot entry shares the one registry, retaining voice keys."""
    def __init__(self, service):
        self.service = service

    @property
    def bindings(self):
        return {key: deepcopy(value) for key, value in self.service.value["bindings"].items()
                if key in GLOBAL_ACTIONS}

    def apply(self, bindings):
        value = deepcopy(self.service.value)
        value["bindings"] = {
            **{key: keys for key, keys in value["bindings"].items() if key not in GLOBAL_ACTIONS},
            **deepcopy(bindings),
        }
        self.service.update(value, persist=False, local=False)

    def validate_screenshot(self, value):
        from ui.screenshot_preferences import ScreenshotPreferences
        candidate = deepcopy(self.service.value)
        candidate["bindings"] = {
            **{key: keys for key, keys in candidate["bindings"].items() if key not in GLOBAL_ACTIONS},
            **value.get("global_keys", {}),
        }
        self.service.validate(candidate, ScreenshotPreferences(value))

    def suspend(self):
        self.service.suspend()

    def resume(self):
        self.service.resume()


class KeyboardSettingsDialog(QDialog):
    def __init__(self, service, language):
        super().__init__()
        self.service, self.language = service, language
        self.bindings = deepcopy(service.value["bindings"])
        self.t = lambda key: translate_string(language, "keyboard." + key)
        self.setWindowTitle(self.t("dialog"))
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.resize(690, 540)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(8)
        hint = QLabel(self.t("hint").format(limit=MAX_BINDINGS_PER_ACTION))
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.action = QComboBox()
        for key in KEYBOARD_ACTIONS:
            self.action.addItem(action_label(key, language), key)
        fields = QFormLayout()
        self.action_label = QLabel(self.t("function"))
        self.action_label.setBuddy(self.action)
        self.action.setAccessibleName(self.t("function"))
        fields.addRow(self.action_label, self.action)
        root.addLayout(fields)
        self.sequence = QKeySequenceEdit()
        self.sequence.setMaximumSequenceLength(1)
        self.sequence.keySequenceChanged.connect(lambda _: QTimer.singleShot(0, self._placeholder))
        self.sequence.editingFinished.connect(self._placeholder)
        self._placeholder()
        self.sequence_label = QLabel(self.t("combination"))
        self.sequence_label.setBuddy(self.sequence)
        self.sequence.setAccessibleName(self.t("combination"))
        self.sequence.findChild(QLineEdit).setAccessibleName(self.t("combination"))
        self.sequence.setAccessibleDescription(self.t("hint").format(limit=MAX_BINDINGS_PER_ACTION))
        fields.addRow(self.sequence_label, self.sequence)
        row = QHBoxLayout()
        self.add = QPushButton(self.t("add"))
        self.remove = QPushButton(self.t("remove"))
        row.addWidget(self.add)
        row.addWidget(self.remove)
        root.addLayout(row)
        self.list = QListWidget()
        self.list.setAccessibleName(self.t("bindings"))
        root.addWidget(self.list)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color:#b91c1c")
        self.error.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                           | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.error.hide()
        root.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(self.t("save"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.t("cancel"))
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.add.clicked.connect(self.add_binding)
        self.remove.clicked.connect(self.remove_binding)
        self.refresh()

    def _placeholder(self):
        self.sequence.findChild(QLineEdit).setPlaceholderText(self.t("press"))

    def refresh(self):
        self.list.clear()
        for action, keys in self.bindings.items():
            for key in keys:
                item = QListWidgetItem(f"{key}    —    {action_label(action, self.language)}")
                item.setData(Qt.ItemDataRole.UserRole, (action, key))
                self.list.addItem(item)

    def add_binding(self):
        key = portable(self.sequence.keySequence())
        try:
            native_key(key)
        except ValueError:
            self._show_error(self.t("invalid"))
            return
        action = self.action.currentData()
        owner = next((name for name, keys in self.bindings.items() if key in keys and name != action), None)
        if owner:
            self._show_error(self.t("conflict").format(key=key, action=action_label(owner, self.language)))
            return
        candidate = deepcopy(self.bindings)
        candidate.setdefault(action, [])
        if key not in candidate[action]:
            candidate[action].append(key)
        try:
            self.service.validate({"bindings": candidate})
        except ValueError as error:
            self._show_shortcut_error(error)
            return
        self.bindings = candidate
        self.error.clear()
        self.error.hide()
        self.sequence.clear()
        self._placeholder()
        self.refresh()

    def remove_binding(self):
        item = self.list.currentItem()
        if item:
            action, key = item.data(Qt.ItemDataRole.UserRole)
            self.bindings[action].remove(key)
            self.refresh()

    def save(self):
        try:
            self.service.update({**self.service.value, "bindings": self.bindings})
        except Exception as error:
            self._show_shortcut_error(error)
            return
        self.accept()

    def _show_error(self, message, focus=None):
        self.error.setText(message)
        self.error.setAccessibleName(message)
        self.error.show()
        (focus or self.sequence).setFocus(Qt.FocusReason.OtherFocusReason)

    def _show_shortcut_error(self, error):
        focus = self.error
        if isinstance(error, ShortcutError):
            focus = self.list if error.code == "limit" else self.sequence
            action = error.values.get("action")
            if error.code == "limit":
                for row in range(self.list.count()):
                    if self.list.item(row).data(Qt.ItemDataRole.UserRole)[0] == action:
                        self.list.setCurrentRow(row)
                        break
            elif error.values.get("key"):
                if action:
                    self.action.setCurrentIndex(self.action.findData(action))
                self.sequence.setKeySequence(QKeySequence(error.values["key"]))
        self._show_error(self.t("failed").format(
            error=shortcut_error_text(error, self.language)), focus)
