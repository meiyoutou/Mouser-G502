import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import unittest.mock
from types import SimpleNamespace
from unittest.mock import patch

from core.config import DEFAULT_CONFIG
from core.logi_device_catalog import G502_OS_LEVEL_BUTTONS
from core.updater import UpdateCheckState
from ui.locale_manager import translate_string
from tests.config_sandbox import config_sandbox


def setUpModule():
    global _config_sandbox
    _config_sandbox = config_sandbox()


def tearDownModule():
    _config_sandbox.close()

try:
    from PySide6.QtCore import QCoreApplication, Qt, QUrl
    from ui.backend import Backend
except ModuleNotFoundError:
    Backend = None
    QCoreApplication = None
    Qt = None
    QUrl = None


def _ensure_qapp():
    app = QCoreApplication.instance()
    if app is None:
        return QCoreApplication(sys.argv)
    return app


class _FakeEngine:
    def __init__(
        self,
        device_connected=False,
        connected_device=None,
        hid_features_ready=False,
        smart_shift_supported=False,
    ):
        self.device_connected = device_connected
        self.connected_device = connected_device
        self.hid_features_ready = hid_features_ready
        self.smart_shift_supported = smart_shift_supported
        self.profile_callback = None
        self.dpi_callback = None
        self.connection_callback = None
        self.battery_callback = None
        self.debug_callback = None
        self.gesture_callback = None
        self.status_callback = None
        self.debug_enabled = None
        self.debug_events_enabled = None
        self.raw_hid_learning_requests = []
        self.raw_hid_learning_result = True
        self.refresh_battery_requests = []
        self.refresh_battery_result = True
        self.reconnect_mouse_requests = []
        self.reconnect_mouse_result = True
        self.start_count = 0
        self.stop_count = 0
        self.start_error = None
        self.cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.reload_mappings_count = 0

    def set_profile_change_callback(self, cb):
        self.profile_callback = cb

    def set_dpi_read_callback(self, cb):
        self.dpi_callback = cb

    def set_connection_change_callback(self, cb):
        self.connection_callback = cb

    def set_battery_callback(self, cb):
        self.battery_callback = cb

    def set_debug_callback(self, cb):
        self.debug_callback = cb

    def set_gesture_event_callback(self, cb):
        self.gesture_callback = cb

    def set_status_callback(self, cb):
        self.status_callback = cb

    def set_debug_enabled(self, enabled):
        self.debug_enabled = enabled

    def set_debug_events_enabled(self, enabled):
        self.debug_events_enabled = enabled

    def start_raw_hid_learning(self, duration_s=60):
        self.raw_hid_learning_requests.append(duration_s)
        return self.raw_hid_learning_result

    def refresh_battery(self, manual=False):
        self.refresh_battery_requests.append(bool(manual))
        return self.refresh_battery_result

    def reconnect_mouse(self, reason="manual"):
        self.reconnect_mouse_requests.append(reason)
        return self.reconnect_mouse_result

    def start(self):
        self.start_count += 1
        if self.start_error:
            raise self.start_error

    def stop(self):
        self.stop_count += 1

    def reload_mappings(self):
        self.reload_mappings_count += 1


