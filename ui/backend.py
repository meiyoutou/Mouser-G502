"""
QML Backend Bridge — connects the QML UI to the engine and config.
Exposes properties, signals, and slots for two-way data binding.
"""

import os
import json
import math
import logging
import re
import shutil
import sys
import threading
import time
import urllib.error
import webbrowser
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QMetaObject, QObject, Property, QTimer, Signal, Slot, Qt, QUrl

from core.accessibility import is_process_trusted
from core.config import (
    BUTTON_NAMES, CONFIG_DIR, CONFIG_FILE,
    ConfigImportError,
    export_user_config, import_user_config,
    load_config, save_config, get_active_mappings,
    PROFILE_BUTTON_NAMES, set_mapping, create_profile, delete_profile,
    get_icon_for_exe, HAPTIC_ELIGIBLE_ACTIONS, set_action_haptic,
    set_button_haptic,
    GESTURE_SWIPE_ACTION, SWIPE_CAPABLE_BUTTONS, GESTURE_SWIPE_DIRECTIONS,
    swipe_direction_keys,
)
from core import app_catalog
from core import g502_onboard
from core.device_layouts import get_device_layout, get_manual_layout_choices
from core.key_capture import create_super_key_guard
from core.key_registry import (
    ShortcutParseError,
    canonical_shortcut_text,
    is_reserved_risky_shortcut,
    pretty_key_name,
)
from core.logi_devices import (
    DEFAULT_DPI_MAX,
    DEFAULT_DPI_MIN,
    build_evdev_connected_device_info,
    clamp_dpi,
    get_buttons_for_layout,
)
from core.key_simulator import (
    ACTIONS,
    custom_action_label,
    normalize_captured_shortcut_parts,
    valid_custom_key_names,
)
from core.startup import (
    apply_login_startup,
    supports_login_startup,
    sync_from_config as sync_login_startup_from_config,
)
from core.updater import (
    DEFAULT_AUTO_CHECK_INTERVAL_SECONDS,
    DEFAULT_RELEASE_REPO,
    UpdateCheckState,
    check_latest_release,
    is_newer,
)
from core.update_installer import (
    ArchiveRequirements,
    UpdateInstallError,
    WindowsUpdatePlan,
    cleanup_stale_update_state,
    extract_validated_zip,
    fetch_update_manifest_for_release,
    launch_windows_update_helper,
    locate_runtime,
    plan_install_for_platform,
    prepare_downloaded_asset,
    read_update_result,
    same_volume_windows_stage_dir,
    write_windows_update_plan,
)
from core.version import APP_VERSION
from ui.screenshot_common import screenshot_file_path, screenshot_file_paths, screenshots_dir
from ui.locale_manager import translate_action_label, translate_button_label, translate_string


def _action_label(action_id):
    if action_id.startswith("custom:"):
        return custom_action_label(action_id)
    if action_id == GESTURE_SWIPE_ACTION:
        return "Gesture Swipe"
    return ACTIONS.get(action_id, {}).get("label", "Do Nothing")


def _augment_with_button_gesture_keys(eff):
    """Add the Gesture Swipe keys (four ``<btn>_<direction>`` swipe keys plus the
    ``<btn>_tap`` key) for each swipe-capable button the device exposes, so the
    gesture editor can read and write them. ``None`` passes through."""
    if eff is None:
        return None
    eff_set = set(eff)
    ordered = list(eff)
    for btn in SWIPE_CAPABLE_BUTTONS:
        if btn in eff_set:
            for key in (f"{btn}_tap", *swipe_direction_keys(btn)):
                if key not in eff_set:
                    eff_set.add(key)
                    ordered.append(key)
    return tuple(ordered)


def _ordered_known_keys(effective_keys, known_names):
    """Return known button keys in the device/layout order when one is known."""
    if effective_keys is None:
        return list(known_names.keys())
    result = []
    seen = set()
    for key in effective_keys:
        if key in known_names and key not in seen:
            result.append(key)
            seen.add(key)
    return result


def _qt_shortcut_modifier_name(name):
    """Return the raw Qt semantic name for a modifier."""
    return (name or "").strip().lower()


def _qt_enum_int(value):
    """Coerce Qt enum and flag values from QML into plain integers."""
    if hasattr(value, "value"):
        return int(value.value)
    return int(value)


def _qt_shortcut_key_name(key, text=""):
    """Translate a Qt key value into a raw Qt semantic shortcut name."""
    key = _qt_enum_int(key)
    text = text or ""

    if key == _qt_enum_int(Qt.Key_Shift):
        return "shift"
    if key == _qt_enum_int(Qt.Key_Control):
        return "ctrl"
    if key == _qt_enum_int(Qt.Key_Alt):
        return "alt"
    if key == _qt_enum_int(Qt.Key_Meta):
        return "super"
    if key == _qt_enum_int(Qt.Key_Escape):
        return "esc"
    if key == _qt_enum_int(Qt.Key_Tab):
        return "tab"
    if key == _qt_enum_int(Qt.Key_Space):
        return "space"
    if key in (_qt_enum_int(Qt.Key_Return), _qt_enum_int(Qt.Key_Enter)):
        return "enter"
    if key == _qt_enum_int(Qt.Key_Backspace):
        return "backspace"
    if key == _qt_enum_int(Qt.Key_Delete):
        return "delete"
    if key == _qt_enum_int(Qt.Key_Left):
        return "left"
    if key == _qt_enum_int(Qt.Key_Right):
        return "right"
    if key == _qt_enum_int(Qt.Key_Up):
        return "up"
    if key == _qt_enum_int(Qt.Key_Down):
        return "down"
    if key == _qt_enum_int(Qt.Key_Home):
        return "home"
    if key == _qt_enum_int(Qt.Key_End):
        return "end"
    if key == _qt_enum_int(Qt.Key_PageUp):
        return "pageup"
    if key == _qt_enum_int(Qt.Key_PageDown):
        return "pagedown"
    if key == _qt_enum_int(Qt.Key_Insert):
        return "insert"

    for n in range(1, 25):
        qt_key = getattr(Qt, f"Key_F{n}", None)
        if qt_key is not None and key == _qt_enum_int(qt_key):
            return f"f{n}"

    if _qt_enum_int(Qt.Key_A) <= key <= _qt_enum_int(Qt.Key_Z):
        return chr(ord("a") + (key - _qt_enum_int(Qt.Key_A)))
    if _qt_enum_int(Qt.Key_0) <= key <= _qt_enum_int(Qt.Key_9):
        return chr(ord("0") + (key - _qt_enum_int(Qt.Key_0)))

    if len(text) == 1:
        lowered = text.lower()
        try:
            canonical_shortcut_text(lowered, allow_modifier_only=False)
        except ShortcutParseError:
            pass
        else:
            return lowered
    return ""


def _qt_shortcut_combo(key, modifiers, text=""):
    """Build the stored custom-shortcut string from Qt event parts."""
    modifiers = _qt_enum_int(modifiers)
    parts = []
    if modifiers & _qt_enum_int(Qt.ControlModifier):
        parts.append(_qt_shortcut_modifier_name("ctrl"))
    if modifiers & _qt_enum_int(Qt.ShiftModifier):
        parts.append("shift")
    if modifiers & _qt_enum_int(Qt.AltModifier):
        parts.append("alt")
    if modifiers & _qt_enum_int(Qt.MetaModifier):
        parts.append(_qt_shortcut_modifier_name("super"))

    key_name = _qt_shortcut_key_name(key, text)
    return normalize_captured_shortcut_parts(parts, key_name)


def _open_url(url: str) -> bool:
    """Open a URL without importing QtGui during backend module import."""
    if not url:
        return False
    qurl = QUrl(url)
    try:
        from PySide6.QtGui import QDesktopServices

        if QDesktopServices.openUrl(qurl):
            return True
    except Exception:
        pass
    return bool(webbrowser.open(qurl.toString()))


