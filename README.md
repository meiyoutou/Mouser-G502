# Mouser — Logitech Mouse Remapper

Windows x64 **v3.7.67 source and local build** integrate the reviewed Bluetooth interface fix and
preserves the latest screenshot/keyboard improvements. Logitech vendor control
collections are tried before ordinary mouse collections, with verified fallback
within the same Windows BLE device. Serialless BLE identities remain stable
across collection changes; conflicting identities never silently select another
mouse. Legacy selections are recognized only when their original endpoint can
still be verified. Otherwise reselect the device once; shortcuts are preserved.

Release attachment upload currently returns HTTP 403. The v3.7.67 executable is
not yet published on GitHub; the existing public stable download is unchanged.

Downloads: [Releases](https://github.com/meiyoutou/Mouser-G502/releases).
Keep `Mouser.exe` and `_internal` together. The main ZIP contains runtime files
and required licenses only: no personal settings, backups, logs, recordings,
speech models or optional screenshot engines. Install optional features only
when needed; local verified component ZIPs are also supported.
Screenshot components and speech runtime v2 currently require the verified
offline ZIPs: their GitHub attachments are not published. Existing installations
remain usable, and the v1 model downloads are unchanged.

Pins are edge-to-edge images with a six-command right-click menu. Drag to move,
resize at the edges, double-click for fullscreen, wheel to browse and Ctrl+wheel
to zoom. Global keyboard actions and mouse enhancement have independent
switches; new keyboard actions are unbound until configured by the user.

Windows automated transport tests do not guarantee every Bluetooth adapter or
PC. See [Chinese instructions](README_CN.md) for limitations and migration.
No new macOS or Linux binaries are provided in this Windows release.

## Historical local builds

Local test **v3.7.66** removes controls and hover hints from pinned images.
Right-click opens the localized zoom/fullscreen/copy/minimize/close menu, showing
your own pin bindings. Drag to move, resize from the edges, double-click for
fullscreen, Escape to restore, wheel to browse and Ctrl+wheel to zoom.
Shape/save controls use a compact icon and small right chevron; save/dropdown
behavior is unchanged. Personal settings and public downloads are unchanged.

Local test **v3.7.65** fixes the reviewed keyboard-settings issues: explicit
eight-binding limits, accessible labels/clickable switch titles, error focus,
readable shortcut text, keyboard-operable toolbar sorting and localized
registration errors with recovery steps. Existing mouse settings are unchanged.

Local test **v3.7.64** adds a Keyboard page and independent mouse-enhancement /
global-key switches. Any keyboard can invoke Windows screenshots and voice typing,
even without a Logitech mouse. Keyboard-only mode never constructs the mouse
engine, and keyboard edits never reload mouse mappings. Existing capture keys
migrate into one registry; new functions stay unbound. Editor/pin shortcuts remain
window-scoped. No new models or low-level keyboard hook are added.
Hardware controls remain on the mouse module. This is a local test build only.

Local test **v3.7.63** improves screenshot cursors, persistent inline text styling,
redo, borderless pins and toolbar customization. Configure keyboard bindings in
Screenshot interaction settings (editor / global capture / pin scopes); newly
added commands are unbound. Native child-window candidates and bounded text-size
estimation are optional, without new OCR/models. Existing mappings and component
installations are preserved. Public downloads and the running app are unchanged.

Local test **v3.7.62** adds a nearby Copy button for selected text. It does not copy
on mouse release. Text copy keeps the screenshot open; the checkmark still outputs
the image. Live original-window text uses accessibility geometry only, with native
Ctrl+C fallback in unsupported apps. Frozen/long images reuse the optional text
component. No extra recognition models are bundled. Public downloads are unchanged.

Windows x64 **v3.7.61** is a local test build with optional long-capture and
text-selection engines. The main ZIP contains ordinary screenshots, editing,
pinning and view navigation without NumPy, OpenCV or text-recognition binaries.
The first explicit feature request offers installation; the Screenshot components
manager also supports verified local-first ZIP installation and uninstall.
Components persist in per-user application data across app upgrades.
The test components are not online yet; use the adjacent offline ZIPs. This local
test build has not replaced the public stable download or the running app.

The **v3.7.60** source/release candidate includes screenshot editing,
automatic scrolling capture, lightweight text selection, image pinning/zoom,
on-demand local speech and verified Logitech receiver-slot selection. Download
Its source is pushed, but binary asset publication is blocked by the current
network's upload policy; [Releases](https://github.com/meiyoutou/Mouser-G502/releases/latest)
does not yet provide this candidate.
Keep `Mouser.exe`, `_internal`, and the optional `文字选择组件` folder together.
The portable ZIP contains runtime files and required licenses only, without
test pictures, usage notes or personal data. Speech models are not included or downloaded
unless explicitly requested in the Voice page. See [Chinese instructions](README_CN.md)
for model recommendations, configuration migration and known limitations.
These Windows builds do not include new macOS/Linux packages.

Long capture ✓ opens the editor. Ctrl+wheel zooms, plain wheel scrolls, and
More → Text selection prepares selectable text locally when requested.
Recognition can contain errors. The updater uses this fork's releases, not upstream.

> Unofficial G502-series fork.
>
> This repository is a modified build of the original open-source Mouser project:
> [https://github.com/TomBadash/Mouser](https://github.com/TomBadash/Mouser).
> The original project is released under the MIT License; this fork keeps the
> original license and copyright notice.
>
> This fork focuses on Logitech G502-series support, especially G502 HERO
> (`046D:C08B`). It adds detection, a G502 visual layout, onboard F13–F16
> button-unlock support for DPI/Profile buttons, Chinese UI text for the action
> ring and status prompts, user settings backup/import/export, and a Windows GUI
> build that does not open a console window on launch.

## G502-series fork notes

- This is not an official Logitech, G HUB, or original Mouser release.
- G502 HERO special buttons are handed to Mouser through onboard keyboard
  usages: DPI Shift → F13, DPI Down → F14, DPI Up → F15, Profile Cycle → F16.
- Mouser intercepts F13–F16 while a supported G502 is connected and the onboard
  unlock flag is enabled, then exposes those physical buttons for remapping in
  the same UI as other mouse buttons.
- Before changing onboard G502 memory, Mouser saves a backup under
  `%APPDATA%\Mouser\g502_backups`.
- Shortcut mappings, profiles, the actions ring, and personal settings can be
  exported from Settings → Settings backup, then imported on another computer or
  after reinstalling.
- Personal config, onboard backups, and logs are intentionally not committed to
  this public repository. Use the private migration backup package when moving
  to another computer.

<p align="center">
  <img src="images/logo_icon.png" width="128" alt="Mouser logo" />
</p>

English | [中文文档](README_CN.md)

A lightweight, open-source, fully local alternative to **Logitech Options+** for
remapping Logitech HID++ mice. The current best experience is on the **MX Master**
and **MX Anywhere** families, with detection and fallback UI support for additional
Logitech models.

**No telemetry. No cloud. No Logitech account required.**

---

## Contents

- [Download & Run](#download--run)
- [Screenshots](#screenshots)
- [Features](#features)
- [Device coverage](#device-coverage)
- [Default mappings](#default-mappings)
- [Available actions](#available-actions)
- [Build from source](#build-from-source)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [Acknowledgments](#acknowledgments)
- [License](#license)

---

## Download & Run

> **No install required.** Just download, extract, and double-click.

1. Open the [**latest release page**](https://github.com/meiyoutou/Mouser-G502/releases/latest).
2. Download the Windows G502 build: `Mouser-Windows.zip`.
3. Extract it anywhere, for example Desktop or Documents.
4. Run `Mouser.exe`.

The original upstream downloads remain available from
[TomBadash/Mouser releases](https://github.com/TomBadash/Mouser/releases/latest).

That's it. The app opens, drops a tray / menu-bar icon, and starts remapping immediately.

### What to expect on first launch

- The settings window opens to the device-aware **Mouse & Profiles** page.
- A tray icon appears (next to the clock on Windows / Linux, in the menu bar on macOS).
- Closing the window keeps Mouser running in the tray. Right-click the tray icon → **Quit Mouser** to fully exit.
- Mouser remembers language and startup behavior between runs.

### First-time notes

- **Windows SmartScreen** may warn the first time — click **More info** → **Run anyway**.
- **Logitech Options+ must not be running.** Both apps fight over HID++ access; quit Options+ before launching Mouser.
- **macOS** asks for **Accessibility** permission so the event tap can intercept mouse events. See [readme_mac_osx.md](readme_mac_osx.md) for the full setup walkthrough.
- **Linux** needs read access to `/dev/hidraw*`, `/dev/input/event*`, and write access to `/dev/uinput`. Run the bundled helper once after extracting:
  ```bash
  cd /path/to/extracted/Mouser
  ./install-linux-permissions.sh
  ```
  Reconnect the mouse, then relaunch.
- Config is saved automatically to:
  - `%APPDATA%\Mouser\config.json` (Windows)
  - `~/Library/Application Support/Mouser/config.json` (macOS)
  - `~/.config/Mouser/config.json` (Linux)
- Use **Settings → Settings backup** to export/import shortcuts, profiles, the
  actions ring, and personal settings. The file you import is the
  `Mouser-settings-*.zip` created by Mouser, not the GitHub app download zip.
  Mouser also keeps recent automatic backups under the user settings folder.
- Logs rotate automatically (5 × 5 MB) under `%APPDATA%\Mouser\logs`, `~/Library/Logs/Mouser`, or `$XDG_STATE_HOME/Mouser/logs`.

### Moving your personal settings to another computer

1. On the old computer, open **Settings → Settings backup → Export personal settings**.
2. Save the exported `Mouser-settings-YYYYMMDD-HHMMSS.zip` somewhere you can move, such as a USB drive, cloud drive, or private backup.
3. On the new computer, install and open Mouser, then choose **Settings → Settings backup → Import personal settings**.
4. Select the exported `Mouser-settings-*.zip`. Do not select the `Mouser-G502-*.zip` app package downloaded from GitHub.

---

## Screenshots

| Mouse & Profiles | Point & Scroll |
|---|---|
| <img src="images/Screenshot_mouse.png" alt="Mouser — Mouse & Profiles page" /> | <img src="images/Screenshot_settings.png" alt="Mouser — Point & Scroll settings" /> |

---

## Features

### Button remapping

- **Remap any programmable button** — middle click, gesture button, back, forward, mode shift, DPI switch (MX Vertical), and horizontal scroll.
- **Mouse-to-mouse remap** — bind any button to act as left, right, middle, back, or forward click.
- **Per-application profiles** — Mouser auto-switches mappings when the foreground app changes (e.g. Chrome vs. VS Code).
- **Custom keyboard shortcuts** — record any key combination (e.g. `Ctrl+Shift+P`) directly in the UI.
- **Settings backup / migration** — export a separate `Mouser-settings-*.zip` personal settings package before reinstalling or moving to another computer, then import that package back in one click.
- **40+ built-in actions** — navigation, browser, editing, media, scroll-mode, and DPI shortcuts that adapt per platform.

### Device control

- **DPI / pointer speed** — slider from 200 to the device max (8000 on MX Master) with quick presets, plus a `Cycle DPI Presets` action you can map to a button.
- **Smart Shift** — toggle Logitech's ratchet ↔ free-spin scroll mode (HID++ `0x2111`), with a sensitivity threshold and a mappable `Toggle SmartShift` action.
- **Switch scroll mode** — bind a button to flip ratchet / free-spin without opening the UI; defaults to mode-shift.
- **Scroll direction inversion** — independent toggles for vertical and horizontal scroll.
- **Gesture button + swipe actions** — tap for one action, swipe up/down/left/right for four others.

### Cross-platform

- **Windows, macOS, and Linux** — native hooks per platform (`WH_MOUSE_LL`, `CGEventTap`, `evdev` + `uinput`).
- **Native Intel and Apple Silicon macOS builds** — separate `Mouser-macOS-intel.zip` and `Mouser-macOS.zip` artifacts; the menu-bar app runs as `LSUIElement` (no Dock icon).
- **Resizable UI** — main window starts at 1060 × 700 with a 920 × 620 minimum; the mouse diagram and controls reflow as you resize.
- **Start at login** — Windows registry key, macOS LaunchAgent, and Linux XDG autostart, with an independent **Start minimized** option that boots straight into the tray. Linux autostart intentionally waits about 15 seconds after login so Bluetooth / HID devices are usually ready before Mouser restores device settings.
- **Single-instance guard** — launching a second copy brings the existing window to the front instead of starting a duplicate.

### Smart connectivity

- **Bluetooth and Logi Bolt** — both transports are supported on all three platforms; the UI labels the live connection (`Logi Bolt` only when the receiver PID is positively identified).
- **Auto-reconnection** — Mouser watches for power-off / on cycles and rebinds HID++ + the OS mouse hook without a restart; SmartShift settings are replayed on every reconnect (including wake-from-sleep).
- **Live connection status** — real-time Connected / Not Connected badge, model name, and active layout in the UI.
- **Device-aware UI** — interactive MX Master and MX Anywhere diagrams with clickable hotspots; generic fallback card for other models, with an experimental layout-override picker.

### Multi-language UI

- **English / Simplified Chinese / Traditional Chinese** — switch instantly, no restart required.
- Language preference is saved to `config.json` and restored on next launch.
- Covers nav, mouse page, settings page, dialogs, system tray / menu bar, and permission prompts.

### Privacy first

- **Fully local** — config is a plain JSON file, all processing happens on your machine.
- **Private by default** — release packages and the public repository do not include your config, logs, screenshots, or onboard-memory backups.
- **System tray / menu bar** — runs quietly in the background.
- **Zero telemetry, zero cloud, zero account required.**

---

## Device coverage

| Family / model | Detection + HID++ probing | UI support |
|---|---|---|
| MX Master 4 / 3S / 3 / 2S / MX Master | Yes | Dedicated interactive per-model layouts |
| MX Anywhere 3S / 3 / 2S | Yes | Dedicated interactive per-model layouts |
| MX Vertical | Yes | Generic fallback card (with DPI switch button support) |
| Unknown Logitech HID++ mice | Best effort by PID/name | Generic fallback card |

> MX Master and MX Anywhere devices have dedicated visual overlays. Other devices are still detected, show their model name, and can opt into an experimental layout override — button positions just may not line up until a real overlay lands. See [CONTRIBUTING_DEVICES.md](CONTRIBUTING_DEVICES.md) to add yours.

---

## Default mappings

| Button | Default action |
|---|---|
| Back button (XButton1) | Alt + Tab (Switch Windows) |
| Forward button (XButton2) | Alt + Tab (Switch Windows) |
| Middle click | Pass-through |
| Gesture button | Pass-through |
| Gesture swipes (up / down / left / right) | Pass-through |
| Mode shift (scroll click) | Switch Scroll Mode (Ratchet / Free Spin) |
| Horizontal scroll left | Browser Back |
| Horizontal scroll right | Browser Forward |
| DPI switch (MX Vertical) | Pass-through |

---

## Available actions

Action labels adapt per platform. Windows exposes `Win+D` and `Task View`; macOS exposes `Mission Control`, `Show Desktop`, `App Exposé`, and `Launchpad`; Linux falls back to compositor-native equivalents.

| Category | Actions |
|---|---|
| **Navigation** | Alt+Tab, Alt+Shift+Tab, Show Desktop, Previous Desktop, Next Desktop, Task View (Windows), Mission Control / App Exposé / Launchpad (macOS), Page Up / Page Down / Home / End |
| **Browser** | Back, Forward, Close Tab (Ctrl+W), New Tab (Ctrl+T), Next Tab (Ctrl+Tab), Previous Tab (Ctrl+Shift+Tab) |
| **Editing** | Copy, Paste, Cut, Undo, Select All, Save, Find |
| **Media** | Volume Up, Volume Down, Volume Mute, Play / Pause, Next Track, Previous Track |
| **Scroll** | Switch Scroll Mode (Ratchet / Free Spin), Toggle SmartShift, Cycle DPI Presets |
| **Mouse** | Left Click, Right Click, Middle Click, Back (Mouse Button 4), Forward (Mouse Button 5) |
| **Custom** | User-defined keyboard shortcuts (any key combination, captured in the UI) |
| **Other** | Do Nothing (pass-through) |

---

## Build from source

You only need this if you want to hack on Mouser or run a development build. Most users should grab a release zip — see [Download & Run](#download--run).

### Common prerequisites

- **Windows 10/11**, **macOS 12+ (Monterey)**, or **Linux** (X11; KDE Wayland for app detection)
- **Python 3.10+** (tested up to 3.14)
- A supported Logitech HID++ mouse paired via Bluetooth or a USB receiver
- **Logitech Options+ must NOT be running** — it conflicts with HID++ access
- `git` and a working build toolchain

```bash
git clone https://github.com/meiyoutou/Mouser-G502.git
cd Mouser
python -m venv .venv
```

<details>
<summary><strong>Windows</strong></summary>

```powershell
.\.venv\Scripts\activate
pip install -r requirements.txt

# Run from source
python main_qml.py

# Or start straight into the tray
python main_qml.py --start-hidden

# Build a portable zip
build.bat                # standard
build.bat --clean        # force clean rebuild
```

`build.bat` installs requirements, verifies that `hidapi` is importable, and packages with PyInstaller. The output lives in `dist\Mouser\` — zip the folder and ship it.

To launch a source checkout without a console window, create a shortcut that uses `pythonw.exe`; see [DEVELOPMENT.md](DEVELOPMENT.md#desktop-shortcut-windows).

</details>

<details>
<summary><strong>macOS</strong></summary>

```bash
source .venv/bin/activate
pip install -r requirements.txt

# Run from source
python main_qml.py
python main_qml.py --start-hidden     # launch directly to menu bar

# Build the native menu-bar bundle
pip install pyinstaller
./build_macos_app.sh
```

The output is `dist/Mouser.app`. The script reuses `images/AppIcon.icns` when present, otherwise generates one from `images/logo_icon.png`. Signing depends on whether `MOUSER_SIGN_IDENTITY` is set in the environment:

- **Unset (default)**: ad-hoc signs with `codesign --sign -`. Convenient for one-off builds, but the bundle's code identity can change on rebuild, so macOS may ask for Accessibility permission again.
- **Set to a codesigning identity** (`security find-identity -v -p codesigning` to list them — SHA-1 form preferred): signs every nested `.dylib` / `.so` / `.framework` with hardened runtime options, then signs the outer app with the hardened-runtime exceptions at `build_resources/Mouser.entitlements`. This is a local developer signing path for repeated builds; stable macOS permission behavior depends on keeping the same source, resolved Python interpreter, dependency versions, architecture, signing identity, entitlements, and timestamp policy. A failing `codesign --verify --deep --strict` check aborts the build.

```sh
MOUSER_SIGN_IDENTITY="ABCD1234..." ./build_macos_app.sh   # local signed build
```

- This is **not** a notarized release-signing flow. Public macOS release zips remain ad-hoc signed until a separate Developer ID signing, secure timestamp, notarization, stapling, and Gatekeeper validation workflow exists.
- Build on the architecture you want to ship: an `arm64` Python produces an Apple Silicon bundle, an `x86_64` Python produces an Intel bundle. Set `PYINSTALLER_TARGET_ARCH=arm64|x86_64|universal2` to override.
- Release CI publishes both `Mouser-macOS.zip` (Apple Silicon) and `Mouser-macOS-intel.zip` (Intel) automatically on tag pushes.
- Accessibility permission is required. See [readme_mac_osx.md](readme_mac_osx.md) for the full grant flow and platform-specific notes.

</details>

<details>
<summary><strong>Linux</strong></summary>

```bash
source .venv/bin/activate
pip install -r requirements.txt

# Run from source
python main_qml.py

# Install device permissions (only needed once, then reconnect the mouse)
./packaging/linux/install-linux-permissions.sh

# Build a portable bundle
sudo apt-get install libhidapi-dev
pip install pyinstaller
pyinstaller Mouser-linux.spec --noconfirm
```

The helper installs `69-mouser-logitech.rules`, reloads `udev`, and tries to `modprobe uinput`. After a successful run, reconnect the mouse, fully quit Mouser, and launch normally — no `sudo`. On systems without logind / `uaccess`, adding the user to the `input` group is the distro-specific fallback.

The first normal Linux launch creates or refreshes:

```text
~/.local/share/applications/io.github.tombadash.mouser.desktop
```

The generated launcher uses absolute paths for the current portable app or source checkout, and syncs Mouser's app icon into the per-user hicolor icon theme when possible. If you move the checkout, launch Mouser once from the new path to refresh the app-menu entry. Enabling **Start at login** also manages:

```text
~/.config/autostart/io.github.tombadash.mouser.desktop
```

That Linux autostart entry includes a short GNOME startup delay so Mouser does not race Bluetooth / HID initialization immediately after login.

`xdotool` enables per-app profile switching on X11; `kdotool` adds KDE Wayland support. Other Wayland compositors fall back to the default profile.

</details>

> **Automated releases:** pushing a `v*` tag triggers [`.github/workflows/release.yml`](.github/workflows/release.yml), which builds Windows, macOS (Apple Silicon + Intel), and Linux artifacts in CI and uploads them to the GitHub Release.

For project layout, the architecture diagram, the HID++ gesture detector, the Engine + reconnection flow, debug CLI flags (`--hid-backend=iokit|hidapi|auto`), and how to run the test suite, see [DEVELOPMENT.md](DEVELOPMENT.md). To add a new device, see [CONTRIBUTING_DEVICES.md](CONTRIBUTING_DEVICES.md).

---

## Limitations

- **Per-device mappings aren't fully separated yet** — layout overrides are stored per detected device, but profile mappings are still global.
- **Conflicts with Logitech Options+** — both apps fight over HID++ access. Quit Options+ before running Mouser.
- **Scroll inversion** uses coalesced post-injection on Windows to avoid LL-hook deadlocks; it's stable in mainstream apps but may misbehave in some games or low-level drivers.
- **Admin not required** — but injected keystrokes may not reach elevated windows or some games. Run Mouser elevated if you need that path.
- **Linux app detection is partial** — X11 works via `xdotool`, KDE Wayland works via `kdotool`, GNOME / other Wayland compositors still fall back to the default profile.
- **Linux device permissions** — Mouser needs access to `/dev/hidraw*`, `/dev/input/event*`, and `/dev/uinput`. Use [`install-linux-permissions.sh`](packaging/linux/install-linux-permissions.sh) once instead of running as root.

---

## Roadmap

- [ ] **Dedicated overlays for more devices** — real hotspot maps and artwork for MX Vertical and other Logitech families
- [ ] **True per-device config** — separate mappings cleanly when multiple Logitech mice are used on the same machine
- [ ] **Dynamic button inventory** — build button lists from discovered `REPROG_CONTROLS_V4` controls instead of the current fixed sets
- [ ] **Improved scroll inversion** — explore driver-level or interception-driver approaches
- [ ] **Gesture swipe tuning** — improve swipe reliability and defaults across more devices
- [ ] **Per-app profile auto-creation** — detect new apps and prompt to create a profile
- [ ] **Tray icon badge** — show the active profile name in the tray tooltip
- [ ] **Broader Wayland support** — extend app detection beyond X11 / KDE and validate across more distros
- [ ] **Plugin system** — allow third-party action providers

---

## Contributing

Contributions are welcome.

- **Code, fixes, and features:** fork → branch → PR. The dev setup, architecture overview, debug flags, and test instructions live in [DEVELOPMENT.md](DEVELOPMENT.md).
- **Adding a new Logitech mouse:** follow the discovery-dump walkthrough in [CONTRIBUTING_DEVICES.md](CONTRIBUTING_DEVICES.md). Even a partial dump helps.
- **Help wanted:**
  - Testing with other Logitech HID++ devices
  - Scroll inversion improvements
  - Broader Linux / Wayland validation
  - UI/UX polish, accessibility, and translations

## Support the project

If Mouser saves you from installing Logitech Options+, consider supporting development:

<p align="center">
  <a href="https://github.com/sponsors/TomBadash">
    <img src="https://img.shields.io/badge/Sponsor-❤️-ea4aaa?style=for-the-badge&logo=githubsponsors" alt="Sponsor" />
  </a>
</p>

Every bit helps keep the project going — thank you.

---

## Acknowledgments

- **[@andrew-sz](https://github.com/andrew-sz)** — macOS port: CGEventTap mouse hooking, Quartz key simulation, NSWorkspace app detection, and NSEvent media key support.
- **[@thisislvca](https://github.com/thisislvca)** — significant expansion of the project including macOS compatibility improvements, multi-device support, new UI features, and active triage of open issues.
- **[@awkure](https://github.com/awkure)** — cross-platform login startup (Windows registry + macOS LaunchAgent), single-instance guard, start-minimized option, and MX Master 4 detection.
- **[@hieshima](https://github.com/hieshima)** — Linux support (evdev + HID++ + uinput), mode-shift mapping, Smart Shift toggle, custom keyboard shortcut support, Linux connection-state stabilization, and macOS CGEventTap reliability fixes (auto re-enable on timeout, trackpad scroll filtering).
- **[@pavelzaichyk](https://github.com/pavelzaichyk)** — Next Tab / Previous Tab browser actions, persistent rotating log file storage, Smart Shift enhanced support (HID++ `0x2111`) with sensitivity control and scroll-mode sync.
- **[@nellwhoami](https://github.com/nellwhoami)** — Multi-language UI system (English, Simplified Chinese, Traditional Chinese) and Page Up / Page Down / Home / End navigation actions.
- **[@guilamu](https://github.com/guilamu)** — Mouse-to-mouse button remapping (left, right, middle, back, forward click) and HID++ stability fixes (stuck-button auto-release, auto-reconnect after consecutive timeouts, async dispatch queue for the Windows hook).
- **[@vcanuel](https://github.com/vcanuel)** — Logi Bolt receiver support on macOS via the `hidapi` fallback path.
- **[@farfromrefug](https://github.com/farfromrefug)** — smaller macOS bundle (Qt Quick Controls trim, QtDBus, Qt asset filtering).
- **[@MysticalMike60t](https://github.com/MysticalMike60t)** — README structure ideas (collapsible per-OS build sections).
- **[@davidnoyes](https://github.com/davidnoyes)** - Full Logitech MX Master 4 support: Actions Ring radial menu, per-slot haptics, stroke-aware gestures, dual-CID HID++ routing, and force-sensitivity control, integrating and adapting a range of community contributions; plus a charging-state indicator on the battery badge.
- **[@hughesyadaddy](https://github.com/hughesyadaddy)** - MX Master 4 firmware-first HID++ runtime, hardware-reported DPI persistence, Backend list-property memoization, and OS mouse-event passthrough when no Logitech device is connected.
- **[@laziukdavid](https://github.com/laziukdavid)** - Reworked swipe-gesture recognition and faster HID++ device detection.
- **[@FunJim](https://github.com/FunJim)** - Shift+wheel horizontal scroll on macOS/Windows/Linux, and preserving a symlinked config.json on atomic save.
- **[@chenqianhe](https://github.com/chenqianhe)** - macOS nested app-identity matching for per-app profiles.
- **[@liuxuAP369](https://github.com/liuxuAP369)** - Fractional macOS horizontal scroll delta handling.
- **[@winniesi](https://github.com/winniesi)** - Ping-pong desktop cycling action (macOS).
- **[@Archetipo95](https://github.com/Archetipo95)** - Physical scroll-wheel tilt support and reduced remapping latency on macOS.
- **[@zeward-lee](https://github.com/zeward-lee)** - Scan-code injection on remapped keystrokes so side-button copy/paste reaches UWP / Store apps.
- **[@ArtisticZhao](https://github.com/ArtisticZhao)** - Background HID polling no longer resets the system idle timer, so the display can sleep and the system can idle while Mouser runs (visibility-gated polling with an idle-grace period).
- **[@mizi](https://github.com/mizi)** - Scroll Force control: adjustable ratchet firmness for enhanced SmartShift (HID++ `0x2111`) devices, with a per-device Scroll page slider.
- **[@kevin-nous](https://github.com/kevin-nous)** - Original per-button slide-gesture concept (event-tap arming, dual-mode tap/gesture), which inspired the cross-platform "Gesture Swipe" action: any device-advertised button becomes a hold-and-slide gesture pad on Windows, macOS, and Linux.
- **[@unijiang](https://github.com/unijiang)** - Logitech M585/M590 Multi-Device Mouse support: device catalog entry (name/alias matched to avoid over-claiming the shared receiver PID), interactive hotspot layout, and wheel-tilt exposure as configurable left/right controls.

---

## License

This project is licensed under the [MIT License](LICENSE).

**Mouser** is not affiliated with or endorsed by Logitech. "Logitech", "MX Master", and "Options+" are trademarks of Logitech International S.A.