@unittest.skipIf(Backend is None, "PySide6 not installed in test environment")
class BackendDeviceLayoutTests(unittest.TestCase):
    def _make_backend(self, engine=None, root_dir=None, cfg=None):
        loaded_config = copy.deepcopy(cfg or DEFAULT_CONFIG)
        with (
            patch("ui.backend.load_config", return_value=loaded_config),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=False),
        ):
            return Backend(engine=engine, root_dir=root_dir)

    @staticmethod
    def _fake_create_profile(cfg, name, label=None, copy_from="default", apps=None):
        updated = copy.deepcopy(cfg)
        updated.setdefault("profiles", {})[name] = {
            "label": label or name,
            "apps": list(apps or []),
            "mappings": {},
        }
        return updated

    def test_defaults_to_generic_layout_without_connected_device(self):
        backend = self._make_backend()

        self.assertEqual(backend.effectiveDeviceLayoutKey, "generic_mouse")
        self.assertFalse(backend.hasInteractiveDeviceLayout)

    def test_device_selection_keeps_shortcuts_and_ignores_keyboards(self):
        engine = _FakeEngine()
        engine.select_logitech_device = unittest.mock.Mock()
        backend = self._make_backend(engine=engine)
        before = copy.deepcopy(backend._cfg["profiles"])
        backend._device_inventory_snapshot = {"devices": [
            {"identity": "mouse1", "mouse": True, "name": "MX Master 2S", "kind": "mouse", "serial": "12345678"},
            {"identity": "keyboard1", "mouse": False, "kind": "keyboard"},
        ]}
        with patch("ui.backend.save_config"):
            backend.selectLogitechDevice("keyboard1")
            engine.select_logitech_device.assert_not_called()
            backend.selectLogitechDevice("mouse1")
        self.assertEqual(backend.preferredLogitechDeviceId, "mouse1")
        self.assertEqual(backend._cfg["profiles"], before)
        self.assertEqual(engine.select_logitech_device.call_args.args[0]["identity"], "mouse1")

    def test_selecting_auto_clears_an_explicit_preference(self):
        engine = _FakeEngine()
        engine.select_logitech_device = unittest.mock.Mock()
        backend = self._make_backend(engine=engine)
        backend._cfg["settings"]["preferred_logi_device"] = {"identity": "mouse1"}
        with patch("ui.backend.save_config") as save:
            backend.selectLogitechDevice("")
        self.assertEqual(backend.preferredLogitechDeviceId, "")
        self.assertEqual(save.call_args.args[0]["settings"]["preferred_logi_device"], {})
        engine.select_logitech_device.assert_called_once_with({})

    def test_verified_legacy_ble_selection_displays_without_rewriting_settings(self):
        backend = self._make_backend()
        preferred = {"identity": "legacy-path", "name": "MX Master 2S", "serial": "", "kind": "mouse"}
        backend._cfg["settings"]["preferred_logi_device"] = dict(preferred)
        backend._cfg["settings"]["language"] = "zh_CN"
        backend._device_inventory_snapshot = {"status": "ready", "selected": "physical-ble", "devices": [
            {"identity": "physical-ble", "identity_aliases": ["legacy-path"], "mouse": True,
             "name": "MX Master 2S", "kind": "mouse", "serial": "", "slot": 255,
             "online": True, "status": "online", "model_confirmed": True, "transport": "Bluetooth"},
        ]}
        with patch("ui.backend.save_config") as save:
            self.assertEqual(backend.preferredLogitechDeviceId, "physical-ble")
            self.assertEqual(backend.managedLogitechDeviceLabel, "MX Master 2S")
            self.assertEqual(len(backend.logitechDeviceChoices), 2)
            self.assertNotIn("不在线", backend.deviceDiscoveryMessage)
            save.assert_not_called()
        self.assertEqual(backend._cfg["settings"]["preferred_logi_device"], preferred)

    def test_legacy_ble_display_refuses_ambiguous_or_serial_mismatched_aliases(self):
        backend = self._make_backend()
        backend._cfg["settings"]["preferred_logi_device"] = {"identity": "legacy", "kind": "mouse"}
        device = {"identity": "ble", "identity_aliases": ["legacy"], "mouse": True,
                  "name": "MX Master 2S", "serial": "", "kind": "mouse", "online": True}
        backend._device_inventory_snapshot = {"devices": [device, dict(device)]}
        self.assertEqual(backend.preferredLogitechDeviceId, "legacy")
        backend._device_inventory_snapshot["devices"] = [dict(device, serial="12345678")]
        self.assertEqual(backend.preferredLogitechDeviceId, "legacy")
        backend._device_inventory_snapshot["devices"] = [device]
        backend._cfg["settings"]["preferred_logi_device"]["serial"] = "87654321"
        self.assertEqual(backend.preferredLogitechDeviceId, "legacy")

    def test_device_selection_save_failure_keeps_previous_target(self):
        engine = _FakeEngine()
        engine.select_logitech_device = unittest.mock.Mock()
        backend = self._make_backend(engine=engine)
        backend._cfg["settings"]["preferred_logi_device"] = {"identity": "previous", "name": "Old Mouse"}
        backend._device_inventory_snapshot = {"devices": [{"identity": "new", "mouse": True}]}
        with patch("ui.backend.save_config", side_effect=OSError("disk unavailable")):
            backend.selectLogitechDevice("new")
        self.assertEqual(backend.preferredLogitechDeviceId, "previous")
        engine.select_logitech_device.assert_not_called()

    def test_device_choices_and_scan_message_follow_language(self):
        backend = self._make_backend()
        backend._device_inventory_snapshot = {"status": "ready", "devices": [
            {"identity": "mouse1", "mouse": True, "name": "MX Master 2S", "slot": 2,
             "transport": "USB Receiver", "online": True, "status": "online", "model_confirmed": True},
        ]}
        backend._cfg["settings"]["language"] = "zh_CN"
        self.assertIn("槽位 2", backend.logitechDeviceChoices[1]["label"])
        self.assertIn("在线", backend.logitechDeviceChoices[1]["label"])
        self.assertIn("USB 接收器", backend.logitechDeviceChoices[1]["label"])
        self.assertNotIn("USB Receiver", backend.logitechDeviceChoices[1]["label"])
        self.assertNotIn("mouse.device_", backend.deviceDiscoveryMessage)
        backend._cfg["settings"]["language"] = "en"
        self.assertIn("slot 2", backend.logitechDeviceChoices[1]["label"])
        self.assertIn("USB Receiver", backend.logitechDeviceChoices[1]["label"])

    def test_header_shows_actual_automatic_target_and_follows_language(self):
        backend = self._make_backend()
        backend._device_inventory_snapshot = {"selected": "mouse1", "devices": [
            {"identity": "mouse1", "mouse": True, "name": "MX Master 2S", "online": True},
            {"identity": "mouse2", "mouse": True, "name": "G502 HERO", "online": True},
        ]}
        backend._cfg["settings"]["language"] = "zh_CN"
        self.assertEqual(backend.managedLogitechDeviceLabel, "MX Master 2S · 自动")
        backend._cfg["settings"]["language"] = "en"
        self.assertEqual(backend.managedLogitechDeviceLabel, "MX Master 2S · Automatic")

    def test_header_explicit_absent_target_never_shows_other_online_mouse(self):
        backend = self._make_backend()
        backend._cfg["settings"]["language"] = "zh_CN"
        backend._cfg["settings"]["preferred_logi_device"] = {"identity": "saved", "name": "MX Master 2S"}
        backend._device_inventory_snapshot = {"selected": "other", "devices": [
            {"identity": "other", "mouse": True, "name": "G502 HERO", "online": True},
        ]}
        self.assertEqual(backend.managedLogitechDeviceLabel, "MX Master 2S · 离线")

    def test_header_explicit_target_has_no_automatic_marker(self):
        backend = self._make_backend()
        backend._cfg["settings"]["preferred_logi_device"] = {"identity": "mouse1"}
        backend._device_inventory_snapshot = {"selected": "mouse1", "devices": [
            {"identity": "mouse1", "mouse": True, "name": "MX Master 2S", "online": True},
        ]}
        self.assertEqual(backend.managedLogitechDeviceLabel, "MX Master 2S")

    def test_empty_automatic_header_does_not_guess_an_offline_mouse(self):
        backend = self._make_backend()
        backend._cfg["settings"]["language"] = "zh_CN"
        backend._device_inventory_snapshot = {"selected": "", "devices": [
            {"identity": "mouse1", "mouse": True, "name": "MX Master 2S", "online": False},
        ]}
        self.assertEqual(backend.managedLogitechDeviceLabel, "自动选择（第一只可用鼠标）")

    def test_connection_badge_translates_without_changing_transport_identity(self):
        backend = self._make_backend()
        for language, expected in [("zh_CN", "USB 接收器"), ("zh_TW", "USB 接收器"), ("en", "USB Receiver")]:
            backend._cfg["settings"]["language"] = language
            backend._connected_device_transport = "USB Receiver"
            self.assertEqual(backend.connectionType, expected)
            self.assertEqual(backend._connected_device_transport, "USB Receiver")
        backend._cfg["settings"]["language"] = "zh_CN"
        for transport, expected in [("Bluetooth", "蓝牙"), ("Logi Bolt", "Logi Bolt 接收器"),
                                    ("USB", "USB 有线"), ("Bluetooth Low Energy", "低功耗蓝牙"),
                                    ("custom transport", "custom transport"), ("", "")]:
            backend._connected_device_transport = transport
            self.assertEqual(backend.connectionType, expected)

    def test_switching_connected_device_updates_layout_without_changing_shortcuts(self):
        from core.logi_devices import build_connected_device_info
        device = build_connected_device_info(product_name="MX Master 2S", transport="USB Receiver")
        engine = _FakeEngine(device_connected=True, connected_device=device)
        backend = self._make_backend(engine=engine)
        before = copy.deepcopy(backend._cfg["profiles"])
        first_layout = backend.effectiveDeviceLayoutKey
        engine.connected_device = build_connected_device_info(product_id=0xC08B, product_name="G502 HERO", transport="USB")
        with patch("ui.backend.save_config"):
            backend._sync_connected_device_info()
        self.assertNotEqual(backend.effectiveDeviceLayoutKey, first_layout)
        self.assertEqual(backend.effectiveDeviceLayoutKey, "g502")
        self.assertEqual(backend.deviceLayoutOverrideKey, "")
        self.assertEqual(backend._cfg["profiles"], before)

    def test_config_import_applies_saved_device_preference(self):
        engine = _FakeEngine()
        engine.select_logitech_device = unittest.mock.Mock()
        backend = self._make_backend(engine=engine)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["preferred_logi_device"] = {"identity": "saved"}
        backend._sync_after_user_config_import(cfg)
        engine.select_logitech_device.assert_called_once_with({"identity": "saved"})

    def test_start_g502_raw_hid_learning_enables_debug_and_calls_engine(self):
        engine = _FakeEngine()
        backend = self._make_backend(engine=engine)

        backend.startG502RawHidLearning()

        self.assertTrue(backend.debugMode)
        self.assertTrue(engine.debug_enabled)
        self.assertEqual(engine.raw_hid_learning_requests, [60])

    def test_selected_language_localizes_status_and_debug_messages(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg.setdefault("settings", {})["language"] = "en"
        backend = self._make_backend(cfg=cfg)
        statuses = []
        backend.statusMessage.connect(statuses.append)

        with patch("ui.backend.save_config") as save_config_mock:
            backend.setLanguage("zh_CN")
        save_config_mock.assert_called_once_with(backend._cfg)
        self.assertEqual(backend._cfg["settings"]["language"], "zh_CN")

        backend._emit_status_text("G502 onboard buttons unlocked")
        backend._append_debug_line("Mouse connected")
        backend._append_debug_line(r"G502 onboard backup: C:\backup.json")
        backend._append_debug_line("G502 onboard unlock: DPI down -> F14")
        backend._append_debug_line(
            "G502 onboard operation failed: No G502 onboard backup file was found"
        )

        self.assertEqual(
            statuses,
            [translate_string("zh_CN", "status.g502_onboard_unlocked")],
        )
        self.assertIn("鼠标已连接", backend.debugLog)
        self.assertIn(r"G502 板载备份：C:\backup.json", backend.debugLog)
        self.assertIn("G502 板载解锁：DPI 降低 → F14", backend.debugLog)
        self.assertIn("G502 板载操作失败：未找到 G502 板载备份文件", backend.debugLog)

    def test_export_user_config_slot_uses_file_dialog_and_reports_success(self):
        backend = self._make_backend()
        statuses = []
        backend.statusMessage.connect(statuses.append)

        with (
            patch(
                "PySide6.QtWidgets.QFileDialog.getSaveFileName",
                return_value=("C:/tmp/Mouser-settings.zip", ""),
            ),
            patch(
                "ui.backend.export_user_config",
                return_value="C:/tmp/Mouser-settings.zip",
            ) as export_mock,
        ):
            backend.exportUserConfig()

        export_mock.assert_called_once_with("C:/tmp/Mouser-settings.zip")
        self.assertTrue(statuses)
        self.assertIn("C:/tmp/Mouser-settings.zip", statuses[-1])

    def test_import_user_config_slot_refreshes_config_engine_and_signals(self):
        engine = _FakeEngine()
        backend = self._make_backend(engine=engine)
        imported = copy.deepcopy(DEFAULT_CONFIG)
        imported["settings"]["language"] = "zh_CN"
        imported["profiles"]["default"]["mappings"]["middle"] = "paste"
        statuses = []
        imported_languages = []
        settings_changes = []
        mappings_changes = []
        profiles_changes = []
        active_profile_changes = []
        backend.statusMessage.connect(statuses.append)
        backend.userConfigImported.connect(imported_languages.append)
        backend.settingsChanged.connect(lambda: settings_changes.append(True))
        backend.mappingsChanged.connect(lambda: mappings_changes.append(True))
        backend.profilesChanged.connect(lambda: profiles_changes.append(True))
        backend.activeProfileChanged.connect(lambda: active_profile_changes.append(True))

        with (
            patch(
                "PySide6.QtWidgets.QFileDialog.getOpenFileName",
                return_value=("C:/tmp/Mouser-settings.zip", ""),
            ),
            patch("ui.backend.import_user_config", return_value=imported) as import_mock,
        ):
            backend.importUserConfig()

        import_mock.assert_called_once_with("C:/tmp/Mouser-settings.zip")
        self.assertEqual(backend._cfg["settings"]["language"], "zh_CN")
        self.assertEqual(engine.cfg["settings"]["language"], "zh_CN")
        self.assertEqual(engine.reload_mappings_count, 1)
        self.assertEqual(imported_languages, ["zh_CN"])
        self.assertTrue(settings_changes)
        self.assertTrue(mappings_changes)
        self.assertTrue(profiles_changes)
        self.assertTrue(active_profile_changes)
        self.assertEqual(statuses[-1], translate_string("zh_CN", "status.config_imported"))

    def test_import_user_config_slot_explains_app_zip_mixup(self):
        from core.config import ConfigImportError

        backend = self._make_backend()
        statuses = []
        backend.statusMessage.connect(statuses.append)

        with (
            patch(
                "PySide6.QtWidgets.QFileDialog.getOpenFileName",
                return_value=("C:/tmp/Mouser-G502-3.7.16.zip", ""),
            ),
            patch(
                "ui.backend.import_user_config",
                side_effect=ConfigImportError(
                    "not_config_backup",
                    "not a personal settings backup",
                ),
            ) as import_mock,
        ):
            backend.importUserConfig()

        import_mock.assert_called_once_with("C:/tmp/Mouser-G502-3.7.16.zip")
        self.assertEqual(
            statuses[-1],
            translate_string("en", "status.config_import_wrong_zip"),
        )

    def test_device_image_source_uses_encoded_file_url(self):
        backend = self._make_backend(root_dir="/tmp/Mouser Build")

        expected = QUrl.fromLocalFile(
            os.path.abspath("/tmp/Mouser Build/images/icons/mouse-simple.svg")
        ).toString()

        self.assertEqual(backend.deviceImageSource, expected)

    def test_mx_anywhere_2s_hotspots_expose_horizontal_scroll(self):
        device = SimpleNamespace(
            key="mx_anywhere_2s",
            display_name="MX Anywhere 2S",
            dpi_min=200,
            dpi_max=4000,
            ui_layout="mx_anywhere_2s",
            supported_buttons=("middle", "hscroll_left", "hscroll_right"),
        )
        backend = self._make_backend(
            engine=_FakeEngine(device_connected=True, connected_device=device)
        )

        hscroll_hotspots = [
            hotspot
            for hotspot in backend.deviceHotspots
            if hotspot.get("isHScroll")
        ]

        self.assertEqual(len(hscroll_hotspots), 1)
        self.assertEqual(hscroll_hotspots[0]["buttonKey"], "hscroll_left")
        self.assertEqual(hscroll_hotspots[0]["summaryType"], "hscroll")
        self.assertTrue(hscroll_hotspots[0]["isHScroll"])

    def test_update_checks_disabled_do_not_start_timer(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg.setdefault("settings", {})["check_for_updates"] = False

        backend = self._make_backend(cfg=cfg)

        self.assertFalse(backend.checkForUpdates)
        self.assertFalse(backend._update_timer.isActive())

    def test_disabled_automatic_update_check_does_not_start_thread(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg.setdefault("settings", {})["check_for_updates"] = False
        backend = self._make_backend(cfg=cfg)

        with patch("ui.backend.threading.Thread") as thread_cls:
            backend._startUpdateCheck(manual=False)

        thread_cls.assert_not_called()
        self.assertFalse(backend._update_check_in_progress)

    def test_manual_update_check_triggers_immediate_fetch(self):
        backend = self._make_backend()

        with patch.object(backend, "_startUpdateCheck") as start_check:
            backend.manualCheckForUpdates()

        start_check.assert_called_once_with(manual=True)

    def test_prepare_latest_update_uses_manual_fallback_for_macos(self):
        from pathlib import Path

        from core.update_installer import (
            APP_ID,
            RuntimeLocation,
            UpdateAsset,
            UpdateManifest,
        )

        backend = self._make_backend()
        backend._latest_update_version = "3.7.0"
        backend._update_state = UpdateCheckState(highest_trusted_build=30699)
        manifest = UpdateManifest(
            schema=1,
            app_id=APP_ID,
            channel="stable",
            version="3.7.0",
            tag="v3.7.0",
            build_number=30700,
            expires_at="2026-06-01T00:00:00Z",
            commit="abc",
            release_notes_url="https://example.test",
            assets={
                "macos-arm64": UpdateAsset(
                    "macos-arm64",
                    "Mouser-macOS.zip",
                    "https://example.test/Mouser-macOS.zip",
                    1,
                    "a" * 64,
                )
            },
        )
        runtime = RuntimeLocation(
            executable=Path("/Applications/Mouser.app/Contents/MacOS/Mouser"),
            install_root=Path("/Applications/Mouser.app"),
            app_data_dir=Path("/tmp/mouser"),
            frozen=True,
            platform_key="macos-arm64",
            update_supported=False,
        )

        with (
            patch("ui.backend.fetch_update_manifest_for_release", return_value=manifest) as fetch_manifest,
            patch("ui.backend.locate_runtime", return_value=runtime),
        ):
            backend._runPrepareLatestUpdate()
            _ensure_qapp().processEvents()

        fetch_manifest.assert_called_once_with(
            "v3.7.0",
            repo="meiyoutou/Mouser-G502",
            highest_trusted_build=30699,
        )
        self.assertEqual(backend.updateInstallStatus, "manual_fallback")
        self.assertFalse(backend.updateInstallCanInstall)
        self.assertEqual(backend.updateInstallMessage, "macos")

    def test_prepare_latest_update_keeps_windows_install_hidden_by_default(self):
        from pathlib import Path

        from core.update_installer import (
            APP_ID,
            RuntimeLocation,
            UpdateAsset,
            UpdateManifest,
        )

        backend = self._make_backend()
        backend._latest_update_version = "3.7.0"
        manifest = UpdateManifest(
            schema=1,
            app_id=APP_ID,
            channel="stable",
            version="3.7.0",
            tag="v3.7.0",
            build_number=30700,
            expires_at="2026-06-01T00:00:00Z",
            commit="abc",
            release_notes_url="https://example.test",
            assets={
                "windows-x64": UpdateAsset(
                    "windows-x64",
                    "Mouser-Windows.zip",
                    "https://example.test/Mouser-Windows.zip",
                    1,
                    "a" * 64,
                )
            },
        )
        runtime = RuntimeLocation(
            executable=Path("C:/Mouser/Mouser.exe"),
            install_root=Path("C:/Mouser"),
            app_data_dir=Path("C:/Users/test/AppData/Local/Mouser"),
            frozen=True,
            platform_key="windows-x64",
            update_supported=True,
        )

        with (
            patch.dict("os.environ", {}, clear=True),
            patch("ui.backend.fetch_update_manifest_for_release", return_value=manifest),
            patch("ui.backend.locate_runtime", return_value=runtime),
            patch("ui.backend.prepare_downloaded_asset") as prepare_asset,
        ):
            backend._runPrepareLatestUpdate()
            _ensure_qapp().processEvents()
            prepare_asset.assert_not_called()
            self.assertEqual(backend.updateInstallStatus, "manual_fallback")
            self.assertFalse(backend.updateInstallCanInstall)
            self.assertEqual(backend.updateInstallMessage, "windows")
            self.assertFalse(backend.updateInstallEnabled)

    def test_prepare_latest_update_uses_manual_fallback_for_unsupported_windows_runtime(self):
        from pathlib import Path

        from core.update_installer import (
            APP_ID,
            RuntimeLocation,
            UpdateAsset,
            UpdateManifest,
        )

        backend = self._make_backend()
        backend._latest_update_version = "3.7.0"
        manifest = UpdateManifest(
            schema=1,
            app_id=APP_ID,
            channel="stable",
            version="3.7.0",
            tag="v3.7.0",
            build_number=30700,
            expires_at="2026-06-01T00:00:00Z",
            commit="abc",
            release_notes_url="https://example.test",
            assets={
                "windows-x64": UpdateAsset(
                    "windows-x64",
                    "Mouser-Windows.zip",
                    "https://example.test/Mouser-Windows.zip",
                    1,
                    "a" * 64,
                )
            },
        )
        runtime = RuntimeLocation(
            executable=Path("C:/Program Files/Mouser/Mouser.exe"),
            install_root=Path("C:/Program Files/Mouser"),
            app_data_dir=Path("C:/Users/test/AppData/Local/Mouser"),
            frozen=True,
            platform_key="windows-x64",
            update_supported=False,
            reason="install path not writable",
        )

        with (
            patch.dict("os.environ", {"MOUSER_ENABLE_UPDATE_INSTALL": "1"}),
            patch("ui.backend.fetch_update_manifest_for_release", return_value=manifest),
            patch("ui.backend.locate_runtime", return_value=runtime),
            patch("ui.backend.prepare_downloaded_asset") as prepare_asset,
        ):
            backend._runPrepareLatestUpdate()
            _ensure_qapp().processEvents()

            prepare_asset.assert_not_called()
            self.assertEqual(backend.updateInstallStatus, "manual_fallback")
            self.assertFalse(backend.updateInstallCanInstall)
            self.assertEqual(backend.updateInstallMessage, "windows")
            self.assertTrue(backend.updateInstallEnabled)

    def test_prepare_latest_update_stages_windows_bundle_next_to_install_root(self):
        from core.update_installer import (
            APP_ID,
            RuntimeLocation,
            StagedUpdate,
            UpdateAsset,
            UpdateManifest,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install = root / "Mouser"
            install.mkdir()
            backend = self._make_backend()
            backend._latest_update_version = "3.7.0"
            manifest = UpdateManifest(
                schema=1,
                app_id=APP_ID,
                channel="stable",
                version="3.7.0",
                tag="v3.7.0",
                build_number=30700,
                expires_at="2026-06-01T00:00:00Z",
                commit="abc",
                release_notes_url="https://example.test",
                assets={
                    "windows-x64": UpdateAsset(
                        "windows-x64",
                        "Mouser-Windows.zip",
                        "https://example.test/Mouser-Windows.zip",
                        1,
                        "a" * 64,
                    )
                },
            )
            runtime = RuntimeLocation(
                executable=install / "Mouser.exe",
                install_root=install,
                app_data_dir=root / "data",
                frozen=True,
                platform_key="windows-x64",
                update_supported=True,
            )
            archive = root / "Mouser-Windows.zip"
            staged_app = root / ".Mouser.update-v3.7.0-1234" / "Mouser"
            staged = StagedUpdate(
                archive_path=archive,
                stage_dir=staged_app.parent,
                app_root=staged_app,
                platform_key="windows-x64",
                asset_name="Mouser-Windows.zip",
            )

            with (
                patch.dict("os.environ", {"MOUSER_ENABLE_UPDATE_INSTALL": "1"}),
                patch("ui.backend.fetch_update_manifest_for_release", return_value=manifest),
                patch("ui.backend.locate_runtime", return_value=runtime),
                patch("ui.backend.prepare_downloaded_asset", return_value=archive),
                patch("ui.backend.extract_validated_zip", return_value=staged) as extract_zip,
                patch("ui.backend.os.getpid", return_value=1234),
            ):
                backend._runPrepareLatestUpdate()
                _ensure_qapp().processEvents()

            extract_zip.assert_called_once()
            stage_arg = extract_zip.call_args.args[1]
            self.assertEqual(stage_arg.parent, install.resolve().parent)
            self.assertEqual(stage_arg.name, ".Mouser.update-v3.7.0-1234")
            self.assertEqual(backend.updateInstallStatus, "ready_to_install")
            self.assertTrue(backend.updateInstallCanInstall)

    def test_install_prepared_update_launches_helper_and_quits(self):
        backend = self._make_backend()
        backend._pending_update_plan_path = "/tmp/pending-update.json"
        backend._update_install_can_install = True

        with (
            patch.dict("os.environ", {"MOUSER_ENABLE_UPDATE_INSTALL": "1"}),
            patch("ui.backend.launch_windows_update_helper") as launch_helper,
            patch("ui.backend.QCoreApplication.quit") as quit_app,
        ):
            backend.installPreparedUpdate()

        launch_helper.assert_called_once_with("/tmp/pending-update.json", helper_dir=None)
        quit_app.assert_called_once()
        self.assertEqual(backend.updateInstallStatus, "installing")

    def test_install_prepared_update_restarts_engine_when_helper_launch_fails(self):
        engine = _FakeEngine()
        backend = self._make_backend(engine=engine)
        backend._pending_update_plan_path = "/tmp/pending-update.json"
        backend._update_install_can_install = True

        with (
            patch.dict("os.environ", {"MOUSER_ENABLE_UPDATE_INSTALL": "1"}),
            patch(
                "ui.backend.launch_windows_update_helper",
                side_effect=OSError("helper failed"),
            ),
            patch("ui.backend.QCoreApplication.quit") as quit_app,
        ):
            backend.installPreparedUpdate()

        self.assertEqual(engine.stop_count, 1)
        self.assertEqual(engine.start_count, 1)
        quit_app.assert_not_called()
        self.assertEqual(backend.updateInstallStatus, "error")

    def test_cancel_update_preparation_sets_inline_cancelled_state(self):
        backend = self._make_backend()
        backend._update_install_status = "downloading"

        backend.cancelUpdatePreparation()

        self.assertTrue(backend._update_cancel.is_set())
        self.assertEqual(backend.updateInstallStatus, "cancelled")

    def test_cancel_before_prepare_worker_runs_does_not_fetch_metadata(self):
        from core.update_installer import RuntimeLocation

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            backend = self._make_backend()
            backend._latest_update_version = "3.7.0"
            runtime = RuntimeLocation(
                executable=data / "Mouser.exe",
                install_root=data,
                app_data_dir=data,
                frozen=True,
                platform_key="windows-x64",
                update_supported=True,
            )
            captured = {}

            def make_thread(*, target, name, daemon):
                captured["target"] = target
                captured["name"] = name
                captured["daemon"] = daemon
                return SimpleNamespace(start=lambda: None)

            with patch("ui.backend.threading.Thread", side_effect=make_thread):
                backend.prepareLatestUpdate()

            self.assertEqual(captured["name"], "MouserPrepareUpdate")
            self.assertTrue(captured["daemon"])

            backend.cancelUpdatePreparation()
            with (
                patch("ui.backend.fetch_update_manifest_for_release") as fetch_manifest,
                patch("ui.backend.locate_runtime", return_value=runtime),
            ):
                captured["target"]()
                _ensure_qapp().processEvents()

            fetch_manifest.assert_not_called()
            self.assertEqual(backend.updateInstallStatus, "cancelled")
            self.assertFalse(backend.updateInstallCanInstall)

    def test_cancel_during_metadata_fetch_keeps_cancelled_state(self):
        from pathlib import Path

        from core.update_installer import APP_ID, RuntimeLocation, UpdateAsset, UpdateManifest

        backend = self._make_backend()
        backend._latest_update_version = "3.7.0"
        manifest = UpdateManifest(
            schema=1,
            app_id=APP_ID,
            channel="stable",
            version="3.7.0",
            tag="v3.7.0",
            build_number=30700,
            expires_at="2026-06-01T00:00:00Z",
            commit="abc",
            release_notes_url="https://example.test",
            assets={
                "macos-arm64": UpdateAsset(
                    "macos-arm64",
                    "Mouser-macOS.zip",
                    "https://example.test/Mouser-macOS.zip",
                    1,
                    "a" * 64,
                )
            },
        )
        runtime = RuntimeLocation(
            executable=Path("/Applications/Mouser.app/Contents/MacOS/Mouser"),
            install_root=Path("/Applications/Mouser.app"),
            app_data_dir=Path("/tmp/mouser"),
            frozen=True,
            platform_key="macos-arm64",
            update_supported=False,
        )

        def fetch_and_cancel(*args, **kwargs):
            backend._update_cancel.set()
            return manifest

        with (
            patch("ui.backend.fetch_update_manifest_for_release", side_effect=fetch_and_cancel),
            patch("ui.backend.locate_runtime", return_value=runtime),
        ):
            backend._runPrepareLatestUpdate()
            _ensure_qapp().processEvents()

        self.assertEqual(backend.updateInstallStatus, "cancelled")
        self.assertFalse(backend.updateInstallCanInstall)

    def test_prepare_latest_update_cleans_install_adjacent_stage_on_error(self):
        from core.update_installer import (
            APP_ID,
            RuntimeLocation,
            UpdateAsset,
            UpdateInstallError,
            UpdateManifest,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install = root / "Mouser"
            install.mkdir()
            backend = self._make_backend()
            backend._latest_update_version = "3.7.0"
            manifest = UpdateManifest(
                schema=1,
                app_id=APP_ID,
                channel="stable",
                version="3.7.0",
                tag="v3.7.0",
                build_number=30700,
                expires_at="2026-06-01T00:00:00Z",
                commit="abc",
                release_notes_url="https://example.test",
                assets={
                    "windows-x64": UpdateAsset(
                        "windows-x64",
                        "Mouser-Windows.zip",
                        "https://example.test/Mouser-Windows.zip",
                        1,
                        "a" * 64,
                    )
                },
            )
            runtime = RuntimeLocation(
                executable=install / "Mouser.exe",
                install_root=install,
                app_data_dir=root / "data",
                frozen=True,
                platform_key="windows-x64",
                update_supported=True,
            )
            archive = root / "Mouser-Windows.zip"
            stage_dir = root / ".Mouser.update-v3.7.0-1234"

            def fail_extract(_archive, stage_arg, **_kwargs):
                self.assertEqual(stage_arg, stage_dir)
                stage_arg.mkdir(parents=True)
                (stage_arg / "partial.txt").write_text("partial", encoding="utf-8")
                raise UpdateInstallError("bad_archive", "bad archive")

            with (
                patch.dict("os.environ", {"MOUSER_ENABLE_UPDATE_INSTALL": "1"}),
                patch("ui.backend.fetch_update_manifest_for_release", return_value=manifest),
                patch("ui.backend.locate_runtime", return_value=runtime),
                patch("ui.backend.prepare_downloaded_asset", return_value=archive),
                patch("ui.backend.same_volume_windows_stage_dir", return_value=stage_dir),
                patch("ui.backend.extract_validated_zip", side_effect=fail_extract),
            ):
                backend._runPrepareLatestUpdate()
                _ensure_qapp().processEvents()

            self.assertEqual(backend.updateInstallStatus, "error")
            self.assertEqual(backend.updateInstallMessage, "bad_archive")
            self.assertFalse(stage_dir.exists())

    def test_startup_consumes_successful_update_marker_and_persists_build_number(self):
        from core.update_installer import RuntimeLocation

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            marker = data / "last-update-result.txt"
            marker.write_text(
                json.dumps(
                    {"status": "installed", "version": "3.7.0", "build_number": 30700}
                ),
                encoding="utf-8",
            )
            runtime = RuntimeLocation(
                executable=data / "Mouser.exe",
                install_root=data,
                app_data_dir=data,
                frozen=True,
                platform_key="windows-x64",
                update_supported=True,
            )
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg.setdefault("settings", {})["update_check_state"] = {
                "highest_trusted_build": 30600
            }

            with (
                patch("ui.backend.load_config", return_value=cfg),
                patch("ui.backend.save_config") as save_config,
                patch("ui.backend.supports_login_startup", return_value=False),
                patch("ui.backend.locate_runtime", return_value=runtime),
            ):
                backend = Backend(engine=_FakeEngine())

            self.assertFalse(marker.exists())
            self.assertEqual(backend.updateInstallStatus, "installed")
            self.assertEqual(backend.updateInstallMessage, "3.7.0")
            self.assertEqual(backend._update_state.highest_trusted_build, 30700)
            save_config.assert_called_with(backend._cfg)

    def test_update_check_result_persists_state_on_main_thread(self):
        backend = self._make_backend()
        state = {
            "last_check": 10.0,
            "etag": '"abc"',
            "last_modified": "Wed, 13 May 2026 00:00:00 GMT",
            "backoff_until": 0.0,
            "last_seen_latest_version": "v3.7.1",
            "skipped_version": "",
        }

        with patch("ui.backend.save_config") as save_config:
            backend._handleUpdateCheckFinished(False, True, state)

        self.assertEqual(
            backend._cfg["settings"]["update_check_state"]["etag"], '"abc"'
        )
        self.assertEqual(backend._update_state.last_seen_latest_version, "v3.7.1")
        save_config.assert_called_once_with(backend._cfg)

    def test_disconnected_override_request_does_not_persist(self):
        backend = self._make_backend()
        backend._connected_device_key = "mx_master_3"
        backend.setDeviceLayoutOverride("mx_master")

        overrides = backend._cfg.get("settings", {}).get("device_layout_overrides", {})
        self.assertEqual(overrides, {})

    def test_connected_device_can_override_exact_layout_with_family_layout(self):
        device = SimpleNamespace(
            key="mx_master_4",
            display_name="MX Master 4",
            dpi_min=200,
            dpi_max=8000,
            ui_layout="mx_master_4",
            supported_buttons=("middle", "xbutton1", "xbutton2"),
        )

        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=False),
        ):
            backend = Backend(engine=_FakeEngine(device_connected=True, connected_device=device))
            backend.setDeviceLayoutOverride("mx_master")

        overrides = backend._cfg.get("settings", {}).get("device_layout_overrides", {})
        self.assertEqual(overrides, {"mx_master_4": "mx_master"})
        self.assertEqual(backend.effectiveDeviceLayoutKey, "mx_master")

    def test_connected_device_supported_buttons_filter_mapping_list(self):
        device = SimpleNamespace(
            key="mx_master_3s",
            display_name="MX Master 3S",
            dpi_min=200,
            dpi_max=8000,
            ui_layout="mx_master_3s",
            supported_buttons=("middle", "xbutton1"),
        )

        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=False),
        ):
            backend = Backend(engine=_FakeEngine(device_connected=True, connected_device=device))

        button_keys = [button["key"] for button in backend.buttons]
        self.assertIn("middle", button_keys)
        self.assertIn("xbutton1", button_keys)
        self.assertNotIn("gesture", button_keys)
        self.assertNotIn("mode_shift", button_keys)

    def test_g502_layout_exposes_extra_configurable_buttons(self):
        device = SimpleNamespace(
            key="g502_hero",
            display_name="G502 HERO",
            dpi_min=100,
            dpi_max=25600,
            ui_layout="g502",
            supported_buttons=G502_OS_LEVEL_BUTTONS,
        )

        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=False),
        ):
            backend = Backend(engine=_FakeEngine(device_connected=True, connected_device=device))

        self.assertTrue(backend.hasInteractiveDeviceLayout)
        self.assertEqual(backend.effectiveDeviceLayoutKey, "g502")
        self.assertEqual(
            [button["key"] for button in backend.buttons],
            [
                "middle",
                "xbutton1",
                "xbutton2",
                "g502_dpi_shift",
                "g502_dpi_down",
                "g502_dpi_up",
                "g502_profile_cycle",
                "hscroll_left",
                "hscroll_right",
            ],
        )
        self.assertEqual(
            [button["name"] for button in backend.buttons],
            [
                "Wheel click",
                "Back thumb button",
                "Forward thumb button",
                "DPI Shift / sniper",
                "DPI down",
                "DPI up",
                "Profile cycle",
                "Wheel tilt left",
                "Wheel tilt right",
            ],
        )
        hotspots = {hotspot["buttonKey"]: hotspot for hotspot in backend.deviceHotspots}
        self.assertEqual(hotspots["g502_dpi_shift"]["status"], "conditional")
        self.assertEqual(hotspots["g502_dpi_down"]["status"], "conditional")
        self.assertEqual(hotspots["g502_dpi_up"]["status"], "conditional")
        self.assertEqual(hotspots["g502_profile_cycle"]["status"], "conditional")
        self.assertEqual(hotspots["g502_left_click"]["status"], "readonly")
        self.assertEqual(hotspots["g502_wheel_mode_shift"]["status"], "readonly")

    def test_disconnect_clears_stale_linux_device_identity_and_layout(self):
        device = SimpleNamespace(
            key="mx_master_3",
            display_name="MX Master 3S",
            dpi_min=200,
            dpi_max=8000,
            ui_layout="mx_master_3",
        )

        def fake_layout(key):
            return {"key": key, "interactive": key != "generic_mouse"}

        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=False),
            patch("ui.backend.get_device_layout", side_effect=fake_layout),
        ):
            backend = Backend(engine=_FakeEngine(device_connected=True, connected_device=device))
            self.assertTrue(backend.mouseConnected)
            self.assertEqual(backend.connectedDeviceKey, "mx_master_3")
            self.assertEqual(backend.effectiveDeviceLayoutKey, "mx_master_3")
            backend._battery_level = 42
            backend._battery_charging = True
            backend._battery_updated_at = 1000
            backend._battery_stale = True

            backend._handleConnectionChange(False)

        self.assertFalse(backend.mouseConnected)
        self.assertEqual(backend.connectedDeviceKey, "")
        self.assertEqual(backend.effectiveDeviceLayoutKey, "generic_mouse")
        self.assertEqual(backend.batteryLevel, -1)
        self.assertFalse(backend.batteryCharging)
        self.assertFalse(backend.batteryStale)
        self.assertEqual(backend.batteryLastUpdatedText, translate_string("en", "mouse.battery_unknown"))

    def test_refresh_updates_hid_features_without_reemitting_connection_edge(self):
        device = SimpleNamespace(
            key="mx_master_3",
            display_name="MX Master 3S",
            dpi_min=200,
            dpi_max=8000,
            ui_layout="mx_master_3",
        )

        def fake_layout(key):
            return {"key": key, "interactive": key != "generic_mouse"}

        engine = _FakeEngine(
            device_connected=True,
            connected_device=None,
            hid_features_ready=False,
            smart_shift_supported=False,
        )

        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=False),
            patch("ui.backend.get_device_layout", side_effect=fake_layout),
        ):
            backend = Backend(engine=engine)
            mouse_notifications = []
            hid_notifications = []
            backend.mouseConnectedChanged.connect(lambda: mouse_notifications.append(True))
            backend.hidFeaturesReadyChanged.connect(lambda: hid_notifications.append(True))

            engine.connected_device = device
            engine.hid_features_ready = True
            engine.smart_shift_supported = True
            backend._handleConnectionChange(True)

        self.assertTrue(backend.mouseConnected)
        self.assertTrue(backend.hidFeaturesReady)
        self.assertTrue(backend.smartShiftSupported)
        self.assertEqual(backend.connectedDeviceKey, "mx_master_3")
        self.assertEqual(mouse_notifications, [])
        self.assertEqual(hid_notifications, [True])

    def test_retry_refresh_promotes_late_hid_features_ready(self):
        device = SimpleNamespace(
            key="mx_master_3",
            display_name="MX Master 3S",
            dpi_min=200,
            dpi_max=8000,
            ui_layout="mx_master",
        )
        engine = _FakeEngine(
            device_connected=True,
            connected_device=None,
            hid_features_ready=False,
            smart_shift_supported=False,
        )
        backend = self._make_backend(engine=engine)
        backend._mouse_connected = True
        hid_notifications = []
        backend.hidFeaturesReadyChanged.connect(lambda: hid_notifications.append(True))

        engine.connected_device = device
        engine.hid_features_ready = True
        engine.smart_shift_supported = True
        backend._refresh_connected_device_info()

        self.assertTrue(backend.hidFeaturesReady)
        self.assertTrue(backend.smartShiftSupported)
        self.assertEqual(backend.connectedDeviceKey, "mx_master_3")
        self.assertEqual(hid_notifications, [True])

    def test_init_wires_engine_status_callback_into_backend(self):
        engine = _FakeEngine()

        backend = self._make_backend(engine=engine)

        self.assertIsNotNone(engine.status_callback)
        self.assertIs(engine.status_callback.__self__, backend)
        self.assertIs(engine.status_callback.__func__, Backend._onEngineStatusMessage)

    def test_battery_summary_marks_fresh_and_stale_updates(self):
        backend = self._make_backend()

        with patch("ui.backend.time.time", return_value=1000):
            backend._handleBatteryChange(85, False)

        with patch("ui.backend.time.time", return_value=1005):
            self.assertEqual(
                backend.batteryLastUpdatedText,
                translate_string("en", "mouse.battery_just_now"),
            )
            self.assertEqual(
                backend.batterySummaryText,
                "85% · " + translate_string("en", "mouse.battery_just_now"),
            )

        with patch("ui.backend.time.time", return_value=1180):
            self.assertEqual(
                backend.batteryLastUpdatedText,
                translate_string("en", "mouse.battery_minutes_ago").format(minutes=3),
            )
            backend._emit_status_text("Battery refresh failed")
            self.assertTrue(backend.batteryStale)
            self.assertEqual(
                backend.batterySummaryText,
                (
                    translate_string("en", "mouse.battery_last_prefix")
                    + "85% · "
                    + translate_string("en", "mouse.battery_minutes_ago").format(minutes=3)
                ),
            )

    def test_refresh_battery_calls_engine_and_reports_progress(self):
        engine = _FakeEngine()
        backend = self._make_backend(engine=engine)
        statuses = []
        backend.statusMessage.connect(statuses.append)

        backend.refreshBattery()

        self.assertEqual(engine.refresh_battery_requests, [True])
        self.assertEqual(
            statuses,
            [translate_string("en", "status.battery_refreshing")],
        )

    def test_refresh_battery_failure_keeps_previous_value_as_stale(self):
        engine = _FakeEngine()
        engine.refresh_battery_result = False
        backend = self._make_backend(engine=engine)
        with patch("ui.backend.time.time", return_value=1000):
            backend._handleBatteryChange(70, False)
        statuses = []
        backend.statusMessage.connect(statuses.append)

        backend.refreshBattery()

        self.assertEqual(engine.refresh_battery_requests, [True])
        self.assertEqual(backend.batteryLevel, 70)
        self.assertTrue(backend.batteryStale)
        self.assertEqual(
            statuses,
            [
                translate_string("en", "status.battery_refreshing"),
                translate_string("en", "status.battery_refresh_failed"),
            ],
        )

    def test_reconnect_mouse_calls_engine(self):
        engine = _FakeEngine()
        backend = self._make_backend(engine=engine)
        statuses = []
        backend.statusMessage.connect(statuses.append)

        backend.reconnectMouse()

        self.assertEqual(engine.reconnect_mouse_requests, ["manual"])
        self.assertEqual(
            statuses,
            [translate_string("en", "status.mouse_reconnecting")],
        )

    def test_screenshot_directory_defaults_to_system_behavior(self):
        backend = self._make_backend()

        self.assertEqual(backend.screenshotDirectory, "")
        self.assertEqual(backend.screenshotDirectoryLabel, "")
        self.assertFalse(backend.hasCustomScreenshotDirectory)

    def test_screenshot_editor_toggle_preserves_mappings_and_persists(self):
        backend = self._make_backend()
        before = copy.deepcopy(backend._cfg["profiles"])
        self.assertTrue(backend.screenshotEditorEnabled)
        with patch("ui.backend.save_config") as saved:
            backend.setScreenshotEditorEnabled(False)
            saved.assert_called_once_with(backend._cfg)
        self.assertFalse(backend.screenshotEditorEnabled)
        self.assertEqual(backend._cfg["profiles"], before)
        with patch("ui.backend.save_config", side_effect=OSError("test failure")):
            with self.assertRaises(OSError):
                backend.setScreenshotEditorEnabled(True)
        self.assertFalse(backend.screenshotEditorEnabled)

    def test_next_screenshot_file_path_uses_custom_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["settings"]["screenshot_directory"] = tmp
            with (
                patch("ui.backend.load_config", return_value=cfg),
                patch("ui.backend.save_config"),
                patch("ui.backend.supports_login_startup", return_value=False),
            ):
                backend = Backend(engine=None)

            path = backend.next_screenshot_file_path()

        self.assertEqual(path.parent, Path(tmp))
        self.assertTrue(path.name.startswith("Screenshot "))
        self.assertEqual(path.suffix, ".png")

    def test_next_screenshot_file_paths_reserves_multiple_custom_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["settings"]["screenshot_directory"] = tmp
            with (
                patch("ui.backend.load_config", return_value=cfg),
                patch("ui.backend.save_config"),
                patch("ui.backend.supports_login_startup", return_value=False),
            ):
                backend = Backend(engine=None)

            paths = backend.next_screenshot_file_paths(2)

        self.assertEqual([path.parent for path in paths], [Path(tmp), Path(tmp)])
        self.assertEqual(len({path.name for path in paths}), 2)

    def test_choose_screenshot_directory_persists_valid_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            with (
                patch("ui.backend.load_config", return_value=cfg),
                patch("ui.backend.save_config") as save_mock,
                patch("ui.backend.supports_login_startup", return_value=False),
                patch(
                    "PySide6.QtWidgets.QFileDialog.getExistingDirectory",
                    return_value=tmp,
                ),
            ):
                backend = Backend(engine=None)
                statuses = []
                backend.statusMessage.connect(statuses.append)
                backend.chooseScreenshotDirectory()

        self.assertEqual(backend.screenshotDirectory, str(Path(tmp)))
        self.assertTrue(backend.hasCustomScreenshotDirectory)
        save_mock.assert_called_once()
        self.assertEqual(statuses, ["Saved"])

    def test_choose_screenshot_directory_ignores_invalid_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            file_path = Path(tmp) / "not-a-folder"
            file_path.write_text("x", encoding="utf-8")
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            with (
                patch("ui.backend.load_config", return_value=cfg),
                patch("ui.backend.save_config") as save_mock,
                patch("ui.backend.supports_login_startup", return_value=False),
                patch(
                    "PySide6.QtWidgets.QFileDialog.getExistingDirectory",
                    return_value=str(file_path),
                ),
            ):
                backend = Backend(engine=None)
                statuses = []
                backend.statusMessage.connect(statuses.append)
                backend.chooseScreenshotDirectory()

        self.assertEqual(backend.screenshotDirectory, "")
        save_mock.assert_not_called()
        self.assertEqual(statuses, ["Choose a valid screenshot folder"])

    def test_reset_screenshot_directory_clears_custom_folder(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["screenshot_directory"] = "/tmp/screens"
        with (
            patch("ui.backend.load_config", return_value=cfg),
            patch("ui.backend.save_config") as save_mock,
            patch("ui.backend.supports_login_startup", return_value=False),
        ):
            backend = Backend(engine=None)
            statuses = []
            backend.statusMessage.connect(statuses.append)
            backend.resetScreenshotDirectory()

        self.assertEqual(backend.screenshotDirectory, "")
        self.assertFalse(backend.hasCustomScreenshotDirectory)
        save_mock.assert_called_once()
        self.assertEqual(statuses, ["Saved"])

    def test_replay_failure_status_becomes_backend_status_message(self):
        app = _ensure_qapp()
        engine = _FakeEngine()

        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=False),
        ):
            backend = Backend(engine=engine)
            status_messages = []
            backend.statusMessage.connect(status_messages.append)

            engine.status_callback("Failed to replay HID++ settings after reconnect")
            app.processEvents()

        self.assertEqual(
            status_messages,
            ["Failed to replay HID++ settings after reconnect"],
        )

    def test_non_dict_smart_shift_payload_does_not_emit_change_signal(self):
        backend = self._make_backend()
        notifications = []
        backend.smartShiftChanged.connect(lambda: notifications.append(True))

        backend._pending_smart_shift_state = "freespin"
        backend._handleSmartShiftRead()

        self.assertEqual(notifications, [])

    def test_non_dict_smart_shift_payload_does_not_mutate_config(self):
        backend = self._make_backend()
        original = copy.deepcopy(backend._cfg["settings"])

        backend._pending_smart_shift_state = "freespin"
        backend._handleSmartShiftRead()

        self.assertEqual(backend._cfg["settings"], original)

    def test_linux_reports_gesture_direction_support(self):
        backend = self._make_backend()

        with patch("ui.backend.sys.platform", "linux"):
            self.assertTrue(backend.supportsGestureDirections)

    def test_known_apps_include_paths_and_refresh_signal(self):
        backend = self._make_backend()
        fake_catalog = [
            {
                "id": "code.desktop",
                "label": "Visual Studio Code",
                "path": "/usr/bin/code",
                "aliases": ["code.desktop", "Visual Studio Code"],
                "legacy_icon": "",
            }
        ]
        notifications = []
        backend.knownAppsChanged.connect(lambda: notifications.append(True))

        with (
            patch("ui.backend.app_catalog.get_app_catalog", return_value=fake_catalog),
            patch("ui.backend.get_icon_for_exe", return_value=""),
        ):
            apps = backend.knownApps
            backend.refreshKnownAppsSilently()

        self.assertEqual(apps[0]["path"], "/usr/bin/code")
        self.assertEqual(len(notifications), 1)

    def test_shortcut_capture_keeps_ctrl_and_super_distinct_on_macos(self):
        backend = self._make_backend()

        with patch("ui.backend.sys.platform", "darwin"):
            self.assertEqual(
                backend.shortcutComboFromQtEvent(
                    Qt.Key_W,
                    Qt.ControlModifier,
                    "w",
                ),
                "super+w",
            )
            self.assertEqual(
                backend.shortcutComboFromQtEvent(
                    Qt.Key_W,
                    Qt.MetaModifier,
                    "w",
                ),
                "ctrl+w",
            )

    def test_shortcut_capture_preserves_default_qt_modifier_names_off_macos(self):
        backend = self._make_backend()

        with patch("ui.backend.sys.platform", "linux"):
            self.assertEqual(
                backend.shortcutComboFromQtEvent(
                    Qt.Key_W,
                    Qt.ControlModifier,
                    "w",
                ),
                "ctrl+w",
            )
            self.assertEqual(
                backend.shortcutComboFromQtEvent(
                    Qt.Key_W,
                    Qt.MetaModifier,
                    "w",
                ),
                "super+w",
            )

    def test_shortcut_capture_accepts_qt_enum_objects(self):
        backend = self._make_backend()

        with patch("ui.backend.sys.platform", "darwin"):
            self.assertEqual(
                backend.shortcutComboFromQtEvent(
                    Qt.Key_W,
                    Qt.ControlModifier,
                    "w",
                ),
                "super+w",
            )

    def test_shortcut_capture_keeps_enter_and_escape_capturable(self):
        backend = self._make_backend()

        self.assertEqual(
            backend.shortcutComboFromQtEvent(
                Qt.Key_Return,
                Qt.NoModifier,
                "",
            ),
            "enter",
        )
        self.assertEqual(
            backend.shortcutComboFromQtEvent(
                Qt.Key_Enter,
                Qt.NoModifier,
                "",
            ),
            "enter",
        )
        self.assertEqual(
            backend.shortcutComboFromQtEvent(
                Qt.Key_Escape,
                Qt.NoModifier,
                "",
            ),
            "esc",
        )

    def test_shortcut_capture_accepts_extended_function_keys(self):
        backend = self._make_backend()

        with patch("ui.backend.sys.platform", "win32"):
            self.assertEqual(
                backend.shortcutComboFromQtEvent(
                    Qt.Key_F13,
                    Qt.NoModifier,
                    "",
                ),
                "f13",
            )
            self.assertEqual(
                backend.shortcutComboFromQtEvent(
                    Qt.Key_F24,
                    Qt.ControlModifier,
                    "",
                ),
                "ctrl+f24",
            )

    def test_shortcut_capture_accepts_shifted_symbol_text(self):
        backend = self._make_backend()

        with patch("ui.backend.sys.platform", "win32"):
            self.assertEqual(
                backend.shortcutComboFromQtEvent(
                    Qt.Key_Comma,
                    Qt.ControlModifier | Qt.ShiftModifier,
                    "<",
                ),
                "ctrl+shift+comma",
            )

    def test_capture_event_folds_in_a_swallowed_super_key(self):
        backend = self._make_backend()

        with patch("ui.backend.sys.platform", "win32"):
            # Guard idle: nothing to fold in.
            self.assertEqual(
                backend.shortcutComboFromCaptureEvent(Qt.Key_A, Qt.NoModifier, "a"),
                "a",
            )

            backend._super_key_guard = SimpleNamespace(super_held=True)
            self.assertEqual(
                backend.shortcutComboFromCaptureEvent(Qt.Key_A, Qt.NoModifier, "a"),
                "super+a",
            )
            self.assertEqual(
                backend.shortcutComboFromCaptureEvent(
                    Qt.Key_A, Qt.ShiftModifier, "A"
                ),
                "shift+super+a",
            )

    def test_capture_event_reports_held_modifiers_without_a_main_key(self):
        backend = self._make_backend()
        backend._super_key_guard = SimpleNamespace(super_held=True)

        with patch("ui.backend.sys.platform", "win32"):
            self.assertEqual(
                backend.shortcutComboFromCaptureEvent(0, Qt.ControlModifier, ""),
                "ctrl+super",
            )

    def test_capture_event_matches_qt_event_combo_when_guard_is_idle(self):
        backend = self._make_backend()

        with patch("ui.backend.sys.platform", "linux"):
            self.assertEqual(
                backend.shortcutComboFromCaptureEvent(
                    Qt.Key_W, Qt.MetaModifier, "w"
                ),
                backend.shortcutComboFromQtEvent(Qt.Key_W, Qt.MetaModifier, "w"),
            )

    def test_begin_and_end_shortcut_capture_drive_the_guard(self):
        backend = self._make_backend()
        events = []

        class _FakeGuard:
            super_held = False

            def start(self, on_super_changed=None):
                events.append("start")
                return True

            def stop(self):
                events.append("stop")

        with patch("ui.backend.create_super_key_guard", return_value=_FakeGuard()):
            self.assertTrue(backend.beginShortcutCapture())
            backend._handleSuperKeyHeld(True)
            self.assertTrue(backend.superKeyHeld)
            backend.endShortcutCapture()

        self.assertEqual(events, ["start", "stop"])
        self.assertFalse(backend.superKeyHeld)

    def test_end_shortcut_capture_is_safe_before_any_capture(self):
        backend = self._make_backend()

        backend.endShortcutCapture()  # must not raise

        self.assertFalse(backend.superKeyHeld)

    def test_shortcut_capture_survives_a_guard_that_cannot_start(self):
        backend = self._make_backend()

        class _BrokenGuard:
            super_held = False

            def start(self, on_super_changed=None):
                raise OSError("hook refused")

            def stop(self):
                raise OSError("hook refused")

        with patch("ui.backend.create_super_key_guard", return_value=_BrokenGuard()):
            self.assertFalse(backend.beginShortcutCapture())
            backend.endShortcutCapture()

        self.assertFalse(backend.superKeyHeld)

    def test_super_key_held_notifies_only_on_change(self):
        backend = self._make_backend()
        notifications = []
        backend.superKeyHeldChanged.connect(lambda: notifications.append(True))

        backend._handleSuperKeyHeld(True)
        backend._handleSuperKeyHeld(True)
        backend._handleSuperKeyHeld(False)

        self.assertEqual(len(notifications), 2)

    def test_reserved_custom_shortcut_warning_slot(self):
        backend = self._make_backend()

        self.assertTrue(backend.isReservedCustomShortcut("Win+Shift+S"))
        self.assertFalse(backend.isReservedCustomShortcut("Ctrl+Shift+P"))

    def test_custom_shortcut_validation_error_info_explains_parse_failure(self):
        backend = self._make_backend()

        self.assertEqual(backend.customShortcutValidationErrorInfo("Ctrl+Shift+P"), {})
        self.assertEqual(
            backend.customShortcutValidationErrorInfo("Ctrl+A+B"),
            {"code": "multiple_main_keys", "detail": ""},
        )
        self.assertEqual(
            backend.customShortcutValidationErrorInfo("Ctrl++"),
            {"code": "empty_segment", "detail": ""},
        )
        self.assertEqual(
            backend.customShortcutValidationErrorInfo("Ctrl+Hyperdrive"),
            {"code": "unknown_key", "detail": "Hyperdrive"},
        )

    def test_add_profile_stores_catalog_id_for_linux_app(self):
        backend = self._make_backend()
        fake_catalog = [
            {
                "id": "firefox.desktop",
                "label": "Firefox",
                "path": "/usr/bin/firefox",
                "aliases": ["firefox.desktop", "/usr/bin/firefox", "firefox"],
                "legacy_icon": "",
            }
        ]
        fake_entry = {
            "id": "firefox.desktop",
            "label": "Firefox",
            "path": "/usr/bin/firefox",
            "aliases": ["firefox.desktop", "/usr/bin/firefox", "firefox"],
            "legacy_icon": "",
        }

        with (
            patch("ui.backend.app_catalog.get_app_catalog", return_value=fake_catalog),
            patch("ui.backend.app_catalog.resolve_app_spec", return_value=fake_entry),
            patch("ui.backend.create_profile", side_effect=self._fake_create_profile),
        ):
            backend.addProfile("firefox.desktop")

        self.assertEqual(
            backend._cfg["profiles"]["firefox"]["apps"],
            ["firefox.desktop"],
        )

    def test_add_profile_rejects_linux_duplicate_when_existing_profile_uses_legacy_path(self):
        backend = self._make_backend()
        backend._cfg["profiles"]["firefox"] = {
            "label": "Firefox",
            "apps": ["/usr/bin/firefox"],
            "mappings": {},
        }
        fake_catalog = [
            {
                "id": "firefox.desktop",
                "label": "Firefox",
                "path": "/usr/bin/firefox",
                "aliases": ["firefox.desktop", "/usr/bin/firefox", "firefox"],
                "legacy_icon": "",
            }
        ]
        status_messages = []
        backend.statusMessage.connect(status_messages.append)

        def resolve_app(spec):
            if spec in ("firefox.desktop", "/usr/bin/firefox"):
                return {
                    "id": "firefox.desktop",
                    "label": "Firefox",
                    "path": "/usr/bin/firefox",
                    "aliases": ["firefox.desktop", "/usr/bin/firefox", "firefox"],
                    "legacy_icon": "",
                }
            return None

        with (
            patch("ui.backend.app_catalog.get_app_catalog", return_value=fake_catalog),
            patch("ui.backend.app_catalog.resolve_app_spec", side_effect=resolve_app),
            patch("ui.backend.create_profile") as create_profile,
        ):
            backend.addProfile("firefox.desktop")

        create_profile.assert_not_called()
        self.assertIn("Profile already exists", status_messages)