def _update_install_enabled() -> bool:
    value = os.environ.get("MOUSER_ENABLE_UPDATE_INSTALL", "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _normalize_directory_path(path: str) -> str:
    expanded = os.path.expanduser((path or "").strip())
    if not expanded:
        return ""
    if sys.platform == "linux":
        return os.path.realpath(expanded)
    return os.path.normpath(expanded)


class Backend(QObject):
    """QML-exposed backend that bridges the engine and configuration."""

    # ── Signals ────────────────────────────────────────────────
    mappingsChanged = Signal()
    settingsChanged = Signal()
    speechSettingsChanged = Signal()
    speechPendingChanged = Signal()
    speechLevelChanged = Signal()
    _speechPackPhase = Signal(str, str)
    _speechMicrophonesFinished = Signal(object)
    _speechPackProgress = Signal(int)
    _speechPackFinished = Signal(object)
    profilesChanged = Signal()
    activeProfileChanged = Signal()
    statusMessage = Signal(str)
    dpiFromDevice = Signal(int)
    smartShiftChanged = Signal()
    mouseConnectedChanged = Signal()
    hidFeaturesReadyChanged = Signal()
    batteryLevelChanged = Signal()
    batteryChargingChanged = Signal()
    batteryUpdatedChanged = Signal()
    debugLogChanged = Signal()
    debugEventsEnabledChanged = Signal()
    gestureStateChanged = Signal()
    gestureRecordsChanged = Signal()
    deviceInfoChanged = Signal()
    deviceInventoryChanged = Signal()
    deviceLayoutChanged = Signal()
    hapticChanged = Signal()
    forceSensingChanged = Signal()
    knownAppsChanged = Signal()
    updateAvailable = Signal(str, str)
    updateInstallChanged = Signal()
    superKeyHeldChanged = Signal()
    g502OnboardChanged = Signal()
    userConfigImported = Signal(str)
    inputModulesChanged = Signal()

    # Internal cross-thread signals
    _profileSwitchRequest = Signal(str)
    _dpiReadRequest = Signal(int)
    _connectionChangeRequest = Signal(bool)
    _batteryChangeRequest = Signal(int, bool)
    _debugMessageRequest = Signal(str)
    _gestureEventRequest = Signal(object)
    _smartShiftReadRequest = Signal()
    _statusMessageRequest = Signal(str)
    _updateAvailableRequest = Signal(str, str, bool, object)
    _updateCheckFinishedRequest = Signal(bool, bool, object)
    _updateInstallStateRequest = Signal(str, str, bool)
    _updateInstallProgressRequest = Signal(int)
    _showRingRequest = Signal(list, bool)
    _hideRingRequest = Signal()
    _superKeyHeldRequest = Signal(bool)

    def __init__(self, engine=None, parent=None, root_dir=None):
        super().__init__(parent)
        self._engine = engine
        self._mouse_runtime = None
        self._keyboard_service = None
        self._keyboard_action_error = ""
        self._root_dir = root_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self._cfg = load_config()
        self._mouse_connected = False
        self._device_display_name = "Logitech mouse"
        self._connected_device_key = ""
        self._device_layout_override_key = ""
        self._device_layout = get_device_layout("generic_mouse")
        self._device_dpi_min = DEFAULT_DPI_MIN
        self._device_dpi_max = DEFAULT_DPI_MAX
        self._connected_device_source = ""
        self._connected_device_transport = ""
        self._device_inventory_snapshot = {"devices": [], "receivers": [], "status": "idle", "selected": ""}
        self._battery_level = -1
        self._battery_charging = False
        self._battery_updated_at = None
        self._battery_stale = False
        self._hid_features_ready = False
        self._debug_lines = []
        self._debug_events_enabled = bool(
            self._cfg.get("settings", {}).get("debug_mode", False)
        )
        from core.log_setup import set_debug_logging
        set_debug_logging(self._debug_events_enabled)
        self._record_mode = False
        self._gesture_records = []
        self._gesture_active = False
        self._gesture_move_seen = False
        self._gesture_move_source = ""
        self._gesture_move_dx = 0
        self._gesture_move_dy = 0
        self._gesture_status = "Idle"
        self._current_attempt = None
        self._pending_smart_shift_state = None  # thread-safe staging area
        self._effective_supported_buttons = None  # set by _apply_device_layout
        self._connected_device_refresh_pending = False
        self._connected_device_refresh_attempts = 0
        self._latest_update_url = ""
        self._latest_update_version = ""
        self._update_check_in_progress = False
        self._update_install_status = "idle"
        self._update_install_message = ""
        self._update_install_can_install = False
        self._update_install_progress = 0
        self._update_cancel = threading.Event()
        self._pending_update_plan = None
        self._pending_update_plan_path = None
        self._pending_update_helper_dir = None
        self._g502_onboard_busy = False
        self._update_state = UpdateCheckState.from_dict(
            self._cfg.get("settings", {}).get("update_check_state", {})
        )
        self._super_key_guard = None    # created on first shortcut recording
        self._super_key_held = False
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(DEFAULT_AUTO_CHECK_INTERVAL_SECONDS * 1000)
        self._update_timer.timeout.connect(lambda: self._startUpdateCheck(manual=False))
        self._battery_age_timer = QTimer(self)
        self._battery_age_timer.setInterval(60 * 1000)
        self._battery_age_timer.timeout.connect(self._emitBatteryAgeTick)
        self._device_inventory_timer = QTimer(self)
        self._device_inventory_timer.setInterval(500)
        self._device_inventory_timer.timeout.connect(self._refreshDeviceInventorySnapshot)
        self._frontend_visible = False
        self.settingsChanged.connect(self.deviceInventoryChanged.emit)
        self.settingsChanged.connect(self.deviceInfoChanged.emit)
        self.settingsChanged.connect(self.speechSettingsChanged.emit)
        self._speechPackProgress.connect(self._updateSpeechPackProgress, Qt.QueuedConnection)
        self._speechPackFinished.connect(self._finishSpeechPackInstall, Qt.QueuedConnection)
        self._speechPackPhase.connect(self._updateSpeechInstallPhase, Qt.QueuedConnection)
        self._speechMicrophonesFinished.connect(self._finishSpeechMicrophones, Qt.QueuedConnection)

        # Lazily-computed list snapshots for QML bindings. Every read of a
        # ``@Property(list, ...)`` returns the cached value until the
        # property's notify signal (or a structurally-dependent signal)
        # fires and clears it. Without these caches QML repaints rebuild
        # the lists on every binding evaluation -- profiles re-runs
        # ``app_catalog`` lookups, knownApps walks the catalog, etc.
        self._buttons_cache: list | None = None
        self._profiles_cache: list | None = None
        self._known_apps_cache: list | None = None
        self._action_categories_cache: list | None = None
        self._all_actions_cache: list | None = None

        # Cross-thread signal connections
        self._profileSwitchRequest.connect(
            self._handleProfileSwitch, Qt.QueuedConnection)
        self._dpiReadRequest.connect(
            self._handleDpiRead, Qt.QueuedConnection)
        self._connectionChangeRequest.connect(
            self._handleConnectionChange, Qt.QueuedConnection)
        self._batteryChangeRequest.connect(
            self._handleBatteryChange, Qt.QueuedConnection)
        self._debugMessageRequest.connect(
            self._handleDebugMessage, Qt.QueuedConnection)
        self._gestureEventRequest.connect(
            self._handleGestureEvent, Qt.QueuedConnection)
        self._smartShiftReadRequest.connect(
            self._handleSmartShiftRead, Qt.QueuedConnection)
        self._statusMessageRequest.connect(
            self._handleStatusMessage, Qt.QueuedConnection)
        self._updateAvailableRequest.connect(
            self._handleUpdateAvailable, Qt.QueuedConnection)
        self._updateCheckFinishedRequest.connect(
            self._handleUpdateCheckFinished, Qt.QueuedConnection)
        self._updateInstallStateRequest.connect(
            self._handleUpdateInstallState, Qt.QueuedConnection)
        self._updateInstallProgressRequest.connect(
            self._handleUpdateInstallProgress, Qt.QueuedConnection)
        self._showRingRequest.connect(
            self._handleShowRing, Qt.QueuedConnection)
        self._hideRingRequest.connect(
            self._handleHideRing, Qt.QueuedConnection)
        self._superKeyHeldRequest.connect(
            self._handleSuperKeyHeld, Qt.QueuedConnection)

        # Safety net: never leave the shortcut-recording keyboard hook
        # installed if the app quits while the capture dialog is open.
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.endShortcutCapture)

        self._ring_overlay = None  # created lazily on first show
        self._ring_visible = False  # thread-safe flag (avoids Qt isVisible() off main thread)
        self._ring_edit_profile = ""  # profile targeted by the ring editor (per-app mode)

        # List-property cache invalidation. Each notify signal maps to the
        # subset of caches that depends on it; reads after the next emit
        # rebuild lazily.
        self.mappingsChanged.connect(self._invalidate_buttons_cache)
        self.profilesChanged.connect(self._invalidate_profiles_cache)
        self.activeProfileChanged.connect(self._invalidate_profiles_cache)
        self.knownAppsChanged.connect(self._invalidate_known_apps_cache)
        self.deviceLayoutChanged.connect(self._invalidate_device_dependent_caches)

        # Wire engine callbacks (also used after leaving keyboard-only mode).
        self.attach_mouse_engine(engine)
        if supports_login_startup():
            try:
                sync_login_startup_from_config(self.startAtLogin)
            except Exception as exc:
                print(f"[startup] Failed to sync desktop integration: {exc}", file=sys.stderr)
                if self.startAtLogin:
                    self._cfg.setdefault("settings", {})["start_at_login"] = False
                    try:
                        save_config(self._cfg)
                    except Exception as save_exc:
                        print(
                            "[startup] Failed to save start-at-login recovery state: "
                            f"{save_exc}",
                            file=sys.stderr,
                        )
                    self.settingsChanged.emit()
                    self._emit_status_key(
                        "status.start_login_enable_failed",
                        "Start at login could not be enabled. Please try again.",
                    )
        else:
            self._cfg.setdefault("settings", {})["start_at_login"] = False
        self._sync_connected_device_info()
        self._configureUpdateChecks()
        self._consumeUpdateResultMarker()
        self._cleanupStaleUpdatePreparation()

    def attach_mouse_engine(self, engine):
        self._engine = engine
        if engine:
            engine.set_profile_change_callback(self._onEngineProfileSwitch)
            engine.set_dpi_read_callback(self._onEngineDpiRead)
            engine.set_connection_change_callback(self._onEngineConnectionChange)
            if hasattr(engine, "set_battery_callback"):
                engine.set_battery_callback(self._onEngineBatteryRead)
            if hasattr(engine, "set_debug_callback"):
                engine.set_debug_callback(self._onEngineDebugMessage)
            if hasattr(engine, "set_gesture_event_callback"):
                engine.set_gesture_event_callback(self._onEngineGestureEvent)
            if hasattr(engine, "set_smart_shift_read_callback"):
                engine.set_smart_shift_read_callback(self._onEngineSmartShiftRead)
            if hasattr(engine, "set_status_callback"):
                engine.set_status_callback(self._onEngineStatusMessage)
            if hasattr(engine, "set_debug_enabled"):
                engine.set_debug_enabled(self.debugMode)
            if hasattr(engine, "set_ring_show_callback"):
                engine.set_ring_show_callback(self._onEngineShowRing)
                engine.set_ring_hide_callback(self._onEngineHideRing)
                engine.set_ring_sector_callback(self._getRingCurrentSector)
            if hasattr(engine, "set_ring_move_callback"):
                engine.set_ring_move_callback(self._onEngineRingMove)
            self._mouse_connected = bool(getattr(engine, "device_connected", False))
            self._hid_features_ready = bool(
                getattr(engine, "hid_features_ready", False)
            )
        else:
            self._handleHideRing()
            self._handleConnectionChange(False)
            self._device_inventory_timer.stop()
        self._sync_connected_device_info()
        self.mouseConnectedChanged.emit()
        self.hidFeaturesReadyChanged.emit()
        self.inputModulesChanged.emit()

    def _language(self):
        lang = self._cfg.get("settings", {}).get("language", "en")
        return lang if lang in ("en", "zh_CN", "zh_TW") else "en"

    def _tr(self, key, default=None, **values):
        text = translate_string(self._language(), key, default)
        if values:
            try:
                return text.format(**values)
            except Exception:
                return text
        return text

    def _tr_action_label(self, label):
        translated = translate_action_label(self._language(), label)
        if translated != label:
            return translated
        return translate_button_label(self._language(), label)

    def _emit_status_key(self, key, default=None, **values):
        self.statusMessage.emit(self._tr(key, default, **values))

    def speech_to_text_settings(self):
        """Return speech-to-text settings with the active UI language attached."""
        settings = dict(
            self._cfg.get("settings", {}).get("speech_to_text", {}) or {}
        )
        settings["ui_language"] = self._language()
        settings["models_installing"] = self.speechModelInstalling
        return settings

    @Property("QVariantMap", notify=speechSettingsChanged)
    def speechSettings(self):
        from core.speech_session import SPEECH_DEFAULTS
        return {**SPEECH_DEFAULTS, **self.speech_to_text_settings()}

    @Property("QVariantMap", notify=speechSettingsChanged)
    def speechRuntime(self):
        from ui.speech_to_text import describe_runtime
        return describe_runtime(self.speech_to_text_settings())

    @Property(list, notify=speechSettingsChanged)
    def speechModels(self):
        from core.speech_models import catalog_status
        from core.speech_components import assets_catalog
        items = catalog_status()
        installed = {item["id"]: item["installed"] and item["vad_installed"] for item in items}
        try:
            assets = assets_catalog()
        except ValueError:
            assets = {}
        result = []
        for item in items:
            needed = (["runtime"] if not self.speechRuntime["enabled"] else [])
            if not installed[item["id"]]:
                needed.append(item["id"])
            if self.speechSettings["preview_enabled"] and item["id"] != "zipformer" and not installed.get("zipformer"):
                needed.append("zipformer")
            size = self._tr("speech.model_size", size=round(item["bytes"] / (1024 * 1024)))
            if assets:
                size += " · " + self._tr("speech.download_size", size=round(sum(assets[key]["size"] for key in needed) / (1024 * 1024)))
            result.append({**item, "note": self._tr(item["note"]), "size": size})
        return result

    @Property(bool, notify=speechSettingsChanged)
    def speechModelInstalling(self):
        return getattr(self, "_speech_model_installing", False)

    @Property(int, notify=speechSettingsChanged)
    def speechModelInstallProgress(self):
        return getattr(self, "_speech_model_install_progress", 0)

    @Property(str, notify=speechSettingsChanged)
    def speechInstallMessage(self):
        from core.speech_models import CATALOG
        phase, item = getattr(self, "_speech_install_phase", ("idle", ""))
        if phase == "failed" and getattr(self, "_speech_install_error", ""):
            return self._tr("speech.install_failed", error=self._speech_install_error)
        name = self._tr("speech.component") if item == "runtime" else CATALOG.get(item, {}).get("name", "")
        return self._tr("speech.phase_" + phase, name=name)

    @Property(bool, constant=True)
    def speechDownloadSupported(self):
        import platform
        return sys.platform == "win32" and platform.machine().lower() in {"amd64", "x86_64"}

    @Slot(str, str)
    def _updateSpeechInstallPhase(self, phase, item):
        self._speech_install_phase = (phase, item)
        self.speechSettingsChanged.emit()

    @Slot(str, bool)
    def downloadSpeechModel(self, pack_id, with_preview):
        from core.speech_models import CATALOG
        if pack_id not in CATALOG or self.speechModelInstalling:
            return
        if self.speechBusy:
            self._emit_status_key("speech.stop_before_install", "Stop recording before installing model files.")
            return
        self._speech_model_installing = True
        self._speech_model_install_progress = 0
        self._speech_install_phase = ("download", "runtime")
        self._speech_install_error = ""
        self._speech_install_cancel = threading.Event()
        self.speechSettingsChanged.emit()
        def install():
            from core.speech_components import install_selection
            try:
                install_selection(pack_id, bool(with_preview), cancel_event=self._speech_install_cancel,
                    progress=self._speechPackProgress.emit, phase=self._speechPackPhase.emit)
                result = {"ok": True, "selection": pack_id}
            except Exception as error:
                result = {"ok": False, "error": str(error), "code": getattr(error, "code", str(error))}
                logging.getLogger(__name__).error("Speech selection installation failed code=%s reason=%s", result["code"], result["error"])
            self._speechPackFinished.emit(result)
        threading.Thread(target=install, name="MouserSpeechDownload", daemon=True).start()

    @Slot()
    def cancelSpeechDownload(self):
        cancel = getattr(self, "_speech_install_cancel", None)
        if self.speechModelInstalling and cancel is not None:
            cancel.set()
            self._speech_install_phase = ("cancelling", "")
            self.speechSettingsChanged.emit()

    @Slot(int)
    def _updateSpeechPackProgress(self, value):
        if value == self.speechModelInstallProgress:
            return
        self._speech_model_install_progress = value
        self.speechSettingsChanged.emit()

    @Slot(object)
    def _finishSpeechPackInstall(self, result):
        self._speech_model_installing = False
        self._speech_install_phase = ("done" if result.get("ok") else "failed", "")
        self.speechSettingsChanged.emit()
        if result.get("ok"):
            if result.get("selection"):
                self.useSpeechModel(result["selection"])
                self.refreshSpeechMicrophones()
            self._emit_status_key("speech.install_done", "Model installed. Existing shortcuts and model choices were not changed.")
        else:
            code = result.get("code", "")
            if code == "cancelled":
                self._speech_install_phase = ("cancelled", "")
                self._emit_status_key("speech.phase_cancelled")
            else:
                known = {"network", "checksum", "size", "disk", "platform", "catalog", "url", "archive", "busy", "local"}
                error = self._tr("speech.error_" + code) if code in known else result.get("error", "")
                if code == "network" and result.get("error"):
                    error += " (" + result["error"] + ")"
                self._speech_install_error = error
                self._emit_status_key("speech.install_failed", "Model installation failed: {error}", error=error)
            self.speechSettingsChanged.emit()

    @Slot()
    def installSpeechModelPack(self):
        from core.speech_models import install_pack, runtime_enabled
        from PySide6.QtWidgets import QFileDialog
        if self.speechModelInstalling:
            return
        if self.speechBusy:
            self._emit_status_key("speech.stop_before_install", "Stop recording before installing model files.")
            return
        path, _ = QFileDialog.getOpenFileName(None, self._tr("speech.install_pack"), "", "Mouser model pack (*.zip)")
        if not path:
            return
        # Native file dialogs run a nested event loop; a mouse shortcut could
        # have started recording while the picker was open.
        if self.speechBusy or self.speechModelInstalling:
            self._emit_status_key("speech.stop_before_install", "Stop recording before installing model files.")
            return
        self._speech_model_installing = True
        self._speech_install_cancel = None  # Manual ZIP installation is atomic.
        self._speech_model_install_progress = 0
        self._speech_install_error = ""
        self._speech_install_phase = ("install", "")
        self.speechSettingsChanged.emit()
        def install():
            try:
                install_pack(path, progress=self._speechPackProgress.emit)
                result = {"ok": True}
            except Exception as error:
                result = {"ok": False, "error": str(error)}
                logging.getLogger(__name__).error("Speech offline installation failed reason=%s", result["error"])
            self._speechPackFinished.emit(result)
        threading.Thread(target=install, name="MouserModelInstall", daemon=True).start()

    @Slot()
    def openSpeechModelDirectory(self):
        from core.speech_models import model_directory
        from PySide6.QtGui import QDesktopServices
        directory = model_directory()
        directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    @Slot(str)
    def useSpeechModel(self, pack_id):
        from core.speech_models import catalog_status, find_model, STREAMING_MODEL, pack_paths
        status = catalog_status()
        item = next((item for item in status if item["id"] == pack_id), None)
        if not item or not item["installed"] or not item["vad_installed"]:
            self._emit_status_key("speech.install_help", "Install a model pack in Voice settings first. No microphone has been opened.")
            return
        settings = self._cfg.setdefault("settings", {}).setdefault("speech_to_text", {})
        settings["engine"] = item["engine"]
        settings[{"sensevoice": "sense_voice_model_path", "zipformer": "sherpa_model_path",
                  "whisper-small": "model_path"}[pack_id]] = ""
        settings["vad_model_path"] = ""
        # Selecting an installed catalog model should not retain a broken
        # preview path from an older portable folder. Keep valid custom paths.
        preview = next((entry for entry in status if entry["id"] == "zipformer"), None)
        if pack_id != "zipformer" and settings.get("preview_enabled", True) and preview and preview["installed"]:
            required = [name.split("/", 1)[1] for name in pack_paths("zipformer") if "/" in name]
            if find_model(STREAMING_MODEL, str(settings.get("sherpa_model_path") or ""), required) is None:
                settings["sherpa_model_path"] = ""
        if pack_id == "whisper-small":
            settings.update(model="small", model_path="")
        save_config(self._cfg)
        self.speechSettingsChanged.emit()

    @Property(str, notify=speechSettingsChanged)
    def speechActiveModel(self):
        return getattr(self, "_speech_active_model", "")

    @Property(bool, notify=speechSettingsChanged)
    def speechBusy(self):
        return getattr(self, "_speech_busy", False)

    @Slot(bool)
    def updateSpeechBusy(self, busy):
        self._speech_busy = busy
        self.speechSettingsChanged.emit()

    @Slot(str)
    def updateSpeechActiveModel(self, name):
        self._speech_active_model = name
        self.speechSettingsChanged.emit()

    @Property(float, notify=speechLevelChanged)
    def speechAudioLevel(self):
        return getattr(self, "_speech_audio_level", 0.0)

    @Slot(float)
    def updateSpeechAudioLevel(self, level):
        self._speech_audio_level = max(0.0, min(1.0, level))
        self.speechLevelChanged.emit()

    @Property(list, notify=speechSettingsChanged)
    def speechMicrophones(self):
        microphones = getattr(self, "_speech_microphones", [{"key": "", "name": ""}])
        return [{**item, "name": item["name"] or self._tr("speech.system_microphone", "System default microphone")}
                for item in microphones]

    @Property(str, notify=speechPendingChanged)
    def speechPendingText(self):
        return getattr(self, "_speech_pending_text", "")

    @Slot(str)
    def updateSpeechPendingText(self, text):
        self._speech_pending_text = text
        self.speechPendingChanged.emit()

    @Slot()
    def copySpeechPendingText(self):
        if self.speechPendingText:
            self.copyToClipboard(self.speechPendingText)
            self._emit_status_key("speech.pending_copied", "Unsubmitted voice text copied.")

    @Slot()
    def requestSpeechTest(self):
        if self.speechModelInstalling:
            return
        from core.key_simulator import request_speech_action
        request_speech_action("speech_to_text")

    @Slot()
    def refreshSpeechMicrophones(self):
        from core.speech_models import runtime_enabled
        if not runtime_enabled():
            self._speech_microphones = [{"key": "", "name": ""}]
            self.speechSettingsChanged.emit()
            return
        if getattr(self, "_speech_microphones_refreshing", False):
            return
        self._speech_microphones_refreshing = True
        def query():
            from core.speech_client import SpeechClient
            client = SpeechClient()
            try:
                result = {"ok": True, "devices": client.query("devices")["devices"]}
            except Exception:
                result = {"ok": False, "devices": [{"key": "", "name": ""}]}
            finally:
                client.close()
            self._speechMicrophonesFinished.emit(result)
        threading.Thread(target=query, name="MouserMicrophones", daemon=True).start()

    @Slot(object)
    def _finishSpeechMicrophones(self, result):
        self._speech_microphones_refreshing = False
        self._speech_microphones = result["devices"]
        if not result.get("ok"):
            self._emit_status_key("speech.microphones_unavailable", "Microphone list is unavailable.")
        self.speechSettingsChanged.emit()

    @Slot(str, "QVariant")
    def setSpeechSetting(self, key, value):
        from core.speech_session import SPEECH_DEFAULTS
        allowed = {"engine", "model", "language", "microphone", "preview_enabled", "auto_paste",
                   "silence_stop_seconds", "vad_threshold", "custom_words", "corrections", "corrections_enabled", "model_path"}
        if key not in allowed:
            return
        enums = {"engine": {"auto", "sense_voice", "sherpa_onnx_streaming", "faster_whisper"},
                 "model": {"small", "medium", "large-v3-turbo"},
                 "language": {"zh", "en", "yue", "ja", "ko", "auto", "follow_ui"}}
        if key in enums and value not in enums[key]:
            return
        if key in {"silence_stop_seconds", "vad_threshold"}:
            try:
                value = float(value)
                if not math.isfinite(value):
                    return
                lower, upper = (0.1, 3.0) if key == "silence_stop_seconds" else (0.01, 0.99)
                value = max(lower, min(upper, value))
            except (TypeError, ValueError):
                return
        elif isinstance(SPEECH_DEFAULTS.get(key), bool):
            value = bool(value)
        elif not isinstance(value, str) or len(value) > 12000:
            return
        settings = self._cfg.setdefault("settings", {}).setdefault("speech_to_text", {})
        settings[key] = value
        if key == "model":
            settings["model_path"] = ""
        save_config(self._cfg)
        self.speechSettingsChanged.emit()

    @Slot(str, str)
    def setSpeechVocabulary(self, words, rules):
        if len(words) > 12000 or len(rules) > 12000:
            return
        settings = self._cfg.setdefault("settings", {}).setdefault("speech_to_text", {})
        settings.update(custom_words=words, corrections=rules)
        save_config(self._cfg)
        self.speechSettingsChanged.emit()
        self._emit_status_key("speech.words_saved", "Vocabulary and correction rules saved.")

    @Slot()
    def chooseSpeechModelFolder(self):
        from PySide6.QtWidgets import QFileDialog
        path = QFileDialog.getExistingDirectory(None, self._tr("speech.choose_model", "Choose local Whisper model folder"))
        if path:
            if not (Path(path) / "model.bin").is_file() or not (Path(path) / "config.json").is_file():
                self._emit_status_key("speech.invalid_model", "This is not a faster-whisper model folder.")
                return
            self.setSpeechSetting("model_path", path)

    @Slot()
    def copyDiagnosticInfo(self):
        parts = [self.dumpDeviceInfo(), self.debugLog, self.gestureRecords]
        self.copyToClipboard("\n\n".join(part for part in parts if part))
        self._emit_status_key("mouse.diagnostics_copied", "Diagnostics copied. Check personal information before sharing.")

    def _battery_updated_text(self):
        if self._battery_updated_at is None:
            return self._tr("mouse.battery_unknown", "Unknown")
        elapsed_s = max(0, int(time.time() - float(self._battery_updated_at)))
        minutes = elapsed_s // 60
        if minutes <= 0:
            return self._tr("mouse.battery_just_now", "just now")
        return self._tr(
            "mouse.battery_minutes_ago",
            "{minutes} min ago",
            minutes=minutes,
        )

    def _syncBatteryAgeTimer(self):
        if (
            self._battery_level >= 0
            and self._battery_updated_at is not None
        ):
            if not self._battery_age_timer.isActive():
                self._battery_age_timer.start()
        elif self._battery_age_timer.isActive():
            self._battery_age_timer.stop()

    def _emitBatteryAgeTick(self):
        if self._battery_level >= 0 and self._battery_updated_at is not None:
            self.batteryUpdatedChanged.emit()
        else:
            self._syncBatteryAgeTimer()

    def _set_battery_stale(self, stale):
        stale = bool(stale and self._battery_level >= 0)
        if stale == self._battery_stale:
            return
        self._battery_stale = stale
        self.batteryUpdatedChanged.emit()

    def _clear_battery_state(self):
        level_changed = self._battery_level != -1
        charging_changed = self._battery_charging
        meta_changed = (
            self._battery_updated_at is not None
            or self._battery_stale
        )
        if not (level_changed or charging_changed or meta_changed):
            return
        self._battery_level = -1
        self._battery_charging = False
        self._battery_updated_at = None
        self._battery_stale = False
        self._syncBatteryAgeTimer()
        if level_changed:
            self.batteryLevelChanged.emit()
        if charging_changed:
            self.batteryChargingChanged.emit()
        self.batteryUpdatedChanged.emit()

    def _tr_g502_onboard_error(self, message):
        text = str(message or "")
        if not text:
            return text

        backup_match = re.match(r"(.+)\. Backup was saved at (.+)$", text)
        if backup_match:
            return self._tr(
                "error.g502_onboard.backup_saved_after_error",
                "{error}. Backup was saved at {path}",
                error=self._tr_g502_onboard_error(backup_match.group(1)),
                path=backup_match.group(2),
            )

        exact = {
            "G502 onboard profile descriptor is too short":
                "error.g502_onboard.descriptor_short",
            "Negative sector is invalid":
                "error.g502_onboard.negative_sector",
            "G502 sector length must be a positive multiple of 16":
                "error.g502_onboard.invalid_sector_length",
            "Could not open G502 onboard profile interface":
                "error.g502_onboard.open_interface_failed",
            "Could not determine the active G502 onboard profile":
                "error.g502_onboard.active_profile_unknown",
            "G502 onboard profile directory CRC is invalid; refusing to continue":
                "error.g502_onboard.directory_crc_invalid",
            "No G502 onboard profile headers were found":
                "error.g502_onboard.no_profile_headers",
            "G502 onboard write verification failed; backup was saved but the profile did not read back as expected":
                "error.g502_onboard.write_verify_failed",
            "No G502 onboard backup file was found":
                "error.g502_onboard.no_backup_file",
            "Selected file is not a Mouser G502 onboard backup":
                "error.g502_onboard.invalid_backup_file",
            "Backup contains no G502 onboard sectors":
                "error.g502_onboard.backup_no_sectors",
            "Backup has an invalid G502 sector size":
                "error.g502_onboard.backup_invalid_sector_size",
            "Connected G502 sector size does not match the backup":
                "error.g502_onboard.connected_sector_size_mismatch",
        }
        key = exact.get(text)
        if key:
            return self._tr(key, text)

        patterns = [
            (
                r"Unsupported G502 memory model (0x[0-9A-Fa-f]+)$",
                "error.g502_onboard.unsupported_memory_model",
                "Unsupported G502 memory model {value}",
                ("value",),
            ),
            (
                r"Unsupported G502 profile format (0x[0-9A-Fa-f]+)$",
                "error.g502_onboard.unsupported_profile_format",
                "Unsupported G502 profile format {value}",
                ("value",),
            ),
            (
                r"Unsupported G502 macro format (0x[0-9A-Fa-f]+)$",
                "error.g502_onboard.unsupported_macro_format",
                "Unsupported G502 macro format {value}",
                ("value",),
            ),
            (
                r"Unexpected G502 button count (\d+)$",
                "error.g502_onboard.unexpected_button_count",
                "Unexpected G502 button count {count}",
                ("count",),
            ),
            (
                r"Unexpected G502 sector count (\d+)$",
                "error.g502_onboard.unexpected_sector_count",
                "Unexpected G502 sector count {count}",
                ("count",),
            ),
            (
                r"Unexpected G502 sector size (\d+)$",
                "error.g502_onboard.unexpected_sector_size",
                "Unexpected G502 sector size {size}",
                ("size",),
            ),
            (
                r"HID backend is not available: (.+)$",
                "error.g502_onboard.hid_backend_unavailable",
                "HID backend is not available: {error}",
                ("error",),
            ),
            (
                r"No supported G502 HERO HID\+\+ interface was found \(expected ([^)]+)\)$",
                "error.g502_onboard.no_supported_interface",
                "No supported G502 HERO HID++ interface was found (expected {device})",
                ("device",),
            ),
            (
                r"Could not open G502 onboard profile interface: (.+)$",
                "error.g502_onboard.open_interface_failed_detail",
                "Could not open G502 onboard profile interface: {error}",
                ("error",),
            ),
            (
                r"HID\+\+ request timed out for feature=(0x[0-9A-Fa-f]+) function=([^ ]+) params=\[(.*)\]$",
                "error.g502_onboard.hidpp_timeout",
                "HID++ request timed out for feature={feature} function={function} params=[{params}]",
                ("feature", "function", "params"),
            ),
            (
                r"Active G502 profile sector (0x[0-9A-Fa-f]+) was not backed up$",
                "error.g502_onboard.active_sector_not_backed_up",
                "Active G502 profile sector {sector} was not backed up",
                ("sector",),
            ),
            (
                r"Active G502 profile sector (0x[0-9A-Fa-f]+) has an invalid CRC$",
                "error.g502_onboard.active_sector_crc_invalid",
                "Active G502 profile sector {sector} has an invalid CRC",
                ("sector",),
            ),
            (
                r"Backup sector key (.+) is invalid$",
                "error.g502_onboard.backup_sector_key_invalid",
                "Backup sector key {sector} is invalid",
                ("sector",),
            ),
            (
                r"Backup sector (0x[0-9A-Fa-f]+) is invalid$",
                "error.g502_onboard.backup_sector_invalid",
                "Backup sector {sector} is invalid",
                ("sector",),
            ),
            (
                r"Backup sector (0x[0-9A-Fa-f]+) contains invalid hex data$",
                "error.g502_onboard.backup_sector_invalid_hex",
                "Backup sector {sector} contains invalid hex data",
                ("sector",),
            ),
            (
                r"Backup sector (0x[0-9A-Fa-f]+) has invalid length$",
                "error.g502_onboard.backup_sector_invalid_length",
                "Backup sector {sector} has invalid length",
                ("sector",),
            ),
            (
                r"Backup sector (0x[0-9A-Fa-f]+) CRC is invalid; refusing to restore$",
                "error.g502_onboard.backup_sector_crc_invalid",
                "Backup sector {sector} CRC is invalid; refusing to restore",
                ("sector",),
            ),
            (
                r"Backup sector (0x[0-9A-Fa-f]+) is outside the connected G502 memory$",
                "error.g502_onboard.backup_sector_outside_memory",
                "Backup sector {sector} is outside the connected G502 memory",
                ("sector",),
            ),
        ]
        for regex, key, default, names in patterns:
            match = re.match(regex, text)
            if match:
                values = dict(zip(names, match.groups()))
                return self._tr(key, default, **values)
        return text

    def _tr_debug_text(self, message):
        text = str(message or "")
        if not text:
            return text
        exact = {
            "Debug mode enabled": "debug.mode_enabled",
            "Debug mode disabled": "debug.mode_disabled",
            "Debug event capture enabled": "debug.events_enabled",
            "Debug event capture paused": "debug.events_paused",
            "Gesture recording enabled": "debug.gesture_recording_enabled",
            "Gesture recording disabled": "debug.gesture_recording_disabled",
            "G502 Raw HID detection is only available on Windows Raw Input.":
                "debug.g502_raw_windows_only",
            "G502 onboard buttons already emit F13-F16 or no supported special actions were found.":
                "debug.g502_onboard_already_unlocked",
            "G502 onboard profile unlocked. DPI/Profile buttons now emit F13-F16 for Mouser to intercept.":
                "debug.g502_onboard_profile_unlocked",
            "G502 onboard backup restored.":
                "debug.g502_onboard_backup_restored",
            "Mouse connected": "debug.mouse_connected",
            "Mouse disconnected": "debug.mouse_disconnected",
        }
        key = exact.get(text)
        if key:
            return self._tr(key, text)
        match = re.match(r"G502 Raw HID detection failed: (.+)$", text)
        if match:
            return self._tr(
                "debug.g502_raw_failed_detail",
                "G502 Raw HID detection failed: {error}",
                error=match.group(1),
            )
        match = re.match(r"G502 onboard backup: (.+)$", text)
        if match:
            return self._tr(
                "debug.g502_onboard_backup_path",
                "G502 onboard backup: {path}",
                path=match.group(1),
            )
        match = re.match(r"G502 onboard unlock: (.+) -> (.+)$", text)
        if match:
            return self._tr(
                "debug.g502_onboard_unlock_mapping",
                "G502 onboard unlock: {label} -> {target_key}",
                label=self._tr_action_label(match.group(1)),
                target_key=match.group(2),
            )
        match = re.match(r"G502 onboard operation failed: (.+)$", text)
        if match:
            return self._tr(
                "debug.g502_onboard_failed_detail",
                "G502 onboard operation failed: {error}",
                error=self._tr_g502_onboard_error(match.group(1)),
            )
        return text

    def _emit_status_text(self, message):
        text = str(message or "")
        if not text:
            return
        exact = {
            "Saved": "status.saved",
            "Profile already exists": "status.profile_exists",
            "Profile created": "status.profile_created",
            "Profile deleted": "status.profile_deleted",
            "Connect a device first": "status.connect_device_first",
            "Unknown layout option": "status.unknown_layout",
            "Experimental layout applied": "status.layout_applied",
            "Layout reset to auto-detect": "status.layout_auto",
            "G502 Raw HID detection unavailable": "status.g502_raw_unavailable",
            "G502 Raw HID detection failed": "status.g502_raw_failed",
            "G502 Raw HID detection started": "status.g502_raw_started",
            "G502 onboard operation is already running": "status.g502_onboard_busy",
            "G502 onboard backup saved": "status.g502_onboard_backup_saved",
            "G502 onboard buttons unlocked": "status.g502_onboard_unlocked",
            "G502 onboard backup restored": "status.g502_onboard_restored",
            "Update check already running": "status.update_check_running",
            "Checking for updates...": "status.checking_updates",
            "Mouser is up to date": "status.up_to_date",
            "Could not check for updates": "status.update_check_failed",
            "Update installed": "status.update_installed",
            "Update is already in progress": "status.update_in_progress",
            "Open the release page to install manually": "status.update_manual",
            "Update is not ready to install": "status.update_not_ready",
            "Choose a valid screenshot folder": "status.choose_screenshot_folder",
            "Start at login is not available on this platform": "status.start_login_unavailable",
            "Start at login could not be enabled. Please try again.": "status.start_login_enable_failed",
            "Start-at-login state is inconsistent; please restart Mouser to recover.": "status.start_login_inconsistent",
            "Start at login enabled": "status.start_login_enabled",
            "Start at login disabled": "status.start_login_disabled",
            "Refreshing battery...": "status.battery_refreshing",
            "Battery refreshed": "status.battery_refreshed",
            "Battery refresh failed": "status.battery_refresh_failed",
            "Mouse listener is reconnecting...": "status.mouse_reconnecting",
            "Mouse reconnect requested": "status.mouse_reconnect_requested",
            "Mouse reconnect failed": "status.mouse_reconnect_failed",
            "Mouse listener is restarting": "status.mouse_listener_restarting",
        }
        if text == "Battery refresh failed":
            self._set_battery_stale(True)
        elif text == "Battery refreshed":
            self._set_battery_stale(False)
        key = exact.get(text)
        if key:
            self._emit_status_key(key, text)
            return
        if text.startswith("Profile: "):
            self._emit_status_key(
                "status.profile_active",
                "Profile: {profile}",
                profile=text.split(": ", 1)[1],
            )
            return
        match = re.match(r"Mouser (.+) is available$", text)
        if match:
            self._emit_status_key(
                "status.update_available",
                "Mouser {version} is available",
                version=match.group(1),
            )
            return
        match = re.match(r"Updated to (.+)$", text)
        if match:
            self._emit_status_key(
                "status.updated_to",
                "Updated to {version}",
                version=match.group(1),
            )
            return
        self.statusMessage.emit(text)

    # ── Properties ─────────────────────────────────────────────

    @Property(list, notify=mappingsChanged)
    def buttons(self):
        """List of button dicts for the active profile, filtered by device.

        Cached -- invalidated by ``mappingsChanged`` (active-profile
        mappings) and ``deviceLayoutChanged`` (effective supported-button
        set). The QML mappings list binds to ``backend.buttons`` and
        re-evaluates on every paint of the row delegate, so without the
        cache this rebuilt a list of ~10 dicts and a per-button
        ``_action_label`` lookup on every frame the user scrolled.
        """
        if self._buttons_cache is None:
            self._buttons_cache = self._compute_buttons()
        return self._buttons_cache

    def _compute_buttons(self):
        mappings = get_active_mappings(self._cfg)
        layout_button_labels = self._device_layout.get("button_labels", {})
        result = []
        idx = 0
        for key in _ordered_known_keys(self._effective_supported_buttons, BUTTON_NAMES):
            name = BUTTON_NAMES[key]
            aid = mappings.get(key, "none")
            idx += 1
            result.append({
                "key": key,
                "name": layout_button_labels.get(key, name),
                "actionId": aid,
                "actionLabel": _action_label(aid),
                "index": idx,
            })
        return result

    def _invalidate_buttons_cache(self) -> None:
        self._buttons_cache = None

    def _invalidate_profiles_cache(self) -> None:
        self._profiles_cache = None

    def _invalidate_known_apps_cache(self) -> None:
        self._known_apps_cache = None

    def _invalidate_device_dependent_caches(self) -> None:
        # ``buttons`` depends on ``_effective_supported_buttons`` and
        # ``actionCategories`` / ``allActions`` depend on the hidden-action
        # filter that is itself derived from the layout. A device swap
        # invalidates all three at once.
        self._buttons_cache = None
        self._action_categories_cache = None
        self._all_actions_cache = None

    def _hidden_actions(self):
        """Return set of action IDs to hide based on effective device buttons."""
        btns = self._effective_supported_buttons
        hidden = set()
        if btns and "mode_shift" not in btns:
            hidden.add("toggle_smart_shift")
            hidden.add("switch_scroll_mode")
        if sys.platform == "darwin":
            hidden.update(("win_d", "task_view"))
        return hidden

    @Property(list, notify=deviceLayoutChanged)
    def actionCategories(self):
        """Actions grouped by category, filtered by device capabilities.

        Cached -- invalidated by ``deviceLayoutChanged``. The grouped
        structure is rebuilt across the whole ``ACTIONS`` registry on
        every read; the QML action picker binds to this property and
        rebuilt it on every focus/visibility change before the cache.
        """
        if self._action_categories_cache is None:
            self._action_categories_cache = self._compute_action_categories()
        return self._action_categories_cache

    def _compute_action_categories(self):
        from collections import OrderedDict
        hidden = self._hidden_actions()
        cats = OrderedDict()
        for aid in sorted(
            ACTIONS,
            key=lambda a: (
                "0" if ACTIONS[a]["category"] == "Other" else "1" + ACTIONS[a]["category"],
                ACTIONS[a]["label"],
            ),
        ):
            if aid in hidden:
                continue
            data = ACTIONS[aid]
            cat = data["category"]
            cats.setdefault(cat, []).append({"id": aid, "label": data["label"]})
        result = [{"category": c, "actions": a} for c, a in cats.items()]
        result.append({"category": "Custom", "actions": [
            {"id": "__custom__", "label": "Custom Shortcut\u2026"}
        ]})
        return result

    @Property(list, notify=deviceLayoutChanged)
    def allActions(self):
        """Flat sorted action list (Do Nothing first), filtered by device.

        Cached -- invalidated by ``deviceLayoutChanged``.
        """
        if self._all_actions_cache is None:
            self._all_actions_cache = self._compute_all_actions()
        return self._all_actions_cache

    def _compute_all_actions(self):
        hidden = self._hidden_actions()
        result = []
        none_data = ACTIONS.get("none")
        if none_data:
            result.append({"id": "none", "label": none_data["label"],
                           "category": "Other"})
        for aid in sorted(
            ACTIONS,
            key=lambda a: (ACTIONS[a]["category"], ACTIONS[a]["label"]),
        ):
            if aid == "none" or aid in hidden:
                continue
            data = ACTIONS[aid]
            result.append({"id": aid, "label": data["label"],
                           "category": data["category"]})
        result.append({"id": "__custom__", "label": "Custom Shortcut\u2026",
                        "category": "Custom"})
        return result

    @Property(list, constant=True)
    def validKeyNames(self):
        """List of valid key names for custom shortcuts."""
        return valid_custom_key_names()

    @Property(int, notify=settingsChanged)
    def dpi(self):
        return self._cfg.get("settings", {}).get("dpi", 1000)

    _DEFAULT_DPI_PRESETS = [800, 1200, 1600, 2400]

    @Property(list, notify=settingsChanged)
    def dpiPresets(self):
        return self._cfg.get("settings", {}).get(
            "dpi_presets", list(self._DEFAULT_DPI_PRESETS)
        )

    @Slot(int, int)
    def setDpiPreset(self, index, value):
        """Set a single DPI preset slot (0-3) to *value*."""
        device = getattr(self._engine, "connected_device", None) if self._engine else None
        clamped = clamp_dpi(value, device)
        presets = list(self._cfg.get("settings", {}).get(
            "dpi_presets", list(self._DEFAULT_DPI_PRESETS)
        ))
        while len(presets) < 4:
            presets.append(self._DEFAULT_DPI_PRESETS[len(presets) % 4])
        if 0 <= index < len(presets):
            presets[index] = clamped
        self._cfg.setdefault("settings", {})["dpi_presets"] = presets
        save_config(self._cfg)
        if self._engine:
            self._engine.cfg = self._cfg
        self.settingsChanged.emit()

    @Property(str, notify=smartShiftChanged)
    def smartShiftMode(self):
        return self._cfg.get("settings", {}).get("smart_shift_mode", "ratchet")

    @Property(bool, notify=smartShiftChanged)
    def smartShiftEnabled(self):
        return bool(self._cfg.get("settings", {}).get("smart_shift_enabled", False))

    @Property(int, notify=smartShiftChanged)
    def smartShiftThreshold(self):
        return int(self._cfg.get("settings", {}).get("smart_shift_threshold", 25))

    @Property(int, notify=smartShiftChanged)
    def scrollForce(self):
        return int(self._cfg.get("settings", {}).get("scroll_force", 50))

    @Property(bool, notify=hidFeaturesReadyChanged)
    def smartShiftSupported(self):
        return self._engine.smart_shift_supported if self._engine else False

    @Property(bool, notify=hidFeaturesReadyChanged)
    def smartShiftForceSupported(self):
        """True only on enhanced SmartShift (0x2111) devices that support scroll_force control."""
        return self._engine.smart_shift_force_supported if self._engine else False

    @Property(bool, notify=deviceLayoutChanged)
    def deviceHasSmartShift(self):
        """Whether the effective device has a mode_shift button (SmartShift)."""
        btns = self._effective_supported_buttons
        return btns is None or "mode_shift" in btns

    @Property(bool, notify=deviceLayoutChanged)
    def deviceHasActionsRing(self):
        """Whether the effective device has an Actions Ring button."""
        btns = self._effective_supported_buttons
        return btns is not None and "actions_ring" in btns

    @Property(bool, notify=mappingsChanged)
    def actionsRingActive(self):
        """Whether the current profile has the ring action assigned to any button."""
        mappings = get_active_mappings(self._cfg)
        return any(
            v == "activate_actions_ring"
            for v in mappings.values() if isinstance(v, str)
        )

    @Property(int, notify=settingsChanged)
    def actionsRingHoldMs(self):
        return int(self._cfg.get("settings", {}).get("actions_ring_hold_ms", 250))

    @Slot(int)
    def setActionsRingHoldMs(self, ms):
        ms = max(1, min(500, ms))
        self._cfg.setdefault("settings", {})["actions_ring_hold_ms"] = ms
        save_config(self._cfg)
        self.settingsChanged.emit()
        if self._engine:
            self._engine.reload_mappings()

    @Property(bool, notify=mappingsChanged)
    def actionsRingUseGlobal(self):
        """True when one shared ring is used for every app (default)."""
        return bool(self._cfg.get("settings", {}).get(
            "actions_ring_use_global", True))

    @Slot(bool)
    def setActionsRingUseGlobal(self, use_global):
        self._cfg.setdefault("settings", {})["actions_ring_use_global"] = bool(use_global)
        save_config(self._cfg)
        self.mappingsChanged.emit()
        if self._engine:
            self._engine.reload_mappings()

    @Property(str, notify=mappingsChanged)
    def ringEditProfile(self):
        """Profile the ring editor targets in per-app mode (defaults to active)."""
        return self._ring_edit_profile or self._cfg.get("active_profile", "default")

    @Slot(str)
    def setRingEditProfile(self, name):
        self._ring_edit_profile = name or ""
        self.mappingsChanged.emit()

    def _ring_slots_target_mappings(self):
        """Mappings dict the ring editor reads/writes in per-app mode (the
        selected profile, falling back to Default), created if absent."""
        name = self._ring_edit_profile or self._cfg.get("active_profile", "default")
        prof = self._cfg.get("profiles", {}).get(name)
        if prof is None:
            prof = self._cfg.get("profiles", {}).setdefault("default", {})
        return prof.setdefault("mappings", {})

    @Property(list, notify=mappingsChanged)
    def actionsRingSlots(self):
        if self.actionsRingUseGlobal:
            return list(self._cfg.get("settings", {}).get("actions_ring_slots", []))
        return list(self._ring_slots_target_mappings().get("actions_ring_slots", []))

    @Slot(list)
    def setActionsRingSlots(self, slots):
        if self.actionsRingUseGlobal:
            self._cfg.setdefault("settings", {})["actions_ring_slots"] = list(slots)
        else:
            self._ring_slots_target_mappings()["actions_ring_slots"] = list(slots)
        save_config(self._cfg)
        self.mappingsChanged.emit()
        if self._engine:
            self._engine.reload_mappings()

    @Property(bool, notify=hidFeaturesReadyChanged)
    def hapticSupported(self):
        return self._engine.haptic_supported if self._engine else False

    @Property(int, notify=hapticChanged)
    def hapticLevel(self):
        return int(self._cfg.get("settings", {}).get("haptic_level", 2))

    @Property(bool, notify=hapticChanged)
    def hapticEnabled(self):
        return bool(self._cfg.get("settings", {}).get("haptic_enabled", True))

    @Property(list, notify=hapticChanged)
    def hapticEnabledActions(self):
        """Actions in the user's haptic allowlist, in stored order."""
        enabled = self._cfg.get("settings", {}).get("action_haptic", [])
        result = []
        for aid in enabled:
            data = ACTIONS.get(aid)
            if data:
                result.append({"id": aid, "label": data["label"]})
        return result

    @Property(list, notify=hapticChanged)
    def hapticAvailableActions(self):
        """Eligible haptic actions the user has NOT yet enabled."""
        enabled = set(self._cfg.get("settings", {}).get("action_haptic", []))
        result = []
        for aid in HAPTIC_ELIGIBLE_ACTIONS:
            if aid in enabled:
                continue
            data = ACTIONS.get(aid)
            if data:
                result.append({"id": aid, "label": data["label"]})
        return result

    _HAPTIC_BUTTON_EXCLUDE = {"hscroll_left", "hscroll_right"}

    @Property(list, notify=hapticChanged)
    def hapticEnabledButtons(self):
        """Buttons in the per-button haptic allowlist, in stored order."""
        enabled = self._cfg.get("settings", {}).get("button_haptic", [])
        result = []
        for key in enabled:
            if key in self._HAPTIC_BUTTON_EXCLUDE:
                continue
            label = BUTTON_NAMES.get(key)
            if label:
                result.append({"key": key, "label": label})
        return result

    @Property(list, notify=hapticChanged)
    def hapticAvailableButtons(self):
        """Device buttons the user has NOT yet added to the haptic allowlist."""
        enabled = set(self._cfg.get("settings", {}).get("button_haptic", []))
        supported = self._effective_supported_buttons or set(BUTTON_NAMES.keys())
        result = []
        for key, label in BUTTON_NAMES.items():
            if key in enabled or key not in supported or key in self._HAPTIC_BUTTON_EXCLUDE:
                continue
            result.append({"key": key, "label": label})
        return result

    @Property(bool, notify=hapticChanged)
    def hapticDedup(self):
        return bool(self._cfg.get("settings", {}).get("haptic_dedup", True))

    @Property(bool, notify=hapticChanged)
    def actionsRingHoverHaptic(self):
        return bool(self._cfg.get("settings", {}).get(
            "actions_ring_hover_haptic", True))

    @Property(bool, notify=hidFeaturesReadyChanged)
    def forceSensingSupported(self):
        return self._engine.force_sensing_supported if self._engine else False

    @Property(int, notify=hidFeaturesReadyChanged)
    def forceSensingMin(self):
        if self._engine:
            rng = self._engine.force_sensing_range
            if rng:
                return rng[0]
        return 0

    @Property(int, notify=hidFeaturesReadyChanged)
    def forceSensingMax(self):
        if self._engine:
            rng = self._engine.force_sensing_range
            if rng:
                return rng[1]
        return 100

    @Property(int, notify=hidFeaturesReadyChanged)
    def forceSensingDefault(self):
        if self._engine:
            rng = self._engine.force_sensing_range
            if rng:
                return rng[2]
        return 50

    @Property(int, notify=forceSensingChanged)
    def forceSensitivity(self):
        saved = self._cfg.get("settings", {}).get("force_sensitivity")
        if saved is not None:
            return int(saved)
        if self._engine:
            rng = self._engine.force_sensing_range
            if rng and len(rng) >= 4:
                return rng[3]
        return 50

    @Property(bool, notify=settingsChanged)
    def startMinimized(self):
        return bool(self._cfg.get("settings", {}).get("start_minimized", True))

    @Property(bool, notify=settingsChanged)
    def startAtLogin(self):
        return bool(self._cfg.get("settings", {}).get("start_at_login", False))

    @Property(bool, constant=True)
    def supportsStartAtLogin(self):
        return supports_login_startup()

    @Property(bool, notify=settingsChanged)
    def invertVScroll(self):
        return self._cfg.get("settings", {}).get("invert_vscroll", False)

    @Property(bool, notify=settingsChanged)
    def invertHScroll(self):
        return self._cfg.get("settings", {}).get("invert_hscroll", False)

    @Property(bool, notify=settingsChanged)
    def ignoreTrackpad(self):
        return self._cfg.get("settings", {}).get("ignore_trackpad", True)

    @Property(int, notify=settingsChanged)
    def gestureThreshold(self):
        return int(self._cfg.get("settings", {}).get("gesture_threshold", 50))

    @Property(str, notify=settingsChanged)
    def appearanceMode(self):
        mode = self._cfg.get("settings", {}).get("appearance_mode", "system")
        return mode if mode in {"system", "light", "dark"} else "system"

    @Property(bool, notify=settingsChanged)
    def debugMode(self):
        return bool(self._cfg.get("settings", {}).get("debug_mode", False))

    @Property(bool, notify=settingsChanged)
    def checkForUpdates(self):
        return bool(self._cfg.get("settings", {}).get("check_for_updates", True))

    @Property(str, notify=settingsChanged)
    def screenshotDirectory(self):
        return self._configured_screenshot_directory()

    @Property(bool, notify=settingsChanged)
    def screenshotEditorEnabled(self):
        return bool(self._cfg.get("settings", {}).get("screenshot_editor_enabled", True))

    @Slot()
    def openScreenshotComponents(self):
        from ui.screenshot_components import open_manager
        from ui.locale_manager import LocaleManager
        self._screenshot_components_dialog = open_manager(LocaleManager(self._language()))

    @Slot()
    def openScreenshotInteractionSettings(self):
        from ui.screenshot_preferences import preferences
        from ui.locale_manager import LocaleManager
        preferences().open(LocaleManager(self._language()), 1)

    def configure_input_modules(self, mouse_runtime, keyboard_service):
        self._mouse_runtime, self._keyboard_service = mouse_runtime, keyboard_service
        mouse_runtime.changed.connect(self.inputModulesChanged.emit)
        mouse_runtime.failed.connect(self._input_module_failed)
        if keyboard_service:
            keyboard_service.language = self._language()
            keyboard_service.changed.connect(self._keyboard_runtime_changed)
            keyboard_service.failed.connect(self._input_module_failed)
        from ui.screenshot_preferences import preferences
        preferences().changed.connect(self.inputModulesChanged.emit)
        self.inputModulesChanged.emit()

    def _keyboard_runtime_changed(self):
        self._keyboard_action_error = ""
        self.inputModulesChanged.emit()

    def _input_module_failed(self, error):
        self.statusMessage.emit(self._tr("keyboard.failed", error=error))

    @Property(bool, notify=inputModulesChanged)
    def mouseEnhancementEnabled(self):
        return self._cfg.get("settings", {}).get("mouse_enhancement_enabled", True) is not False

    @Property(bool, notify=inputModulesChanged)
    def mouseModuleBusy(self):
        return bool(self._mouse_runtime and self._mouse_runtime.busy)

    @Property(str, notify=inputModulesChanged)
    def mouseModuleStatus(self):
        state = self._mouse_runtime.state if self._mouse_runtime else "off"
        key = {"starting": "starting", "stopping": "stopping", "error": "error",
               "on": "mouse_on", "off": "mouse_off"}.get(state, "mouse_off")
        if state == "on" and self._engine and not self._engine.enabled:
            key = "paused"
        return self._tr("keyboard." + key)

    @Slot(bool)
    def setMouseEnhancementEnabled(self, enabled):
        if not self._mouse_runtime or self._mouse_runtime.busy:
            return
        previous = self.mouseEnhancementEnabled
        settings = self._cfg.setdefault("settings", {})
        settings["mouse_enhancement_enabled"] = bool(enabled)
        try:
            save_config(self._cfg)
            self._sync_input_config_to_engine()
            self._mouse_runtime.set_enabled(enabled)
        except Exception as error:
            settings["mouse_enhancement_enabled"] = previous
            try:
                save_config(self._cfg)
            except Exception:
                pass
            self._input_module_failed(str(error))
        self.inputModulesChanged.emit()

    @Property(bool, notify=inputModulesChanged)
    def keyboardShortcutsEnabled(self):
        return bool(self._keyboard_service and self._keyboard_service.value["enabled"])

    @Property(bool, notify=inputModulesChanged)
    def keyboardDialogOpen(self):
        from ui.screenshot_preferences import preferences
        return bool((self._keyboard_service and self._keyboard_service.dialog) or preferences().dialog)

    @Property(str, notify=inputModulesChanged)
    def keyboardShortcutError(self):
        from ui.screenshot_preferences import shortcut_error_text
        error = self._keyboard_action_error or (self._keyboard_service.error if self._keyboard_service else "")
        return shortcut_error_text(error, self._language()) if error else ""

    @Property(list, notify=inputModulesChanged)
    def keyboardBindings(self):
        from ui.keyboard_shortcuts import action_label
        if not self._keyboard_service:
            return []
        return [{"action": action_label(action, self._language()), "keys": " / ".join(keys)}
                for action, keys in self._keyboard_service.value["bindings"].items() if keys]

    @Slot(bool)
    def setKeyboardShortcutsEnabled(self, enabled):
        if not self._keyboard_service or self.keyboardDialogOpen:
            return
        try:
            self._keyboard_service.update({**self._keyboard_service.value, "enabled": bool(enabled)})
        except Exception as error:
            from ui.screenshot_preferences import shortcut_error_text
            self._keyboard_action_error = error
            self._input_module_failed(shortcut_error_text(error, self._language()))
        self.inputModulesChanged.emit()

    @Slot()
    def openKeyboardShortcuts(self):
        if self._keyboard_service:
            self._keyboard_service.open(self._language())

    def save_keyboard_shortcuts(self, value):
        from copy import deepcopy
        from ui.screenshot_preferences import GLOBAL_ACTIONS, preferences
        settings = self._cfg.setdefault("settings", {})
        previous = deepcopy(settings)
        globals_ = {key: keys for key, keys in value["bindings"].items() if key in GLOBAL_ACTIONS}
        settings["keyboard_shortcuts"] = deepcopy(value)
        settings.setdefault("screenshot_interaction", {})["global_keys"] = deepcopy(globals_)
        try:
            save_config(self._cfg)
        except Exception:
            settings.clear()
            settings.update(previous)
            raise
        self._sync_input_config_to_engine()
        store = preferences()
        store.value["global_keys"] = deepcopy(globals_)
        store.changed.emit()
        self.settingsChanged.emit()

    def save_screenshot_interaction(self, value):
        from copy import deepcopy
        settings = self._cfg.setdefault("settings", {})
        previous = deepcopy(settings)
        settings["screenshot_interaction"] = value
        if self._keyboard_service:
            settings["keyboard_shortcuts"] = deepcopy(self._keyboard_service.value)
        try:
            save_config(self._cfg)
        except Exception:
            settings.clear()
            settings.update(previous)
            raise
        self._sync_input_config_to_engine()
        self.settingsChanged.emit()

    def _sync_input_config_to_engine(self):
        # Hardware actions also persist config. Keep their cached copy current
        # without touching bindings or restarting either mouse listener.
        if self._engine:
            from copy import deepcopy
            settings = self._cfg.get("settings", {})
            target = self._engine.cfg.setdefault("settings", {})
            for key in ("keyboard_shortcuts", "screenshot_interaction", "mouse_enhancement_enabled"):
                if key in settings:
                    target[key] = deepcopy(settings[key])

    @Slot(bool)
    def setScreenshotEditorEnabled(self, enabled):
        enabled = bool(enabled)
        if enabled == self.screenshotEditorEnabled:
            return
        previous = self.screenshotEditorEnabled
        self._cfg.setdefault("settings", {})["screenshot_editor_enabled"] = enabled
        try:
            save_config(self._cfg)
        except Exception:
            self._cfg["settings"]["screenshot_editor_enabled"] = previous
            raise
        self.settingsChanged.emit()

    @Property(str, notify=settingsChanged)
    def screenshotDirectoryLabel(self):
        return self._configured_screenshot_directory()

    @Property(str, constant=True)
    def configDirectory(self):
        return CONFIG_DIR

    @Property(str, constant=True)
    def configFilePath(self):
        return CONFIG_FILE

    @Property(bool, notify=settingsChanged)
    def hasCustomScreenshotDirectory(self):
        return self.has_custom_screenshot_directory()

    @Property(bool, constant=True)
    def isWindows(self):
        return sys.platform.startswith("win")

    @Property(bool, constant=True)
    def isLinux(self):
        return sys.platform.startswith("linux")

    @Property(str, notify=updateInstallChanged)
    def latestUpdateVersion(self):
        return self._latest_update_version

    @Property(str, notify=updateInstallChanged)
    def updateInstallStatus(self):
        return self._update_install_status

    @Property(str, notify=updateInstallChanged)
    def updateInstallMessage(self):
        return self._update_install_message

    @Property(int, notify=updateInstallChanged)
    def updateInstallProgress(self):
        return int(self._update_install_progress)

    @Property(bool, notify=updateInstallChanged)
    def updateInstallCanInstall(self):
        return self._update_install_can_install

    @Property(bool, constant=True)
    def updateInstallEnabled(self):
        return _update_install_enabled()

    @Property(bool, notify=updateInstallChanged)
    def updateInstallInProgress(self):
        return self._update_install_status in {
            "checking",
            "downloading",
            "verifying",
            "installing",
        }

    @Property(bool, notify=debugEventsEnabledChanged)
    def debugEventsEnabled(self):
        return self._debug_events_enabled

    @Property(bool, constant=True)
    def supportsGestureDirections(self):
        return sys.platform in ("darwin", "win32", "linux")

    @Property(list, notify=deviceLayoutChanged)
    def gestureSwipeButtons(self):
        """Buttons the connected device advertises that can be put into Gesture
        Swipe mode (thumb Gesture button, Sense Panel, mode shift, back, forward,
        middle). Empty when the platform/device doesn't support it. Drives the
        per-button "Gesture Swipe" chip in the UI."""
        if not self.supportsGestureDirections:
            return []
        btns = self._effective_supported_buttons
        if btns is None:
            return []
        return [b for b in SWIPE_CAPABLE_BUTTONS if b in btns]

    @Property(bool, constant=True)
    def isMacOS(self):
        return sys.platform == "darwin"

    @Property(bool, constant=True)
    def accessibilityGranted(self):
        """Whether macOS Accessibility permission is granted (always True on other platforms)."""
        if sys.platform != "darwin":
            return True
        try:
            return bool(is_process_trusted())
        except Exception:
            return True

    @Property(str, notify=activeProfileChanged)
    def activeProfile(self):
        return self._cfg.get("active_profile", "default")

    @Property(bool, notify=mouseConnectedChanged)
    def mouseConnected(self):
        return self._mouse_connected

    @Property(bool, constant=True)
    def deviceDiscoverySupported(self):
        return sys.platform.startswith("win")

    @Slot()
    def _refreshDeviceInventorySnapshot(self):
        snapshot = getattr(self._engine, "device_inventory", None) if self._engine else None
        if isinstance(snapshot, dict) and snapshot != self._device_inventory_snapshot:
            self._device_inventory_snapshot = snapshot
            self.deviceInventoryChanged.emit()

    def set_frontend_visible(self, visible):
        """Only UI inventory/age refresh; never stop device discovery or mappings."""
        self._frontend_visible = bool(visible)
        if visible:
            self._refreshDeviceInventorySnapshot()
            self._emitBatteryAgeTick()
        if visible and self._engine and sys.platform.startswith("win"):
            self._device_inventory_timer.start()
        else:
            self._device_inventory_timer.stop()

    @Property(list, notify=deviceInventoryChanged)
    def logitechDeviceChoices(self):
        language = self._language()
        choices = [{"identity": "", "label": translate_string(language, "mouse.device_auto")}]
        devices = self._device_inventory_snapshot.get("devices", [])
        for device in devices:
            if not device.get("mouse"):
                continue
            name = device.get("name") or translate_string(language, "mouse.device_unknown")
            status = translate_string(language, "mouse.device_status_" + device.get("status", "communication_failed"))
            transport = self._localized_transport(device.get("transport", ""))
            label = name + (" · " + transport if transport else "")
            if int(device.get("slot", 255)) != 255:
                label += " · " + translate_string(language, "mouse.device_slot").format(slot=device["slot"])
            label += " · " + status
            if not device.get("model_confirmed"):
                label += " · " + translate_string(language, "mouse.device_model_unconfirmed")
            choices.append({"identity": device["identity"], "label": label})
        preferred = self._cfg.get("settings", {}).get("preferred_logi_device", {})
        preferred_id = self.preferredLogitechDeviceId
        if preferred_id and not any(c["identity"] == preferred_id for c in choices):
            choices.append({"identity": preferred["identity"],
                            "label": (preferred.get("name") or translate_string(language, "mouse.device_unknown"))
                                     + " · " + translate_string(language, "mouse.device_status_offline")})
        return choices

    def _localized_transport(self, transport):
        key = {
            "USB Receiver": "mouse.transport_receiver",
            "Logi Bolt": "mouse.transport_bolt",
            "Bluetooth": "mouse.transport_bluetooth",
            "Bluetooth Low Energy": "mouse.transport_ble",
            "USB": "mouse.transport_usb",
        }.get(transport)
        return translate_string(self._language(), key) if key else transport

    @Property(str, notify=deviceInventoryChanged)
    def managedLogitechDeviceLabel(self):
        """Show the actual target, not a second fictitious 'Automatic' mouse."""
        language = self._language()
        preferred = self._cfg.get("settings", {}).get("preferred_logi_device", {})
        identity = self.preferredLogitechDeviceId or self._device_inventory_snapshot.get("selected", "")
        devices = [d for d in self._device_inventory_snapshot.get("devices", [])
                   if d.get("mouse") and d.get("identity") == identity]
        device = devices[0] if len(devices) == 1 else None
        if preferred.get("identity"):
            name = (device or preferred).get("name") or translate_string(language, "mouse.device_unknown")
            if not device or not device.get("online"):
                return name + " · " + translate_string(language, "mouse.device_status_offline")
            return name
        if device and device.get("online"):
            name = device.get("name") or translate_string(language, "mouse.device_unknown")
            return translate_string(language, "mouse.device_auto_current").format(name=name)
        return translate_string(language, "mouse.device_auto")

    @Property(str, notify=deviceInventoryChanged)
    def preferredLogitechDeviceId(self):
        preferred = self._cfg.get("settings", {}).get("preferred_logi_device", {})
        identity = preferred.get("identity", "")
        if not identity:
            return ""
        devices = [d for d in self._device_inventory_snapshot.get("devices", []) if d.get("mouse")]
        # Display the same verified legacy selection the listener accepts.
        # Merely opening settings must not rewrite the user's configuration.
        if not preferred.get("serial") and not any(d.get("identity") == identity for d in devices):
            matches = [d for d in devices if not d.get("serial")
                       and preferred.get("kind", d.get("kind")) == d.get("kind")
                       and identity in d.get("identity_aliases", [])]
            if len(matches) == 1 and sum(d.get("identity") == matches[0].get("identity") for d in devices) == 1:
                return matches[0]["identity"]
        return identity

    @Property(str, notify=deviceInventoryChanged)
    def deviceDiscoveryMessage(self):
        language = self._language()
        snapshot = self._device_inventory_snapshot
        if snapshot.get("status") == "scanning":
            return translate_string(language, "mouse.device_scanning")
        mice = [d for d in snapshot.get("devices", []) if d.get("mouse")]
        online = sum(bool(d.get("online")) for d in mice)
        preferred = self.preferredLogitechDeviceId
        if preferred and not any(d["identity"] == preferred and d.get("online") for d in mice):
            return translate_string(language, "mouse.device_target_offline")
        if mice:
            return translate_string(language, "mouse.device_summary").format(online=online, total=len(mice))
        receivers = snapshot.get("receivers", [])
        if any(r.get("status") == "communication_failed" for r in receivers):
            return translate_string(language, "mouse.device_receiver_failed")
        if receivers:
            return translate_string(language, "mouse.device_receiver_only")
        return translate_string(language, "mouse.device_none")

    @Property(bool, notify=deviceInventoryChanged)
    def deviceInventoryBusy(self):
        return self._device_inventory_snapshot.get("status") == "scanning"

    @Slot(str)
    def selectLogitechDevice(self, identity):
        devices = self._device_inventory_snapshot.get("devices", [])
        matches = [d for d in devices if d.get("identity") == identity and d.get("mouse")]
        if identity and len(matches) != 1:
            self._emit_status_key("status.device_selection_failed", "Device selection could not be confirmed")
            return
        preference = ({key: matches[0].get(key, "") for key in ("identity", "name", "serial", "kind", "model_key")}
                      if identity else {})
        settings = self._cfg.setdefault("settings", {})
        previous = settings.get("preferred_logi_device", {})
        settings["preferred_logi_device"] = preference
        try:
            save_config(self._cfg)
        except Exception:
            settings["preferred_logi_device"] = previous
            self._emit_status_key("status.device_selection_failed", "Device selection could not be saved")
            return
        if self._engine:
            if hasattr(self._engine, "cfg"):
                self._engine.cfg.setdefault("settings", {})["preferred_logi_device"] = preference
            select = getattr(self._engine, "select_logitech_device", None)
            if callable(select):
                select(preference)
        self.settingsChanged.emit()
        self._emit_status_key("status.device_selection_saved", "Management target saved; reconnecting")

    @Slot()
    def refreshLogitechDevices(self):
        refresh = getattr(self._engine, "refresh_logitech_devices", None) if self._engine else None
        if callable(refresh):
            refresh()
        self._emit_status_key("status.device_refresh_requested", "Device scan requested")

    @Property(bool, notify=hidFeaturesReadyChanged)
    def hidFeaturesReady(self):
        return self._hid_features_ready

    @Property(str, notify=deviceInfoChanged)
    def deviceDisplayName(self):
        return self._device_display_name

    @Property(str, notify=deviceInfoChanged)
    def connectedDeviceKey(self):
        return self._connected_device_key

    @Property(str, notify=deviceInfoChanged)
    def connectionType(self):
        return self._localized_transport(self._connected_device_transport)

    @Property(int, notify=deviceInfoChanged)
    def deviceDpiMin(self):
        return self._device_dpi_min

    @Property(int, notify=deviceInfoChanged)
    def deviceDpiMax(self):
        return self._device_dpi_max

    @Property(str, notify=deviceLayoutChanged)
    def deviceImageAsset(self):
        return self._device_layout.get("image_asset", "mouse.png")

    @Property(str, notify=deviceLayoutChanged)
    def deviceImageSource(self):
        asset = self._device_layout.get("image_asset", "mouse.png")
        path = os.path.join(self._root_dir, "images", asset)
        return QUrl.fromLocalFile(os.path.abspath(path)).toString()

    @Property(int, notify=deviceLayoutChanged)
    def deviceImageWidth(self):
        return int(self._device_layout.get("image_width", 460))

    @Property(int, notify=deviceLayoutChanged)
    def deviceImageHeight(self):
        return int(self._device_layout.get("image_height", 360))

    @Property(bool, notify=deviceLayoutChanged)
    def hasInteractiveDeviceLayout(self):
        return bool(self._device_layout.get("interactive", True))

    @Property(str, notify=deviceLayoutChanged)
    def deviceLayoutNote(self):
        return self._device_layout.get("note", "")

    @Property(str, notify=deviceLayoutChanged)
    def deviceLayoutNoteKey(self):
        return self._device_layout.get("note_key", "")

    @Property(list, notify=deviceLayoutChanged)
    def devicePhysicalControls(self):
        return list(self._device_layout.get("physical_controls", []))

    @Property(list, notify=deviceLayoutChanged)
    def deviceHotspots(self):
        return list(self._device_layout.get("hotspots", []))

    @Property(list, constant=True)
    def manualLayoutChoices(self):
        return get_manual_layout_choices()

    @Property(str, notify=deviceLayoutChanged)
    def deviceLayoutOverrideKey(self):
        return self._device_layout_override_key

    @Property(str, notify=deviceLayoutChanged)
    def effectiveDeviceLayoutKey(self):
        return self._device_layout.get("key", "generic_mouse")

    @Property(bool, notify=deviceLayoutChanged)
    def g502OnboardToolsVisible(self):
        return (
            sys.platform.startswith("win")
            and self._device_layout.get("key") == "g502"
        )

    @Property(bool, notify=g502OnboardChanged)
    def g502OnboardBusy(self):
        return bool(self._g502_onboard_busy)

    @Property(str, notify=g502OnboardChanged)
    def g502OnboardLastBackupPath(self):
        settings = self._cfg.get("settings", {})
        pre_unlock = str(settings.get("g502_onboard_pre_unlock_backup", "") or "")
        if pre_unlock and g502_onboard.backup_path_has_locked_special_buttons(pre_unlock):
            return pre_unlock
        saved = str(
            settings.get("g502_onboard_last_backup", "")
            or ""
        )
        if saved and g502_onboard.backup_path_has_locked_special_buttons(saved):
            return saved
        latest = (
            g502_onboard.latest_before_unlock_backup_path()
            or g502_onboard.latest_backup_path()
        )
        return str(latest or "")

    @Property(bool, notify=g502OnboardChanged)
    def g502OnboardUnlocked(self):
        return bool(
            self._cfg.get("settings", {}).get("g502_onboard_unlocked", False)
        )

    @Property(int, notify=batteryLevelChanged)
    def batteryLevel(self):
        return self._battery_level

    @Property(bool, notify=batteryChargingChanged)
    def batteryCharging(self):
        return self._battery_charging

    @Property(str, notify=batteryUpdatedChanged)
    def batteryLastUpdatedText(self):
        return self._battery_updated_text()

    @Property(bool, notify=batteryUpdatedChanged)
    def batteryStale(self):
        return self._battery_stale

    @Property(str, notify=batteryUpdatedChanged)
    def batterySummaryText(self):
        if self._battery_level < 0:
            return self._tr("mouse.battery_unknown", "Unknown")
        battery_text = f"{self._battery_level}%"
        age_text = self._battery_updated_text()
        if self._battery_stale:
            prefix = self._tr("mouse.battery_last_prefix", "Last ")
            return f"{prefix}{battery_text} · {age_text}"
        return f"{battery_text} · {age_text}"

    @Property(str, notify=debugLogChanged)
    def debugLog(self):
        return "\n".join(self._debug_lines)

    @Property(bool, notify=gestureStateChanged)
    def recordMode(self):
        return self._record_mode

    @Property(bool, notify=gestureStateChanged)
    def gestureActive(self):
        return self._gesture_active

    @Property(bool, notify=gestureStateChanged)
    def gestureMoveSeen(self):
        return self._gesture_move_seen

    @Property(str, notify=gestureStateChanged)
    def gestureMoveSource(self):
        return self._gesture_move_source

    @Property(int, notify=gestureStateChanged)
    def gestureMoveDx(self):
        return self._gesture_move_dx

    @Property(int, notify=gestureStateChanged)
    def gestureMoveDy(self):
        return self._gesture_move_dy

    @Property(str, notify=gestureStateChanged)
    def gestureStatus(self):
        if self._gesture_status == "Idle":
            return self._tr("mouse.monitor_idle", "Idle")
        if self._gesture_status == "Gesture button held":
            return self._tr("mouse.monitor_held", "Gesture button held")
        return self._tr_debug_text(self._gesture_status)

    @Property(str, notify=gestureRecordsChanged)
    def gestureRecords(self):
        return "\n\n".join(self._gesture_records)

    @Property(list, notify=profilesChanged)
    def profiles(self):
        """Profile snapshots for the QML profile selector.

        Cached -- invalidated by ``profilesChanged`` (catalog churn) and
        ``activeProfileChanged`` (the ``isActive`` flag per row). The
        compute path walks every profile's apps and resolves each through
        ``get_icon_for_exe`` and ``app_catalog.get_app_label`` -- both
        non-trivial in a profile with several apps, so rebuilding on
        every QML read was the worst per-paint allocator in this file.
        """
        if self._profiles_cache is None:
            self._profiles_cache = self._compute_profiles()
        return self._profiles_cache

    def _compute_profiles(self):
        result = []
        active = self._cfg.get("active_profile", "default")
        for pname, pdata in self._cfg.get("profiles", {}).items():
            apps = pdata.get("apps", [])
            result.append({
                "name": pname,
                "label": pdata.get("label", pname),
                "apps": apps,
                "appIcons": [get_icon_for_exe(ex) for ex in apps],
                "displayApps": [app_catalog.get_app_label(ex) for ex in apps],
                "isActive": pname == active,
            })
        return result

    @Property(list, notify=knownAppsChanged)
    def knownApps(self):
        """Catalog snapshot for the QML known-apps picker.

        Cached -- invalidated by ``knownAppsChanged``. The catalog itself
        is essentially static for a session, so this is the highest-hit
        memoization target of the five.
        """
        if self._known_apps_cache is None:
            self._known_apps_cache = self._compute_known_apps()
        return self._known_apps_cache

    def _compute_known_apps(self):
        result = []
        for entry in app_catalog.get_app_catalog():
            icon = get_icon_for_exe(entry.get("path", ""))
            result.append({
                "id": entry["id"],
                "label": entry.get("label", entry["id"]),
                "aliases": entry.get("aliases", []),
                "path": entry.get("path", ""),
                "iconSource": icon,
            })
        return result

    def _catalog_app_id(self, spec):
        entry = app_catalog.resolve_app_spec(spec)
        if not entry:
            return ""
        entry_id = entry.get("id", "")
        for catalog_entry in app_catalog.get_app_catalog():
            if catalog_entry.get("id", "").lower() == entry_id.lower():
                return catalog_entry["id"]
        return ""

    def _profile_app_identity(self, spec):
        catalog_id = self._catalog_app_id(spec)
        if catalog_id:
            return ("catalog", catalog_id.lower())

        entry = app_catalog.resolve_app_spec(spec)
        path = entry.get("path", "") if entry else ""
        if not path:
            path = spec or ""
        if not path:
            return ("", "")
        if sys.platform == "linux":
            normalized = os.path.realpath(path)
        else:
            normalized = os.path.normpath(path)
        return ("path", normalized.lower())

    def _profile_has_app(self, spec):
        target_kind, target_value = self._profile_app_identity(spec)
        if not target_value:
            return False

        for pdata in self._cfg.get("profiles", {}).values():
            for existing in pdata.get("apps", []):
                existing_kind, existing_value = self._profile_app_identity(existing)
                if existing_kind == target_kind and existing_value == target_value:
                    return True
        return False

    def _stored_profile_app_spec(self, entry, fallback_spec):
        catalog_id = self._catalog_app_id(entry.get("id", ""))
        if catalog_id:
            return catalog_id
        return entry.get("path") or fallback_spec

    def _configured_screenshot_directory(self) -> str:
        settings = self._cfg.setdefault("settings", {})
        return _normalize_directory_path(settings.get("screenshot_directory", ""))

    def has_custom_screenshot_directory(self) -> bool:
        return bool(self._configured_screenshot_directory())

    def next_screenshot_file_path(self) -> Path:
        custom_directory = self._configured_screenshot_directory()
        if custom_directory:
            return screenshot_file_path(directory=Path(custom_directory))
        return screenshot_file_path()

    def next_screenshot_file_paths(self, count: int) -> list[Path]:
        custom_directory = self._configured_screenshot_directory()
        if custom_directory:
            return screenshot_file_paths(count, directory=Path(custom_directory))
        return screenshot_file_paths(count)

    def _configureUpdateChecks(self):
        if self.checkForUpdates:
            if not self._update_timer.isActive():
                self._update_timer.start()
            QTimer.singleShot(3000, lambda: self._startUpdateCheck(manual=False))
        else:
            self._update_timer.stop()

    def _startUpdateCheck(self, manual=False):
        if not manual and not self.checkForUpdates:
            return
        if self._update_check_in_progress:
            if manual:
                self._emit_status_key("status.update_check_running", "Update check already running")
            return
        self._update_check_in_progress = True
        if manual:
            self._emit_status_key("status.checking_updates", "Checking for updates...")

        thread = threading.Thread(
            target=self._runUpdateCheck,
            args=(bool(manual), self._update_state),
            name="MouserUpdateCheck",
            daemon=True,
        )
        thread.start()

    def _runUpdateCheck(self, manual=False, state=None):
        result = check_latest_release(
            DEFAULT_RELEASE_REPO,
            timeout=5.0,
            state=state,
            manual=bool(manual),
        )
        release = result.release
        state_data = result.state.to_dict()
        if release and is_newer(APP_VERSION, release.tag_name):
            version = (
                release.tag_name[1:]
                if release.tag_name.startswith("v")
                else release.tag_name
            )
            self._updateAvailableRequest.emit(
                version, release.html_url, bool(manual), state_data
            )
            return
        self._updateCheckFinishedRequest.emit(
            bool(manual),
            bool(result.reachable or result.not_modified or result.throttled),
            state_data,
        )

    def _persistUpdateCheckState(self, state_data):
        self._update_state = UpdateCheckState.from_dict(state_data)
        self._cfg.setdefault("settings", {})["update_check_state"] = (
            self._update_state.to_dict()
        )
        save_config(self._cfg)

    @Slot(str, str, bool, object)
    def _handleUpdateAvailable(self, version, url, manual, state_data):
        self._update_check_in_progress = False
        self._persistUpdateCheckState(state_data)
        self._latest_update_version = str(version or "")
        self._latest_update_url = str(url or "")
        self._update_install_status = "available"
        self._update_install_message = ""
        self._update_install_can_install = False
        self._pending_update_plan = None
        self._pending_update_plan_path = None
        self.updateInstallChanged.emit()
        self.updateAvailable.emit(self._latest_update_version, self._latest_update_url)
        self._emit_status_key(
            "status.update_available",
            "Mouser {version} is available",
            version=self._latest_update_version,
        )

    @Slot(bool, bool, object)
    def _handleUpdateCheckFinished(self, manual, reachable, state_data):
        self._update_check_in_progress = False
        self._persistUpdateCheckState(state_data)
        if manual:
            if reachable:
                self._emit_status_key("status.up_to_date", "Mouser is up to date")
            else:
                self._emit_status_key("status.update_check_failed", "Could not check for updates")

    def _setUpdateInstallState(self, status, message="", can_install=False):
        self._update_install_status = str(status or "idle")
        self._update_install_message = str(message or "")
        self._update_install_can_install = bool(can_install)
        if status not in {"downloading", "verifying", "ready_to_install"}:
            self._update_install_progress = 0
        self.updateInstallChanged.emit()

    @Slot(str, str, bool)
    def _handleUpdateInstallState(self, status, message, can_install):
        self._setUpdateInstallState(status, message, can_install)

    @Slot(int)
    def _handleUpdateInstallProgress(self, value):
        self._update_install_progress = max(0, min(100, int(value)))
        self.updateInstallChanged.emit()

    def _trustedBuildNumber(self):
        try:
            return int(self._update_state.highest_trusted_build or 0)
        except (TypeError, ValueError):
            return 0

    def _updateErrorCode(self, exc):
        if isinstance(exc, UpdateInstallError):
            return exc.code
        if isinstance(exc, urllib.error.HTTPError):
            return "metadata_missing" if exc.code == 404 else "network_error"
        if isinstance(exc, (urllib.error.URLError, TimeoutError)):
            return "network_error"
        if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
            return "metadata_invalid"
        if isinstance(exc, PermissionError):
            return "permission_denied"
        if isinstance(exc, OSError):
            return "file_error"
        return "error"

    def _updateProgressCallback(self, expected_size):
        def _progress(downloaded):
            if expected_size:
                self._updateInstallProgressRequest.emit(
                    int(min(100, max(0, downloaded * 100 / expected_size)))
                )

        return _progress

    def _raiseIfUpdateCancelled(self):
        if self._update_cancel.is_set():
            raise UpdateInstallError("cancelled", "Update cancelled.")

    def _cleanupUpdatePreparation(self, stage_dir=None):
        try:
            cleanup_stale_update_state(locate_runtime().app_data_dir)
        except Exception:
            pass
        if stage_dir is not None:
            try:
                shutil.rmtree(stage_dir, ignore_errors=True)
            except Exception:
                pass

    def _consumeUpdateResultMarker(self):
        try:
            runtime = locate_runtime()
            marker = runtime.app_data_dir / "last-update-result.txt"
            result = read_update_result(marker)
            if not result:
                return
            try:
                marker.unlink()
            except OSError:
                pass
            status = str(result.get("status") or "")
            version = str(result.get("version") or "")
            build_number = int(result.get("build_number") or 0)
            if status == "installed":
                if build_number > self._trustedBuildNumber():
                    next_state = UpdateCheckState(
                        **{
                            **self._update_state.to_dict(),
                            "highest_trusted_build": build_number,
                        }
                    )
                    self._persistUpdateCheckState(next_state.to_dict())
                self._setUpdateInstallState("installed", version, False)
                if version:
                    self._emit_status_key(
                        "status.updated_to",
                        "Updated to {version}",
                        version=version,
                    )
                else:
                    self._emit_status_key("status.update_installed", "Update installed")
            elif status == "failed":
                self._setUpdateInstallState("error", "install_failed", False)
        except Exception as exc:
            print(f"[update] failed to consume update result marker: {exc}")

    def _cleanupStaleUpdatePreparation(self):
        try:
            cleanup_stale_update_state(locate_runtime().app_data_dir)
        except Exception:
            pass

    def _runPrepareLatestUpdate(self):
        stage_dir = None
        try:
            version = self._latest_update_version
            if not version:
                self._updateInstallStateRequest.emit(
                    "error", "check_first", False
                )
                return
            tag = version if version.startswith("v") else f"v{version}"
            self._raiseIfUpdateCancelled()
            self._updateInstallStateRequest.emit("checking", "", False)
            self._raiseIfUpdateCancelled()
            manifest = fetch_update_manifest_for_release(
                tag,
                repo=DEFAULT_RELEASE_REPO,
                highest_trusted_build=self._trustedBuildNumber(),
            )
            self._raiseIfUpdateCancelled()
            runtime = locate_runtime()
            self._raiseIfUpdateCancelled()
            asset = manifest.assets.get(runtime.platform_key)
            if asset is None:
                self._raiseIfUpdateCancelled()
                self._updateInstallStateRequest.emit(
                    "manual_fallback",
                    "no_asset",
                    False,
                )
                return
            if not runtime.platform_key.startswith("windows"):
                plan_install_for_platform(manifest, runtime=runtime)
                self._raiseIfUpdateCancelled()
                platform_message = (
                    "macos" if runtime.platform_key.startswith("macos") else "linux"
                )
                self._updateInstallStateRequest.emit(
                    "manual_fallback", platform_message, False
                )
                return
            if not self.updateInstallEnabled:
                self._raiseIfUpdateCancelled()
                self._updateInstallStateRequest.emit(
                    "manual_fallback", "windows", False
                )
                return
            if not runtime.update_supported:
                self._raiseIfUpdateCancelled()
                self._updateInstallStateRequest.emit(
                    "manual_fallback", "windows", False
                )
                return

            self._updateInstallStateRequest.emit("downloading", "", False)
            archive_path = prepare_downloaded_asset(
                asset,
                download_dir=runtime.app_data_dir / "downloads" / tag,
                cancel_event=self._update_cancel,
                progress_callback=self._updateProgressCallback(asset.size),
            )
            self._raiseIfUpdateCancelled()
            self._updateInstallStateRequest.emit("verifying", "", False)
            stage_dir = same_volume_windows_stage_dir(runtime.install_root, tag)
            staged = extract_validated_zip(
                archive_path,
                stage_dir,
                requirements=ArchiveRequirements(require_windows_app=True),
            )
            self._raiseIfUpdateCancelled()
            plan = plan_install_for_platform(manifest, runtime=runtime, staged=staged)
            if not plan.can_install or not plan.staged:
                self._updateInstallStateRequest.emit(
                    plan.status, plan.message, plan.can_install
                )
                return
            backup_root = runtime.install_root.with_name(
                f"{runtime.install_root.name}.backup-{int(time.time())}"
            )
            result_marker = runtime.app_data_dir / "last-update-result.txt"
            state_path = runtime.app_data_dir / "pending-update.json"
            windows_plan = WindowsUpdatePlan(
                current_pid=os.getpid(),
                install_root=str(runtime.install_root),
                staged_root=str(plan.staged.app_root),
                backup_root=str(backup_root),
                result_marker=str(result_marker),
                target_version=manifest.version,
                target_build_number=manifest.build_number,
            )
            write_windows_update_plan(windows_plan, state_path)
            self._pending_update_plan = windows_plan
            self._pending_update_plan_path = state_path
            self._pending_update_helper_dir = runtime.app_data_dir / "helper" / tag
            self._updateInstallStateRequest.emit("ready_to_install", "", True)
        except Exception as exc:
            code = self._updateErrorCode(exc)
            self._cleanupUpdatePreparation(stage_dir)
            if code == "cancelled":
                self._updateInstallStateRequest.emit("cancelled", "", False)
                return
            self._updateInstallStateRequest.emit("error", code, False)

    # ── Slots ──────────────────────────────────────────────────

    @Slot(str, str)
    def setMapping(self, button, actionId):
        """Set a button mapping in the active profile."""
        self._cfg = set_mapping(self._cfg, button, actionId)
        if self._engine:
            self._engine.reload_mappings()
        self.mappingsChanged.emit()
        self._emit_status_key("status.saved", "Saved")

    @Slot(str, str, str)
    def setProfileMapping(self, profileName, button, actionId):
        """Set a button mapping in a specific profile."""
        self._cfg = set_mapping(self._cfg, button, actionId,
                                profile=profileName)
        if self._engine:
            self._engine.reload_mappings()
        self.profilesChanged.emit()
        self.mappingsChanged.emit()
        self._emit_status_key("status.saved", "Saved")

    @Slot(bool)
    def setStartMinimized(self, value):
        hidden = bool(value)
        if self.startMinimized == hidden:
            return
        self._cfg.setdefault("settings", {})["start_minimized"] = hidden
        save_config(self._cfg)
        self.settingsChanged.emit()
        self._emit_status_key("status.saved", "Saved")

    @Slot(bool)
    def setCheckForUpdates(self, value):
        enabled = bool(value)
        if self.checkForUpdates == enabled:
            return
        self._cfg.setdefault("settings", {})["check_for_updates"] = enabled
        save_config(self._cfg)
        self.settingsChanged.emit()
        self._configureUpdateChecks()
        self._emit_status_key("status.saved", "Saved")

    @Slot()
    def chooseScreenshotDirectory(self):
        from PySide6.QtWidgets import QFileDialog

        current = self._configured_screenshot_directory() or str(screenshots_dir())
        selected = QFileDialog.getExistingDirectory(
            None,
            self._tr("dialog.choose_screenshot_folder", "Choose Screenshot Folder"),
            current,
        )
        normalized = _normalize_directory_path(selected)
        if not normalized:
            return
        if not os.path.isdir(normalized):
            self._emit_status_key(
                "status.choose_screenshot_folder",
                "Choose a valid screenshot folder",
            )
            return
        settings = self._cfg.setdefault("settings", {})
        if settings.get("screenshot_directory", "") == normalized:
            return
        settings["screenshot_directory"] = normalized
        save_config(self._cfg)
        self.settingsChanged.emit()
        self._emit_status_key("status.saved", "Saved")

    @Slot()
    def resetScreenshotDirectory(self):
        settings = self._cfg.setdefault("settings", {})
        if not settings.get("screenshot_directory", ""):
            return
        settings["screenshot_directory"] = ""
        save_config(self._cfg)
        self.settingsChanged.emit()
        self._emit_status_key("status.saved", "Saved")

    def _sync_after_user_config_import(self, cfg):
        self._cfg = cfg
        if self._keyboard_service:
            self._keyboard_service.language = self._language()
        from ui.screenshot_preferences import preferences, ScreenshotPreferences
        store = preferences()
        imported = ScreenshotPreferences.normalized(cfg.get("settings", {}).get("screenshot_interaction", {}))
        if store.dialog:
            store.dialog.close()
        if self._keyboard_service and self._keyboard_service.dialog:
            self._keyboard_service.dialog.reject()
        store.value = imported
        try:
            if self._keyboard_service:
                from ui.keyboard_shortcuts import keyboard_config
                self._keyboard_service.update(keyboard_config(cfg.get("settings", {})), persist=False)
            elif store.hotkeys:
                store.hotkeys.apply(imported.get("global_keys", {}))
        except Exception as error:
            if self._keyboard_service:
                from ui.keyboard_shortcuts import keyboard_config
                service = self._keyboard_service
                service.registrar.apply({})
                service.value = keyboard_config(cfg.get("settings", {}))
                service.value["enabled"] = False
                service.error = error
                self._cfg.setdefault("settings", {})["keyboard_shortcuts"] = service.value
                save_config(self._cfg)
                service.changed.emit()
            elif store.hotkeys:
                store.hotkeys.apply({})
            from ui.screenshot_preferences import shortcut_error_text
            self._input_module_failed(shortcut_error_text(error, self._language()))
        if self._keyboard_service:
            from ui.screenshot_preferences import GLOBAL_ACTIONS
            store.value["global_keys"] = {
                key: keys for key, keys in self._keyboard_service.value["bindings"].items()
                if key in GLOBAL_ACTIONS}
        store.changed.emit()
        self._update_state = UpdateCheckState.from_dict(
            self._cfg.get("settings", {}).get("update_check_state", {})
        )
        self._debug_events_enabled = bool(
            self._cfg.get("settings", {}).get("debug_mode", False)
        )
        from core.log_setup import set_debug_logging
        set_debug_logging(self._debug_events_enabled)
        if self._engine:
            self._engine.cfg = self._cfg
            if hasattr(self._engine, "reload_mappings"):
                self._engine.reload_mappings()
                self._cfg = getattr(self._engine, "cfg", self._cfg)
            if hasattr(self._engine, "set_debug_enabled"):
                self._engine.set_debug_enabled(self.debugMode)
            if hasattr(self._engine, "set_debug_events_enabled"):
                self._engine.set_debug_events_enabled(self._debug_events_enabled)
            select = getattr(self._engine, "select_logitech_device", None)
            if callable(select):
                select(self._cfg.get("settings", {}).get("preferred_logi_device", {}))
        self._sync_connected_device_info()
        if self._mouse_runtime:
            self._mouse_runtime.request_enabled(self.mouseEnhancementEnabled)
        self.inputModulesChanged.emit()
        self._configureUpdateChecks()
        self.settingsChanged.emit()
        self.hapticChanged.emit()
        self.forceSensingChanged.emit()
        self.debugEventsEnabledChanged.emit()
        self.g502OnboardChanged.emit()
        self.activeProfileChanged.emit()
        self.profilesChanged.emit()
        self.mappingsChanged.emit()
        self.userConfigImported.emit(self._language())

    @Slot()
    def exportUserConfig(self):
        from PySide6.QtWidgets import QFileDialog

        desktop = Path.home() / "Desktop"
        base_dir = desktop if desktop.is_dir() else Path.home()
        default_name = f"Mouser-settings-{time.strftime('%Y%m%d-%H%M%S')}.zip"
        selected, _ = QFileDialog.getSaveFileName(
            None,
            self._tr("dialog.export_config", "Export Mouser Settings"),
            str(base_dir / default_name),
            self._tr(
                "dialog.config_backup_filter",
                "Mouser settings backup (*.zip);;JSON config (*.json)",
            ),
        )
        if not selected:
            return
        try:
            path = export_user_config(selected)
        except Exception as exc:
            self._emit_status_key(
                "status.config_export_failed",
                "Could not export settings: {error}",
                error=str(exc),
            )
            return
        self._emit_status_key(
            "status.config_exported",
            "Settings exported: {path}",
            path=path,
        )

    @Slot()
    def importUserConfig(self):
        from PySide6.QtWidgets import QFileDialog

        desktop = Path.home() / "Desktop"
        base_dir = desktop if desktop.is_dir() else Path.home()
        selected, _ = QFileDialog.getOpenFileName(
            None,
            self._tr("dialog.import_config", "Import Mouser Settings"),
            str(base_dir),
            self._tr(
                "dialog.config_restore_filter",
                "Mouser settings backup (*.zip *.json)",
            ),
        )
        if not selected:
            return
        try:
            cfg = import_user_config(selected)
        except ConfigImportError as exc:
            if exc.code == "not_config_backup":
                self._emit_status_key(
                    "status.config_import_wrong_zip",
                    (
                        "That zip is not a personal settings backup. "
                        "Choose the Mouser-settings-*.zip exported from Mouser, "
                        "not the GitHub app download."
                    ),
                )
                return
            self._emit_status_key(
                "status.config_import_failed",
                "Could not import settings: {error}",
                error=str(exc),
            )
            return
        except Exception as exc:
            self._emit_status_key(
                "status.config_import_failed",
                "Could not import settings: {error}",
                error=str(exc),
            )
            return
        self._sync_after_user_config_import(cfg)
        self._emit_status_key(
            "status.config_imported",
            "Settings imported. Your shortcuts have been restored.",
        )

    @Slot()
    def openConfigFolder(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
        except OSError as exc:
            self._emit_status_key(
                "status.config_folder_missing",
                "Could not open settings folder: {error}",
                error=str(exc),
            )
            return
        folder_url = QUrl.fromLocalFile(os.path.abspath(CONFIG_DIR)).toString()
        if not _open_url(folder_url):
            self._emit_status_key(
                "status.config_folder_missing",
                "Could not open settings folder",
            )

    @Slot()
    def manualCheckForUpdates(self):
        self._startUpdateCheck(manual=True)

    @Slot()
    def openLatestReleasePage(self):
        url = self._latest_update_url or (
            f"https://github.com/{DEFAULT_RELEASE_REPO}/releases/latest"
        )
        _open_url(url)

    @Slot()
    def prepareLatestUpdate(self):
        if self.updateInstallInProgress:
            self._emit_status_key("status.update_in_progress", "Update is already in progress")
            return
        self._update_cancel.clear()
        self._setUpdateInstallState("checking")
        thread = threading.Thread(
            target=self._runPrepareLatestUpdate,
            name="MouserPrepareUpdate",
            daemon=True,
        )
        thread.start()

    @Slot()
    def cancelUpdatePreparation(self):
        if self._update_install_status not in {"checking", "downloading", "verifying"}:
            return
        self._update_cancel.set()
        self._setUpdateInstallState("cancelled")

    @Slot()
    def installPreparedUpdate(self):
        if not self.updateInstallEnabled:
            self._emit_status_key("status.update_manual", "Open the release page to install manually")
            return
        if not self._pending_update_plan_path or not self._update_install_can_install:
            self._emit_status_key("status.update_not_ready", "Update is not ready to install")
            return
        self._setUpdateInstallState("installing")
        engine_stopped = False
        try:
            if self._engine:
                # Release mouse hooks and HID grabs before replacing binaries.
                self._engine.stop()
                engine_stopped = True
            launch_windows_update_helper(
                self._pending_update_plan_path,
                helper_dir=self._pending_update_helper_dir,
            )
        except Exception as exc:
            if engine_stopped and self._engine:
                try:
                    self._engine.start()
                except Exception as restart_exc:
                    print(
                        f"[update] failed to restart remapping after update error: {restart_exc}",
                        file=sys.stderr,
                    )
            self._setUpdateInstallState("error", self._updateErrorCode(exc), False)
            return
        QCoreApplication.quit()

    @Slot(bool)
    def setStartAtLogin(self, value):
        enabled = bool(value)
        if not supports_login_startup():
            self._emit_status_key(
                "status.start_login_unavailable",
                "Start at login is not available on this platform",
            )
            return
        settings = self._cfg.setdefault("settings", {})
        old_enabled = bool(settings.get("start_at_login", False))
        if old_enabled == enabled:
            return
        try:
            apply_login_startup(enabled)
        except Exception as exc:
            self.settingsChanged.emit()
            self._emit_status_key(
                "status.start_login_update_failed",
                "Failed to update login item: {error}",
                error=str(exc),
            )
            return
        settings["start_at_login"] = enabled
        try:
            save_config(self._cfg)
        except Exception as exc:
            settings["start_at_login"] = old_enabled
            rollback_error = None
            try:
                apply_login_startup(old_enabled)
            except Exception as rollback_exc:
                rollback_error = rollback_exc
                print(
                    "[Backend] Failed to roll back start-at-login OS state "
                    f"after config save failure: {rollback_exc}"
                )
            self.settingsChanged.emit()
            if rollback_error is not None:
                self._emit_status_key(
                    "status.start_login_inconsistent",
                    "Start-at-login state is inconsistent; please restart Mouser to recover.",
                )
            else:
                self._emit_status_key(
                    "status.start_login_save_failed",
                    "Failed to save login item setting: {error}",
                    error=str(exc),
                )
            return
        self.settingsChanged.emit()
        self._emit_status_key(
            "status.start_login_enabled" if enabled else "status.start_login_disabled",
            "Start at login enabled" if enabled else "Start at login disabled",
        )

    @Slot(int)
    def setDpi(self, value):
        device = self._resolved_connected_device()
        dpi = clamp_dpi(value, device)
        self._cfg.setdefault("settings", {})["dpi"] = dpi
        save_config(self._cfg)
        if self._engine:
            self._engine.set_dpi(dpi)
        self.settingsChanged.emit()

    def _applySmartShift(self, mode=None, enabled=None, threshold=None, scroll_force=None):
        """Update one or more SmartShift settings, persist config, and push to device."""
        if scroll_force is not None:
            scroll_force = max(1, min(100, int(scroll_force)))
        settings = self._cfg.setdefault("settings", {})
        current_mode = settings.get("smart_shift_mode", "ratchet")
        current_enabled = settings.get("smart_shift_enabled", False)
        current_threshold = settings.get("smart_shift_threshold", 25)
        current_scroll_force = settings.get("scroll_force", 50)
        next_mode = current_mode if mode is None else mode
        next_enabled = current_enabled if enabled is None else enabled
        next_threshold = current_threshold if threshold is None else threshold
        next_scroll_force = current_scroll_force if scroll_force is None else scroll_force
        if (
            next_mode == current_mode
            and next_enabled == current_enabled
            and next_threshold == current_threshold
            and next_scroll_force == current_scroll_force
        ):
            return
        if mode is not None:
            settings["smart_shift_mode"] = mode
        if enabled is not None:
            settings["smart_shift_enabled"] = enabled
        if threshold is not None:
            settings["smart_shift_threshold"] = threshold
        if scroll_force is not None:
            settings["scroll_force"] = scroll_force
        save_config(self._cfg)
        if self._engine:
            self._engine.set_smart_shift(
                settings.get("smart_shift_mode", "ratchet"),
                settings.get("smart_shift_enabled", False),
                settings.get("smart_shift_threshold", 25),
                settings.get("scroll_force", 50),
            )
        self.smartShiftChanged.emit()

    @Slot(str)
    def setSmartShift(self, mode):
        self._applySmartShift(mode=mode)

    @Slot(bool)
    def setSmartShiftEnabled(self, enabled):
        self._applySmartShift(enabled=enabled)

    @Slot(int)
    def setSmartShiftThreshold(self, threshold):
        self._applySmartShift(threshold=threshold)

    @Slot(int)
    def setHapticLevel(self, level):
        level = max(0, min(3, int(level)))
        self._cfg.setdefault("settings", {})["haptic_level"] = level
        save_config(self._cfg)
        self.hapticChanged.emit()
        if self._engine:
            import threading
            threading.Thread(
                target=lambda: self._engine.set_haptic_level(level),
                daemon=True, name="SetHapticLevel"
            ).start()

    @Slot(bool)
    def setHapticEnabled(self, enabled):
        self._cfg.setdefault("settings", {})["haptic_enabled"] = bool(enabled)
        save_config(self._cfg)
        if self._engine:
            self._engine.cfg = self._cfg
        self.hapticChanged.emit()

    @Slot()
    def playHapticTest(self):
        if self._engine:
            import threading
            threading.Thread(
                target=lambda: self._engine.play_haptic_waveform(0),
                daemon=True, name="HapticTest"
            ).start()

    @Slot(str, bool)
    def setActionHaptic(self, action_id, enabled):
        """Toggle whether an action fires haptic feedback on button press."""
        self._cfg = set_action_haptic(self._cfg, action_id, bool(enabled))
        if self._engine:
            self._engine.cfg = self._cfg
        self.hapticChanged.emit()

    @Slot(str, bool)
    def setButtonHaptic(self, button_key, enabled):
        """Toggle whether a physical button fires haptic feedback on press."""
        self._cfg = set_button_haptic(self._cfg, button_key, bool(enabled))
        if self._engine:
            self._engine.cfg = self._cfg
        self.hapticChanged.emit()

    @Slot(bool)
    def setHapticDedup(self, enabled):
        """Set whether overlapping haptic pulses are deduplicated."""
        self._cfg.setdefault("settings", {})["haptic_dedup"] = bool(enabled)
        save_config(self._cfg)
        if self._engine:
            self._engine.cfg = self._cfg
        self.hapticChanged.emit()

    @Slot(bool)
    def setActionsRingHoverHaptic(self, enabled):
        """Set whether landing on a ring slot fires haptic feedback."""
        self._cfg.setdefault("settings", {})["actions_ring_hover_haptic"] = bool(enabled)
        save_config(self._cfg)
        if self._engine:
            self._engine.cfg = self._cfg
        self.hapticChanged.emit()

    @Slot(int)
    def setForceSensitivity(self, value):
        value = int(value)
        self._cfg.setdefault("settings", {})["force_sensitivity"] = value
        save_config(self._cfg)
        self.forceSensingChanged.emit()
        if self._engine:
            import threading
            threading.Thread(
                target=lambda: self._engine.set_force_sensitivity(value),
                daemon=True, name="SetForceSensitivity"
            ).start()

    @Slot(int)
    def setScrollForce(self, scroll_force):
        self._applySmartShift(scroll_force=scroll_force)

    @Property(int, notify=settingsChanged)
    def hscrollThresholdPercent(self):
        return max(1, min(100, round(float(self._cfg.get("settings", {}).get("hscroll_threshold", 0.1)) * 100)))

    @Slot(int)
    def setHscrollThresholdPercent(self, value):
        self._cfg.setdefault("settings", {})["hscroll_threshold"] = max(1, min(100, int(value))) / 100.0
        self._cfg["settings"]["hscroll_threshold_scale_version"] = 2
        save_config(self._cfg)
        if self._engine:
            self._engine.reload_mappings()
        self.settingsChanged.emit()

    @Property(int, notify=settingsChanged)
    def hscrollRepeatMs(self):
        return int(self._cfg.get("settings", {}).get("hscroll_action_cooldown_ms", 350))

    @Slot(int)
    def setHscrollRepeatMs(self, value):
        self._cfg.setdefault("settings", {})["hscroll_action_cooldown_ms"] = max(1, min(1000, int(value)))
        save_config(self._cfg)
        if self._engine:
            self._engine.reload_mappings()
        self.settingsChanged.emit()

    @Slot(bool)
    def setInvertVScroll(self, value):
        value = bool(value)
        if self.invertVScroll == value:
            return
        self._cfg.setdefault("settings", {})["invert_vscroll"] = value
        save_config(self._cfg)
        if self._engine:
            self._engine.reload_mappings()
        self.settingsChanged.emit()

    @Slot(bool)
    def setInvertHScroll(self, value):
        value = bool(value)
        if self.invertHScroll == value:
            return
        self._cfg.setdefault("settings", {})["invert_hscroll"] = value
        save_config(self._cfg)
        if self._engine:
            self._engine.reload_mappings()
        self.settingsChanged.emit()

    @Slot(bool)
    def setIgnoreTrackpad(self, value):
        self._cfg.setdefault("settings", {})["ignore_trackpad"] = value
        save_config(self._cfg)
        if self._engine:
            self._engine.reload_mappings()
        self.settingsChanged.emit()

    @Slot(int)
    def setGestureThreshold(self, value):
        snapped = max(1, min(400, int(value)))
        self._cfg.setdefault("settings", {})["gesture_threshold"] = snapped
        save_config(self._cfg)
        if self._engine:
            self._engine.reload_mappings()
        self.settingsChanged.emit()

    @Slot(str)
    def setAppearanceMode(self, mode):
        normalized = mode if mode in {"system", "light", "dark"} else "system"
        if self.appearanceMode == normalized:
            return
        self._cfg.setdefault("settings", {})["appearance_mode"] = normalized
        save_config(self._cfg)
        self.settingsChanged.emit()

    @Slot(str)
    def setLanguage(self, lang):
        normalized = lang if lang in {"en", "zh_CN", "zh_TW"} else "en"
        settings = self._cfg.setdefault("settings", {})
        if settings.get("language", "en") == normalized:
            return
        settings["language"] = normalized
        save_config(self._cfg)
        dialog = getattr(self, "_screenshot_components_dialog", None)
        if dialog is not None:
            dialog.locale.setLanguage(normalized)
            dialog.retranslate()
        from ui.screenshot_preferences import preferences
        interaction_dialog = preferences().dialog
        if interaction_dialog and interaction_dialog.locale:
            interaction_dialog.locale.setLanguage(normalized)
        if self._keyboard_service:
            self._keyboard_service.language = normalized
        self.inputModulesChanged.emit()
        if self._engine:
            self._engine.cfg = self._cfg
        self.settingsChanged.emit()
        self.batteryUpdatedChanged.emit()

    @Slot()
    def refreshBattery(self):
        self._emit_status_key(
            "status.battery_refreshing",
            "Refreshing battery...",
        )
        refresh = getattr(self._engine, "refresh_battery", None) if self._engine else None
        if not callable(refresh):
            self._set_battery_stale(True)
            self._emit_status_key(
                "status.battery_refresh_failed",
                "Battery refresh failed",
            )
            return
        try:
            started = bool(refresh(manual=True))
        except Exception as exc:
            print(f"[Backend] Battery refresh request failed: {exc}")
            started = False
        if not started:
            self._set_battery_stale(True)
            self._emit_status_key(
                "status.battery_refresh_failed",
                "Battery refresh failed",
            )

    @Slot()
    def reconnectMouse(self):
        self._emit_status_key(
            "status.mouse_reconnecting",
            "Mouse listener is reconnecting...",
        )
        reconnect = getattr(self._engine, "reconnect_mouse", None) if self._engine else None
        if not callable(reconnect):
            self._emit_status_key(
                "status.mouse_reconnect_failed",
                "Mouse reconnect failed",
            )
            return
        try:
            started = bool(reconnect(reason="manual"))
        except Exception as exc:
            print(f"[Backend] Mouse reconnect request failed: {exc}")
            started = False
        if not started:
            self._emit_status_key(
                "status.mouse_reconnect_failed",
                "Mouse reconnect failed",
            )

    @Slot(bool)
    def setDebugMode(self, value):
        enabled = bool(value)
        from core.log_setup import set_debug_logging
        set_debug_logging(enabled)
        self._cfg.setdefault("settings", {})["debug_mode"] = enabled
        save_config(self._cfg)
        self._debug_events_enabled = enabled
        if self._engine and hasattr(self._engine, "set_debug_enabled"):
            self._engine.set_debug_enabled(enabled)
        if enabled:
            self._append_debug_line("Debug mode enabled")
        else:
            self._append_debug_line("Debug mode disabled")
        self.settingsChanged.emit()
        self.debugEventsEnabledChanged.emit()

    @Slot(bool)
    def setDebugEventsEnabled(self, value):
        value = bool(value)
        if self._debug_events_enabled == value:
            return
        self._debug_events_enabled = value
        if self._engine and hasattr(self._engine, "set_debug_events_enabled"):
            self._engine.set_debug_events_enabled(value)
        self._append_debug_line(
            "Debug event capture enabled" if value else "Debug event capture paused"
        )
        self.debugEventsEnabledChanged.emit()

    @Slot()
    def startG502RawHidLearning(self):
        """Open a short read-only capture window for G502 vendor HID reports."""
        if not self.debugMode:
            self.setDebugMode(True)
        elif not self._debug_events_enabled:
            self.setDebugEventsEnabled(True)

        if not self._engine or not hasattr(self._engine, "start_raw_hid_learning"):
            self._append_debug_line(
                "G502 Raw HID detection is only available on Windows Raw Input."
            )
            self._emit_status_key(
                "status.g502_raw_unavailable",
                "G502 Raw HID detection unavailable",
            )
            return

        try:
            started = bool(self._engine.start_raw_hid_learning(60))
        except Exception as exc:
            self._append_debug_line(f"G502 Raw HID detection failed: {exc}")
            self._emit_status_key(
                "status.g502_raw_failed",
                "G502 Raw HID detection failed",
            )
            return

        if started:
            self._emit_status_key(
                "status.g502_raw_started",
                "G502 Raw HID detection started",
            )
        else:
            self._append_debug_line(
                "G502 Raw HID detection is only available on Windows Raw Input."
            )
            self._emit_status_key(
                "status.g502_raw_unavailable",
                "G502 Raw HID detection unavailable",
            )

    def _run_g502_onboard_operation(self, operation, success_message, *args):
        if self._g502_onboard_busy:
            self._emit_status_key(
                "status.g502_onboard_busy",
                "G502 onboard operation is already running",
            )
            return {}
        self._g502_onboard_busy = True
        self.g502OnboardChanged.emit()
        try:
            if self._engine and hasattr(self._engine, operation):
                result = getattr(self._engine, operation)(*args)
            else:
                fallback = {
                    "backup_g502_onboard_config": g502_onboard.backup_g502_hero,
                    "unlock_g502_onboard_buttons": g502_onboard.unlock_g502_hero_buttons,
                    "restore_g502_onboard_backup": g502_onboard.restore_g502_hero_backup,
                }[operation]
                result = fallback(*args)
            backup_path = str(result.get("backup_path", "") or "")
            if backup_path:
                settings = self._cfg.setdefault("settings", {})
                if (
                    operation == "unlock_g502_onboard_buttons"
                    and result.get("changed") is False
                    and settings.get("g502_onboard_pre_unlock_backup")
                ):
                    pass
                else:
                    settings["g502_onboard_last_backup"] = backup_path
                if (
                    operation == "unlock_g502_onboard_buttons"
                    and result.get("changed") is True
                ):
                    settings["g502_onboard_pre_unlock_backup"] = backup_path
                save_config(self._cfg)
            self._append_debug_line(result.get("message", success_message))
            if backup_path:
                self._append_debug_line(f"G502 onboard backup: {backup_path}")
            for change in result.get("changes", []) or []:
                label = change.get("label", change.get("button_key", "?"))
                to_info = change.get("to", {}) or {}
                target_key = (
                    change.get("target_key")
                    or to_info.get("key_name")
                    or to_info.get("raw_hex", "?")
                )
                self._append_debug_line(
                    f"G502 onboard unlock: {label} -> {target_key}"
                )
            self._emit_status_text(success_message)
            return result
        except Exception as exc:  # noqa: BLE001 - surface to UI without crashing
            error_text = self._tr_g502_onboard_error(str(exc))
            self._append_debug_line(f"G502 onboard operation failed: {error_text}")
            self._emit_status_key(
                "status.g502_onboard_failed",
                "G502 onboard operation failed: {error}",
                error=error_text,
            )
            return {"ok": False, "error": str(exc)}
        finally:
            self._g502_onboard_busy = False
            self.g502OnboardChanged.emit()

    @Slot(result="QVariantMap")
    def backupG502OnboardConfig(self):
        """Back up the connected G502 HERO onboard profile sectors."""
        return self._run_g502_onboard_operation(
            "backup_g502_onboard_config",
            "G502 onboard backup saved",
        )

    @Slot(result="QVariantMap")
    def unlockG502OnboardButtons(self):
        """Back up then make G502 DPI/profile buttons visible to Mouser."""
        result = self._run_g502_onboard_operation(
            "unlock_g502_onboard_buttons",
            "G502 onboard buttons unlocked",
        )
        if result.get("ok"):
            self._cfg.setdefault("settings", {})["g502_onboard_unlocked"] = True
            save_config(self._cfg)
            if self._engine:
                self._engine.cfg = self._cfg
                self._engine.reload_mappings()
            self.g502OnboardChanged.emit()
        return result

    @Slot(result="QVariantMap")
    def restoreG502OnboardBackup(self):
        """Restore the most recent G502 HERO onboard profile backup."""
        result = self._run_g502_onboard_operation(
            "restore_g502_onboard_backup",
            "G502 onboard backup restored",
            self.g502OnboardLastBackupPath or None,
        )
        if result.get("ok"):
            self._cfg.setdefault("settings", {})["g502_onboard_unlocked"] = False
            save_config(self._cfg)
            if self._engine:
                self._engine.cfg = self._cfg
                self._engine.reload_mappings()
            self.g502OnboardChanged.emit()
        return result

    @Slot()
    def clearDebugLog(self):
        self._debug_lines = []
        self.debugLogChanged.emit()

    @Slot(bool)
    def setRecordMode(self, value):
        self._record_mode = bool(value)
        if not self._record_mode:
            self._current_attempt = None
        self.gestureStateChanged.emit()
        self._append_debug_line(
            "Gesture recording enabled" if self._record_mode else "Gesture recording disabled"
        )

    @Slot()
    def clearGestureRecords(self):
        self._gesture_records = []
        self._current_attempt = None
        self.gestureRecordsChanged.emit()

    @Slot(str)
    def addProfile(self, appId):
        """Create a new per-app profile from an app catalog ID."""
        entry = app_catalog.resolve_app_spec(appId)
        if not entry:
            return
        app_spec = self._stored_profile_app_spec(entry, appId)
        label = entry.get("label", appId)
        if self._profile_has_app(app_spec):
            self._emit_status_key("status.profile_exists", "Profile already exists")
            return
        safe_name = re.sub(r"[^a-z0-9_]", "_", label.lower())[:32].strip("_")
        self._cfg = create_profile(self._cfg, safe_name, label=label, apps=[app_spec])
        if self._engine:
            self._engine.cfg = self._cfg
        self.profilesChanged.emit()
        self._emit_status_key("status.profile_created", "Profile created")

    @Slot()
    def browseForAppProfile(self):
        """Open a file picker, then create a profile for the selected app."""
        from PySide6.QtWidgets import QFileDialog
        title = self._tr("dialog.select_application", "Select Application")
        if sys.platform == "darwin":
            path, _ = QFileDialog.getOpenFileName(
                None, title, "/Applications", "Apps (*.app)")
        elif sys.platform == "linux":
            path, _ = QFileDialog.getOpenFileName(
                None, title,
                os.path.expanduser("~"),
                "Applications (*)")
        else:
            path, _ = QFileDialog.getOpenFileName(
                None, title,
                os.environ.get("ProgramFiles", "C:\\Program Files"),
                "Executables (*.exe)")
        if not path:
            return
        if sys.platform == "linux":
            path = os.path.realpath(path)
        else:
            path = os.path.normpath(path)
        entry = app_catalog.resolve_app_spec(path)
        label = entry.get("label") if entry else os.path.splitext(os.path.basename(path))[0]
        app_spec = self._stored_profile_app_spec(entry, path) if entry else path
        if self._profile_has_app(app_spec):
            self._emit_status_key("status.profile_exists", "Profile already exists")
            return
        safe_name = re.sub(r"[^a-z0-9_]", "_", label.lower())[:32].strip("_")
        self._cfg = create_profile(self._cfg, safe_name, label=label, apps=[app_spec])
        if self._engine:
            self._engine.cfg = self._cfg
        self.profilesChanged.emit()
        self._emit_status_key("status.profile_created", "Profile created")

    @Slot()
    def refreshKnownAppsSilently(self):
        app_catalog.get_app_catalog(refresh=True)
        self.knownAppsChanged.emit()

    @Slot(str)
    def deleteProfile(self, name):
        if name == "default":
            return
        self._cfg = delete_profile(self._cfg, name)
        if self._engine:
            self._engine.cfg = self._cfg
            self._engine.reload_mappings()
        self.profilesChanged.emit()
        self._emit_status_key("status.profile_deleted", "Profile deleted")

    @Slot(str, result=list)
    def getProfileMappings(self, profileName):
        """Return button mappings for a specific profile, filtered by device."""
        profiles = self._cfg.get("profiles", {})
        pdata = profiles.get(profileName, {})
        mappings = pdata.get("mappings", {})
        layout_button_labels = self._device_layout.get("button_labels", {})
        result = []
        for key in _ordered_known_keys(self._effective_supported_buttons, PROFILE_BUTTON_NAMES):
            name = PROFILE_BUTTON_NAMES[key]
            aid = mappings.get(key, "none")
            result.append({
                "key": key,
                "name": layout_button_labels.get(key, name),
                "actionId": aid,
                "actionLabel": _action_label(aid),
            })
        return result

    @Slot(str, result=str)
    def actionLabelFor(self, actionId):
        return _action_label(actionId)

    @Slot(int, int, str, result=str)
    def shortcutComboFromQtEvent(self, key, modifiers, text):
        return _qt_shortcut_combo(key, modifiers, text)

    @Slot(int, int, str, result=str)
    def shortcutComboFromCaptureEvent(self, key, modifiers, text):
        """Build a combo from a Qt event, folding in a swallowed Super key.

        While recording on Windows the Super key never reaches Qt (the guard
        eats it so the Start menu stays closed), so its state comes from the
        guard instead of the event's modifiers.
        """
        modifiers = _qt_enum_int(modifiers)
        if self._super_key_guard is not None and self._super_key_guard.super_held:
            modifiers |= _qt_enum_int(Qt.MetaModifier)
        return _qt_shortcut_combo(key, modifiers, text)

    @Slot(result=bool)
    def beginShortcutCapture(self):
        """Arm the recorder's keyboard guard. Returns True when it is active."""
        if self._super_key_guard is None:
            self._super_key_guard = create_super_key_guard()
        try:
            started = self._super_key_guard.start(self._superKeyHeldRequest.emit)
        except Exception:
            started = False
        self._handleSuperKeyHeld(False)
        return bool(started)

    @Slot()
    def endShortcutCapture(self):
        """Disarm the recorder's keyboard guard (safe to call repeatedly)."""
        if self._super_key_guard is not None:
            try:
                self._super_key_guard.stop()
            except Exception:
                pass
        self._handleSuperKeyHeld(False)

    @Property(bool, notify=superKeyHeldChanged)
    def superKeyHeld(self):
        return self._super_key_held

    @Slot(bool)
    def _handleSuperKeyHeld(self, held):
        held = bool(held)
        if held == self._super_key_held:
            return
        self._super_key_held = held
        self.superKeyHeldChanged.emit()

    @Slot(str, result=str)
    def canonicalizeCustomShortcut(self, text):
        try:
            return canonical_shortcut_text(
                text,
                allow_modifier_only=False,
                platform_name=sys.platform,
            )
        except ShortcutParseError:
            return ""

    @Slot(str, result="QVariantMap")
    def customShortcutValidationErrorInfo(self, text):
        try:
            canonical_shortcut_text(
                text,
                allow_modifier_only=False,
                platform_name=sys.platform,
            )
        except ShortcutParseError as exc:
            return {
                "code": getattr(exc, "code", "") or "unsupported",
                "detail": getattr(exc, "detail", "") or "",
            }
        return {}

    @Slot(str, result=bool)
    def isReservedCustomShortcut(self, text):
        try:
            return is_reserved_risky_shortcut(text, allow_modifier_only=False)
        except ShortcutParseError:
            return False

    @Slot(str, result=str)
    def displayShortcutKeyName(self, name):
        try:
            return pretty_key_name(name, platform_name=sys.platform)
        except ShortcutParseError:
            return name

    @Slot(result=str)
    def dumpDeviceInfo(self):
        """Return JSON describing the connected device for contributor use."""
        import json
        if not self._engine:
            return ""
        info = self._engine.dump_device_info()
        if not info:
            return ""
        return json.dumps(info, indent=2)

    @Slot(str)
    def copyToClipboard(self, text):
        """Copy text to the system clipboard."""
        from PySide6.QtGui import QGuiApplication
        clipboard = QGuiApplication.clipboard()
        if clipboard:
            clipboard.setText(text)

    @Slot(str)
    def setDeviceLayoutOverride(self, layoutKey):
        normalized = (layoutKey or "").strip()
        device_key = self._connected_device_key
        if not self._mouse_connected or not device_key:
            self._emit_status_key("status.connect_device_first", "Connect a device first")
            return
        valid_choices = {choice["key"] for choice in get_manual_layout_choices()}
        if normalized not in valid_choices:
            self._emit_status_key("status.unknown_layout", "Unknown layout option")
            return

        overrides = self._cfg.setdefault("settings", {}).setdefault(
            "device_layout_overrides",
            {},
        )
        if normalized:
            overrides[device_key] = normalized
        else:
            overrides.pop(device_key, None)
        save_config(self._cfg)

        device = getattr(self._engine, "connected_device", None) if self._engine else None
        self._apply_device_layout(device)
        if normalized:
            self._emit_status_key("status.layout_applied", "Experimental layout applied")
        else:
            self._emit_status_key("status.layout_auto", "Layout reset to auto-detect")

    # ── Engine thread callbacks (cross-thread safe) ────────────

    def _onEngineProfileSwitch(self, profile_name):
        """Called from engine thread — posts to Qt main thread."""
        self._profileSwitchRequest.emit(profile_name)

    def _onEngineDpiRead(self, dpi):
        """Called from engine thread — posts to Qt main thread."""
        self._dpiReadRequest.emit(dpi)

    def _onEngineConnectionChange(self, connected):
        """Called from engine/hook thread — posts to Qt main thread."""
        self._connectionChangeRequest.emit(connected)

    def _onEngineBatteryRead(self, level, charging):
        """Called from engine thread — posts to Qt main thread."""
        self._batteryChangeRequest.emit(level, charging)

    def _onEngineDebugMessage(self, message):
        """Called from engine/hook thread — posts to Qt main thread."""
        self._debugMessageRequest.emit(message)

    def _onEngineGestureEvent(self, event):
        """Called from engine/hook thread — posts to Qt main thread."""
        self._gestureEventRequest.emit(event)

    def _onEngineSmartShiftRead(self, state):
        """Called from engine/hook thread — posts to Qt main thread.

        Uses QMetaObject.invokeMethod instead of a signal because the call may
        originate on the Windows LL hook thread, whose message pump context can
        prevent PySide6 signal queuing from working reliably.
        """
        self._pending_smart_shift_state = state
        QMetaObject.invokeMethod(
            self, "_handleSmartShiftRead", Qt.QueuedConnection
        )

    @Slot()
    def _handleSmartShiftRead(self):
        """Runs on Qt main thread — updates config and notifies QML."""
        if self._mouse_runtime is not None and self._engine is None:
            return
        state = self._pending_smart_shift_state
        if not isinstance(state, dict):
            return
        settings = self._cfg.setdefault("settings", {})
        mode = state.get("mode", "ratchet")
        enabled = bool(state.get("enabled", False))
        settings["smart_shift_enabled"] = enabled
        # Hardware reads cannot report the user's saved fixed-mode fallback while
        # SmartShift auto-switching is enabled: the device only exposes ratchet +
        # threshold in that state. Preserve the existing fallback mode unless the
        # callback explicitly carries free-spin (the engine's saved-state replay).
        if not enabled or mode == "freespin":
            settings["smart_shift_mode"] = mode
        # Only accept the device-reported threshold when SmartShift is
        # enabled (device returns the real value 1-50).  When disabled the
        # device returns 0xFF which the read code maps to a hardcoded 25,
        # overwriting whatever the user chose in the UI.
        if enabled:
            settings["smart_shift_threshold"] = state.get("threshold", 25)
        # Accept device-reported scroll_force when present and non-zero (enhanced devices only).
        # Zero means "not reported" (basic devices or older firmware), so don't overwrite.
        reported_scroll_force = state.get("scroll_force", 0)
        if reported_scroll_force:
            settings["scroll_force"] = reported_scroll_force
        self.smartShiftChanged.emit()

    def _onEngineStatusMessage(self, message):
        """Called from engine thread — posts to Qt main thread."""
        self._statusMessageRequest.emit(str(message or ""))

    # ── Actions Ring overlay ────────────────────────────────────

    def _onEngineShowRing(self, slots, interactive=False):
        """Called from hook/timer thread — posts to Qt main thread."""
        from core.key_simulator import ACTIONS
        from ui.actions_ring_overlay import _resolve_ring_label
        language = self._language()
        labels = [
            _resolve_ring_label(
                s,
                self._tr_action_label(ACTIONS.get(s, {}).get("label", s)),
                language,
            )
            for s in slots
        ]
        self._showRingRequest.emit(labels, bool(interactive))

    def _onEngineHideRing(self):
        """Called from hook/timer thread — posts to Qt main thread."""
        self._hideRingRequest.emit()

    def _onEngineRingMove(self, dx, dy):
        """Called from HID thread — forward rawXY deltas to overlay."""
        overlay = self._ring_overlay
        if overlay and self._ring_visible:
            overlay.accumulate_rawxy(dx, dy)

    def _getRingCurrentSector(self):
        """Called from hook thread at button-up — reads Python attr, not Qt C++."""
        overlay = self._ring_overlay
        if overlay and self._ring_visible:
            return overlay._highlighted_sector
        return -1

    @Slot(list, bool)
    def _handleShowRing(self, labels, interactive):
        """Runs on Qt main thread — create/show overlay."""
        if self._mouse_runtime is not None and self._engine is None:
            return
        from PySide6.QtGui import QCursor
        from ui.actions_ring_overlay import ActionsRingOverlay
        if self._ring_overlay is None:
            self._ring_overlay = ActionsRingOverlay()
            self._ring_overlay.action_selected.connect(self._onRingActionSelected)
            self._ring_overlay.cancelled.connect(self._onRingCancelled)
            self._ring_overlay.sector_changed.connect(self._onRingSectorChanged)
        pos = QCursor.pos()
        self._ring_overlay.show_ring(pos.x(), pos.y(), labels, interactive=interactive)
        self._ring_visible = True

    @Slot()
    def _handleHideRing(self):
        """Runs on Qt main thread — hide overlay."""
        self._ring_visible = False
        if self._ring_overlay:
            self._ring_overlay.hide_ring()

    @Slot(int)
    def _onRingActionSelected(self, sector):
        """Overlay click on a sector in toggle mode."""
        if self._engine:
            self._engine.ring_toggle_select(sector)

    @Slot()
    def _onRingCancelled(self):
        """Overlay click on center X or outside ring in toggle mode."""
        if self._engine:
            self._engine.ring_toggle_dismiss()

    @Slot(int)
    def _onRingSectorChanged(self, sector):
        """Cursor moved onto a new ring slot -- fire hover haptic."""
        if self._engine:
            self._engine.ring_hover(sector)

    @Slot(str)
    def _handleProfileSwitch(self, profile_name):
        """Runs on Qt main thread."""
        if self._mouse_runtime is not None and self._engine is None:
            return
        self._cfg["active_profile"] = profile_name
        self.activeProfileChanged.emit()
        self.mappingsChanged.emit()
        self.profilesChanged.emit()
        self._emit_status_key(
            "status.profile_active",
            "Profile: {profile}",
            profile=profile_name,
        )

    @Slot(int)
    def _handleDpiRead(self, dpi):
        """Runs on Qt main thread.

        A device-reported DPI is authoritative for "what the hardware is
        currently set to" -- the user expects Mouser to keep showing the
        same value across restarts rather than reverting to a stale
        preference whenever the engine reads the device. Clamp the
        incoming value, persist it, and keep the engine's cached config
        in sync so subsequent reads do not loop through a stale picture.

        Skip the engine push (``set_dpi``) here: this handler is reacting
        to a value the device already reports, so echoing it back would
        be a redundant HID round-trip.
        """
        if self._mouse_runtime is not None and self._engine is None:
            return
        device = self._resolved_connected_device()
        clamped = clamp_dpi(dpi, device)
        settings = self._cfg.setdefault("settings", {})
        if settings.get("dpi") == clamped:
            self.dpiFromDevice.emit(clamped)
            return
        settings["dpi"] = clamped
        save_config(self._cfg)
        if self._engine:
            self._engine.cfg = self._cfg
        self.settingsChanged.emit()
        self.dpiFromDevice.emit(clamped)

    @Slot(bool)
    def _handleConnectionChange(self, connected):
        """Runs on Qt main thread."""
        if connected and self._mouse_runtime is not None and self._engine is None:
            return
        previous_connected = self._mouse_connected
        previous_hid_features_ready = self._hid_features_ready
        self._mouse_connected = connected
        self._hid_features_ready = bool(
            getattr(self._engine, "hid_features_ready", False)
        ) if self._engine else False
        self._connected_device_refresh_attempts = 0
        device = None
        if connected:
            self._sync_connected_device_info()
            device = self._resolved_connected_device()
        else:
            self._apply_device_layout(None)
        device_source = getattr(device, "source", "") if device is not None else ""
        if not connected or device_source == "evdev":
            self._clear_battery_state()
        if self._hid_features_ready != previous_hid_features_ready:
            self.hidFeaturesReadyChanged.emit()
            self.forceSensingChanged.emit()
        if connected != previous_connected:
            self.mouseConnectedChanged.emit()
            self._append_debug_line(
                f"Mouse {'connected' if connected else 'disconnected'}"
            )

    def _resolved_connected_device(self):
        device = getattr(self._engine, "connected_device", None) if self._engine else None
        if device is not None:
            return device
        if sys.platform != "linux" or not self._engine:
            return None
        hook = getattr(self._engine, "hook", None)
        hook_connected = bool(
            getattr(self._engine, "device_connected", False)
            or getattr(hook, "evdev_ready", False)
            or getattr(hook, "_device_connected", False)
        )
        if not (self._mouse_connected or hook_connected):
            return None
        evdev_device = getattr(hook, "_evdev_device", None) if hook else None
        if not evdev_device:
            return None
        info = getattr(evdev_device, "info", None)
        return build_evdev_connected_device_info(
            product_id=getattr(info, "product", None) if info else None,
            product_name=getattr(evdev_device, "name", None),
            transport="evdev",
            source="evdev",
        )

    def _sync_connected_device_info(self):
        device = self._resolved_connected_device()
        self._apply_device_layout(device)
        if self._should_retry_device_info(device):
            self._schedule_connected_device_info_refresh()

    def _should_retry_device_info(self, device):
        if sys.platform != "linux" or not self._engine:
            return False
        hook = getattr(self._engine, "hook", None)
        hook_connected = bool(
            self._mouse_connected
            or getattr(self._engine, "device_connected", False)
            or getattr(hook, "evdev_ready", False)
            or getattr(hook, "_device_connected", False)
        )
        if not hook_connected:
            return False
        if getattr(self._engine, "connected_device", None) is not None:
            return False
        if getattr(device, "source", "") != "evdev":
            return False
        return self._connected_device_refresh_attempts < 20

    def _schedule_connected_device_info_refresh(self):
        if self._connected_device_refresh_pending:
            return
        self._connected_device_refresh_pending = True
        QTimer.singleShot(250, self._refresh_connected_device_info)

    def _refresh_connected_device_info(self):
        self._connected_device_refresh_pending = False
        if not self._mouse_connected:
            return
        previous_hid_features_ready = self._hid_features_ready
        self._hid_features_ready = bool(
            getattr(self._engine, "hid_features_ready", False)
        ) if self._engine else False
        if self._hid_features_ready != previous_hid_features_ready:
            self.hidFeaturesReadyChanged.emit()
            self.forceSensingChanged.emit()
        self._connected_device_refresh_attempts += 1
        self._sync_connected_device_info()

    def _apply_device_layout(self, device):
        device_key = getattr(device, "key", "") or ""
        display_name = getattr(device, "display_name", "") or "Logitech mouse"
        source = getattr(device, "source", "") or ""
        transport = getattr(device, "transport", "") or ""
        dpi_min = getattr(device, "dpi_min", DEFAULT_DPI_MIN) or DEFAULT_DPI_MIN
        dpi_max = getattr(device, "dpi_max", DEFAULT_DPI_MAX) or DEFAULT_DPI_MAX
        info_changed = False
        if display_name != self._device_display_name:
            self._device_display_name = display_name
            info_changed = True
        if device_key != self._connected_device_key:
            self._connected_device_key = device_key
            info_changed = True
        if source != self._connected_device_source:
            self._connected_device_source = source
            info_changed = True
        if transport != self._connected_device_transport:
            self._connected_device_transport = transport
            info_changed = True
        if dpi_min != self._device_dpi_min:
            self._device_dpi_min = dpi_min
            info_changed = True
        if dpi_max != self._device_dpi_max:
            self._device_dpi_max = dpi_max
            info_changed = True
        if info_changed:
            self.deviceInfoChanged.emit()

        current_dpi = self._cfg.get("settings", {}).get("dpi", DEFAULT_DPI_MIN)
        if device is not None:
            clamped_dpi = clamp_dpi(current_dpi, device)
            if clamped_dpi != current_dpi:
                self._cfg.setdefault("settings", {})["dpi"] = clamped_dpi
                save_config(self._cfg)
                if self._engine:
                    self._engine.set_dpi(clamped_dpi)
                self.settingsChanged.emit()

        overrides = self._cfg.get("settings", {}).get("device_layout_overrides", {})
        valid_override_keys = {choice["key"] for choice in get_manual_layout_choices()}
        override_key = overrides.get(device_key, "") if device_key else ""
        if override_key not in valid_override_keys:
            override_key = ""
        layout_key = override_key or getattr(device, "ui_layout", None) or "generic_mouse"
        layout = get_device_layout(layout_key)
        layout_changed = False
        if override_key != self._device_layout_override_key:
            self._device_layout_override_key = override_key
            layout_changed = True
        if layout != self._device_layout:
            self._device_layout = layout
            layout_changed = True
        if layout_changed:
            self.deviceLayoutChanged.emit()

        # Compute effective supported buttons (override wins over physical).
        if override_key:
            eff = get_buttons_for_layout(override_key)
        else:
            eff = getattr(device, "supported_buttons", None)
        # Surface the per-button slide-gesture direction keys for whichever
        # owner buttons this device exposes, so the swipe editor can bind them.
        eff = _augment_with_button_gesture_keys(eff)
        old_eff = self._effective_supported_buttons
        self._effective_supported_buttons = eff

        # Refresh button list -- different devices have different buttons.
        if info_changed or layout_changed:
            self.mappingsChanged.emit()

        # If the effective button set changed, action lists may need updating.
        if eff != old_eff:
            self.deviceLayoutChanged.emit()

    @Slot(int, bool)
    def _handleBatteryChange(self, level, charging):
        """Runs on Qt main thread."""
        if self._mouse_runtime is not None and self._engine is None:
            return
        try:
            level = max(0, min(100, int(level)))
        except (TypeError, ValueError):
            return
        charging = bool(charging)
        level_changed = level != self._battery_level
        charging_changed = charging != self._battery_charging
        self._battery_level = level
        self._battery_charging = charging
        self._battery_updated_at = time.time()
        self._battery_stale = False
        self._syncBatteryAgeTimer()
        if level_changed:
            self.batteryLevelChanged.emit()
        if charging_changed:
            self.batteryChargingChanged.emit()
        self.batteryUpdatedChanged.emit()

    @Slot(str)
    def _handleDebugMessage(self, message):
        """Runs on Qt main thread."""
        self._append_debug_line(message)

    @Slot(str)
    def _handleStatusMessage(self, message):
        """Runs on Qt main thread."""
        self._emit_status_text(message)

    def _append_debug_line(self, message):
        timestamp = time.strftime("%H:%M:%S")
        self._debug_lines.append(f"[{timestamp}] {self._tr_debug_text(message)}")
        self._debug_lines = self._debug_lines[-200:]
        self.debugLogChanged.emit()

    def _new_attempt(self):
        self._current_attempt = {
            "started_at": time.strftime("%H:%M:%S"),
            "moves": [],
            "detected": None,
            "click_candidate": None,
            "dispatch": None,
            "mapped": None,
            "notes": [],
        }

    def _ensure_record_attempt(self, note=None):
        if not (self._record_mode and self._gesture_active):
            return None
        if self._current_attempt is None:
            self._new_attempt()
            if note:
                self._current_attempt["notes"].append(note)
        return self._current_attempt

    def _finalize_attempt(self):
        attempt = self._current_attempt
        if not attempt:
            return
        parts = [f"[{attempt['started_at']}]"]
        if attempt["detected"]:
            parts.append(f"detected={attempt['detected']}")
        if attempt["click_candidate"] is not None:
            parts.append(f"click_candidate={attempt['click_candidate']}")
        if attempt["dispatch"]:
            parts.append(f"dispatch={attempt['dispatch']}")
        if attempt["mapped"]:
            parts.append(f"mapped={attempt['mapped']}")
        if attempt["moves"]:
            move_preview = ", ".join(attempt["moves"][:8])
            if len(attempt["moves"]) > 8:
                move_preview += f", ... (+{len(attempt['moves']) - 8} more)"
            parts.append(f"moves={move_preview}")
        if attempt["notes"]:
            parts.append("notes=" + "; ".join(attempt["notes"]))
        self._gesture_records.append("\n".join(parts))
        self._gesture_records = self._gesture_records[-80:]
        self.gestureRecordsChanged.emit()
        self._current_attempt = None

    @Slot(object)
    def _handleGestureEvent(self, event):
        """Runs on Qt main thread."""
        if not isinstance(event, dict):
            return
        event_type = event.get("type")

        if event_type == "button_down":
            if self._record_mode and self._current_attempt:
                self._finalize_attempt()
            if self._record_mode:
                self._new_attempt()
            else:
                self._current_attempt = None
            self._gesture_active = True
            self._gesture_move_seen = False
            self._gesture_move_source = ""
            self._gesture_move_dx = 0
            self._gesture_move_dy = 0
            self._gesture_status = "Gesture button held"
            self.gestureStateChanged.emit()
            return

        if event_type == "move":
            source = event.get("source", "")
            dx = int(event.get("dx", 0))
            dy = int(event.get("dy", 0))
            attempt = self._ensure_record_attempt()
            self._gesture_move_seen = True
            self._gesture_move_source = source
            self._gesture_move_dx = dx
            self._gesture_move_dy = dy
            self._gesture_status = (
                f"RawXY seen dx={dx} dy={dy}"
                if source == "hid_rawxy"
                else f"Movement seen dx={dx} dy={dy}"
            )
            if attempt is not None:
                attempt["moves"].append(f"{source}({dx},{dy})")
            self.gestureStateChanged.emit()
            return

        if event_type == "segment":
            source = event.get("source", "")
            dx = int(float(event.get("dx", 0)))
            dy = int(float(event.get("dy", 0)))
            attempt = self._ensure_record_attempt()
            self._gesture_move_seen = True
            self._gesture_move_source = source
            self._gesture_move_dx = dx
            self._gesture_move_dy = dy
            self._gesture_status = f"Segment {source} accum=({dx},{dy})"
            if attempt is not None:
                attempt["notes"].append(f"segment {source} ({dx},{dy})")
            self.gestureStateChanged.emit()
            return

        if event_type == "tracking_started":
            source = event.get("source", "")
            attempt = self._ensure_record_attempt()
            self._gesture_move_source = source
            self._gesture_move_dx = 0
            self._gesture_move_dy = 0
            self._gesture_status = f"Tracking {source}"
            if attempt is not None:
                attempt["notes"].append(f"tracking {source}")
            self.gestureStateChanged.emit()
            return

        if event_type == "cooldown_started":
            source = event.get("source", "")
            for_ms = str(event.get("for_ms", "0"))
            attempt = self._ensure_record_attempt()
            self._gesture_move_source = source
            self._gesture_status = f"Cooldown {for_ms} ms"
            if attempt is not None:
                attempt["notes"].append(f"cooldown {source} {for_ms}ms")
            self.gestureStateChanged.emit()
            return

        if event_type == "cooldown_active":
            source = event.get("source", "")
            dx = int(event.get("dx", 0))
            dy = int(event.get("dy", 0))
            attempt = self._ensure_record_attempt()
            self._gesture_move_source = source
            self._gesture_move_dx = dx
            self._gesture_move_dy = dy
            self._gesture_status = f"Cooldown ignore {source} ({dx},{dy})"
            if attempt is not None:
                attempt["notes"].append(f"cooldown-ignore {source} ({dx},{dy})")
            self.gestureStateChanged.emit()
            return

        if event_type == "detected":
            detected = event.get("event_name", "")
            source = event.get("source", "")
            dx = str(event.get("dx", 0))
            dy = str(event.get("dy", 0))
            attempt = self._ensure_record_attempt()
            self._gesture_move_seen = True
            self._gesture_move_source = source
            self._gesture_move_dx = int(float(dx))
            self._gesture_move_dy = int(float(dy))
            self._gesture_status = f"Detected {detected}"
            if attempt is not None:
                attempt["detected"] = f"{detected} via {source} ({dx},{dy})"
            self.gestureStateChanged.emit()
            return

        if event_type == "button_up":
            click_candidate = str(event.get("click_candidate", False)).lower()
            self._gesture_active = False
            self._gesture_status = f"Released click_candidate={click_candidate}"
            if self._current_attempt is not None:
                self._current_attempt["click_candidate"] = click_candidate
            self.gestureStateChanged.emit()
            return

        if event_type == "dispatch":
            event_name = event.get("event_name", "")
            callbacks = str(event.get("callbacks", 0))
            self._gesture_status = f"Dispatch {event_name} callbacks={callbacks}"
            if self._current_attempt is not None:
                self._current_attempt["dispatch"] = f"{event_name} callbacks={callbacks}"
            self.gestureStateChanged.emit()
            return

        if event_type == "mapped":
            action = (
                f"{event.get('event_name', '')} -> {event.get('action_id', '')} "
                f"({event.get('action_label', '')})"
            )
            self._gesture_status = f"Mapped {action}"
            if self._current_attempt is not None:
                self._current_attempt["mapped"] = action
                if self._record_mode:
                    self._finalize_attempt()
            self.gestureStateChanged.emit()
            return

        if event_type == "unmapped":
            message = f"No mapped action for {event.get('event_name', '')}"
            self._gesture_status = message
            if self._current_attempt is not None:
                self._current_attempt["notes"].append(message)
                if self._record_mode:
                    self._finalize_attempt()
            self.gestureStateChanged.emit()