@unittest.skipIf(Backend is None, "PySide6 not installed in test environment")
class BackendLoginStartupTests(unittest.TestCase):
    def test_init_calls_sync_from_config_when_supported(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["start_at_login"] = True
        with (
            patch("ui.backend.load_config", return_value=cfg),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=True),
            patch("ui.backend.sync_login_startup_from_config") as sync_mock,
        ):
            Backend(engine=None)
        sync_mock.assert_called_once_with(True)

    def test_init_clears_start_at_login_when_sync_fails(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["start_at_login"] = True
        with (
            patch("ui.backend.load_config", return_value=cfg),
            patch("ui.backend.save_config") as save_mock,
            patch("ui.backend.supports_login_startup", return_value=True),
            patch(
                "ui.backend.sync_login_startup_from_config",
                side_effect=RuntimeError("bootstrap failed"),
            ),
        ):
            backend = Backend(engine=None)

        self.assertFalse(backend.startAtLogin)
        save_mock.assert_called_once()

    def test_init_sync_failure_keeps_disabled_config_disabled(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["start_at_login"] = False
        with (
            patch("ui.backend.load_config", return_value=cfg),
            patch("ui.backend.save_config") as save_mock,
            patch("ui.backend.supports_login_startup", return_value=True),
            patch(
                "ui.backend.sync_login_startup_from_config",
                side_effect=RuntimeError("bootout failed"),
            ),
        ):
            backend = Backend(engine=None)

        self.assertFalse(backend.startAtLogin)
        save_mock.assert_not_called()

    def test_init_clears_start_at_login_when_unsupported(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["start_at_login"] = True
        with (
            patch("ui.backend.load_config", return_value=cfg),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=False),
            patch("ui.backend.sync_login_startup_from_config") as sync_mock,
        ):
            backend = Backend(engine=None)
        sync_mock.assert_not_called()
        self.assertFalse(backend.startAtLogin)

    def test_set_start_at_login_calls_apply(self):
        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=True),
            patch("ui.backend.sync_login_startup_from_config"),
            patch("ui.backend.apply_login_startup") as apply_mock,
        ):
            backend = Backend(engine=None)
            backend.setStartAtLogin(True)

        apply_mock.assert_called_once_with(True)
        self.assertTrue(backend.startAtLogin)

    def test_set_start_at_login_keeps_config_when_os_apply_fails(self):
        status_messages = []
        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config") as save_mock,
            patch("ui.backend.supports_login_startup", return_value=True),
            patch("ui.backend.sync_login_startup_from_config"),
            patch("ui.backend.apply_login_startup", side_effect=RuntimeError("denied")),
        ):
            backend = Backend(engine=None)
            backend.statusMessage.connect(status_messages.append)
            backend.setStartAtLogin(True)

        save_mock.assert_not_called()
        self.assertFalse(backend.startAtLogin)
        self.assertEqual(status_messages, ["Failed to update login item: denied"])

    def test_set_start_at_login_rolls_back_os_when_config_save_fails(self):
        status_messages = []
        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config", side_effect=RuntimeError("disk full")),
            patch("ui.backend.supports_login_startup", return_value=True),
            patch("ui.backend.sync_login_startup_from_config"),
            patch("ui.backend.apply_login_startup") as apply_mock,
        ):
            backend = Backend(engine=None)
            backend.statusMessage.connect(status_messages.append)
            backend.setStartAtLogin(True)

        self.assertEqual([c.args for c in apply_mock.call_args_list], [(True,), (False,)])
        self.assertFalse(backend.startAtLogin)
        self.assertEqual(status_messages, ["Failed to save login item setting: disk full"])

    def test_set_start_at_login_reports_inconsistent_state_when_rollback_fails(self):
        status_messages = []
        with (
            patch("ui.backend.load_config", return_value=copy.deepcopy(DEFAULT_CONFIG)),
            patch("ui.backend.save_config", side_effect=RuntimeError("disk full")),
            patch("ui.backend.supports_login_startup", return_value=True),
            patch("ui.backend.sync_login_startup_from_config"),
            patch(
                "ui.backend.apply_login_startup",
                side_effect=[None, RuntimeError("rollback failed")],
            ) as apply_mock,
        ):
            backend = Backend(engine=None)
            backend.statusMessage.connect(status_messages.append)
            backend.setStartAtLogin(True)

        self.assertEqual([c.args for c in apply_mock.call_args_list], [(True,), (False,)])
        self.assertFalse(backend.startAtLogin)
        self.assertEqual(
            status_messages,
            ["Start-at-login state is inconsistent; please restart Mouser to recover."],
        )

    def test_set_start_minimized_does_not_call_apply_login_startup(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["start_at_login"] = True
        with (
            patch("ui.backend.load_config", return_value=cfg),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=True),
            patch("ui.backend.sync_login_startup_from_config"),
            patch("ui.backend.apply_login_startup") as apply_mock,
        ):
            backend = Backend(engine=None)
            apply_mock.reset_mock()
            backend.setStartMinimized(False)

        apply_mock.assert_not_called()
        self.assertFalse(backend.startMinimized)


@unittest.skipIf(Backend is None, "PySide6 not installed in test environment")
class BackendHandleDpiReadTests(unittest.TestCase):
    """Device-reported DPI must persist to ``config.json`` so a hardware
    DPI change taken on the mouse survives the next Mouser restart, and
    must clamp into the connected device's range to defend against
    bogus reports."""

    def setUp(self) -> None:
        self._save_mock = unittest.mock.MagicMock()
        self._patches = (
            patch("ui.backend.save_config", self._save_mock),
            patch("ui.backend.supports_login_startup", return_value=False),
        )
        for p in self._patches:
            p.start()
        self.addCleanup(self._stop_patches)

    def _stop_patches(self) -> None:
        for p in self._patches:
            p.stop()

    def _build(self, *, cfg=None, engine=None):
        loaded = copy.deepcopy(cfg or DEFAULT_CONFIG)
        with patch("ui.backend.load_config", return_value=loaded):
            backend = Backend(engine=engine)
        self._save_mock.reset_mock()
        return backend

    def test_persists_new_device_dpi_to_disk(self):
        backend = self._build()
        backend._handleDpiRead(2400)
        self.assertEqual(backend._cfg["settings"]["dpi"], 2400)
        self._save_mock.assert_called_once_with(backend._cfg)

    def test_clamps_overrange_dpi_to_device_max(self):
        device = SimpleNamespace(dpi_min=200, dpi_max=4000)
        engine = _FakeEngine(device_connected=True, connected_device=device)
        backend = self._build(engine=engine)
        backend._handleDpiRead(99999)
        self.assertEqual(backend._cfg["settings"]["dpi"], 4000)
        self._save_mock.assert_called_once_with(backend._cfg)

    def test_clamps_underrange_dpi_to_device_min(self):
        device = SimpleNamespace(dpi_min=400, dpi_max=8000)
        engine = _FakeEngine(device_connected=True, connected_device=device)
        backend = self._build(engine=engine)
        backend._handleDpiRead(50)
        self.assertEqual(backend._cfg["settings"]["dpi"], 400)
        self._save_mock.assert_called_once_with(backend._cfg)

    def test_no_change_skips_save(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["settings"]["dpi"] = 1500
        backend = self._build(cfg=cfg)
        backend._handleDpiRead(1500)
        self._save_mock.assert_not_called()

    def test_syncs_engine_cached_config(self):
        engine = _FakeEngine(device_connected=True)
        backend = self._build(engine=engine)
        backend._handleDpiRead(1800)
        self.assertEqual(engine.cfg["settings"]["dpi"], 1800)

    def test_emits_dpi_from_device_with_clamped_value(self):
        _ensure_qapp()
        device = SimpleNamespace(dpi_min=200, dpi_max=4000)
        engine = _FakeEngine(device_connected=True, connected_device=device)
        backend = self._build(engine=engine)
        seen = []
        backend.dpiFromDevice.connect(seen.append)
        backend._handleDpiRead(9999)
        QCoreApplication.processEvents()
        self.assertEqual(seen, [4000])


@unittest.skipIf(Backend is None, "PySide6 not installed in test environment")
class BackendListPropertyMemoizationTests(unittest.TestCase):
    """The five ``@Property(list, ...)`` getters on ``Backend`` (``buttons``,
    ``profiles``, ``knownApps``, ``actionCategories``, ``allActions``) are
    read by every QML binding that depends on them, including those evaluated
    inside delegate rebuilds. Without memoization the lists -- and their
    per-entry catalog / icon lookups -- were rebuilt on every paint."""

    def _build(self, cfg=None):
        loaded = copy.deepcopy(cfg or DEFAULT_CONFIG)
        with (
            patch("ui.backend.load_config", return_value=loaded),
            patch("ui.backend.save_config"),
            patch("ui.backend.supports_login_startup", return_value=False),
        ):
            return Backend(engine=None)

    def test_buttons_returns_same_object_across_reads(self):
        backend = self._build()
        first = backend.buttons
        second = backend.buttons
        self.assertIs(first, second)

    def test_mappings_changed_invalidates_buttons_cache(self):
        backend = self._build()
        before = backend.buttons
        backend.mappingsChanged.emit()
        after = backend.buttons
        self.assertIsNot(before, after)
        self.assertEqual(before, after)

    def test_device_layout_changed_invalidates_buttons_and_actions(self):
        backend = self._build()
        buttons_before = backend.buttons
        cats_before = backend.actionCategories
        actions_before = backend.allActions
        backend.deviceLayoutChanged.emit()
        self.assertIsNot(backend.buttons, buttons_before)
        self.assertIsNot(backend.actionCategories, cats_before)
        self.assertIsNot(backend.allActions, actions_before)

    def test_active_profile_changed_invalidates_profiles_cache(self):
        backend = self._build()
        before = backend.profiles
        backend.activeProfileChanged.emit()
        self.assertIsNot(backend.profiles, before)

    def test_known_apps_changed_invalidates_known_apps_cache(self):
        backend = self._build()
        before = backend.knownApps
        backend.knownAppsChanged.emit()
        self.assertIsNot(backend.knownApps, before)

    def test_profiles_cache_not_invalidated_by_unrelated_signals(self):
        backend = self._build()
        first = backend.profiles
        backend.knownAppsChanged.emit()
        backend.mappingsChanged.emit()
        self.assertIs(backend.profiles, first)

    def test_known_apps_cache_not_invalidated_by_unrelated_signals(self):
        backend = self._build()
        first = backend.knownApps
        backend.profilesChanged.emit()
        backend.mappingsChanged.emit()
        backend.deviceLayoutChanged.emit()
        self.assertIs(backend.knownApps, first)


if __name__ == "__main__":
    unittest.main()
