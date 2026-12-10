import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts
import "Theme.js" as Theme

Pane {
    id: page
    objectName: "keyboardSettingsPage"
    readonly property var theme: Theme.palette(uiState.darkMode)
    property var s: lm.strings
    padding: 0
    font.family: uiState.fontFamily
    font.pixelSize: 14
    Material.theme: uiState.darkMode ? Material.Dark : Material.Light
    Material.accent: theme.accent
    background: Rectangle { color: page.theme.bg }
    ScrollView {
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth
        ColumnLayout {
            width: page.width - 64
            x: 32
            spacing: 16
            Item { Layout.preferredHeight: 8 }
            Label { text: s["keyboard.title"]; color: theme.textPrimary; font.pixelSize: 26; font.bold: true }
            Label {
                text: s["keyboard.description"]
                color: theme.textSecondary
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 0
                Label {
                    objectName: "keyboardModuleLabel"
                    text: s["keyboard.enabled"]
                    color: theme.textPrimary
                    font.bold: true; font.pixelSize: 18
                    Layout.fillWidth: true; Layout.fillHeight: true
                    verticalAlignment: Text.AlignVCenter
                    Accessible.ignored: true
                    MouseArea {
                        anchors.fill: parent
                        enabled: keyboardModuleSwitch.enabled
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            keyboardModuleSwitch.forceActiveFocus(Qt.MouseFocusReason)
                            backend.setKeyboardShortcutsEnabled(!backend.keyboardShortcutsEnabled)
                        }
                    }
                }
                Switch {
                    id: keyboardModuleSwitch
                    objectName: "keyboardModuleSwitch"
                    Accessible.name: s["keyboard.enabled"]
                    Accessible.description: s["keyboard.help"]
                    checked: backend.keyboardShortcutsEnabled
                    enabled: backend.isWindows && !backend.keyboardDialogOpen
                    onClicked: backend.setKeyboardShortcutsEnabled(checked)
                }
            }
            Label {
                text: s["keyboard.help"]; color: theme.textSecondary
                Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            Label {
                text: !backend.isWindows ? s["keyboard.unavailable"]
                      : backend.keyboardShortcutError ? backend.keyboardShortcutError
                      : backend.keyboardShortcutsEnabled ? s["keyboard.available"] : s["keyboard.disabled"]
                color: backend.keyboardShortcutError ? theme.danger : theme.textSecondary
                Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            Button {
                objectName: "keyboardManageButton"
                text: s["keyboard.manage"]
                enabled: backend.isWindows
                onClicked: backend.openKeyboardShortcuts()
            }
            Label {
                visible: backend.keyboardBindings.length === 0
                text: s["keyboard.empty"]; color: theme.textSecondary
                Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            Repeater {
                model: backend.keyboardBindings
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.maximumWidth: 760
                    spacing: 24
                    Label { text: modelData.action; color: theme.textPrimary; Layout.fillWidth: true; wrapMode: Text.WordWrap }
                    Label { text: modelData.keys; color: theme.accentText; font.bold: true; wrapMode: Text.WordWrap; Layout.maximumWidth: page.width / 2 }
                }
            }
            Item { Layout.preferredHeight: 10 }
            RowLayout {
                Layout.fillWidth: true
                spacing: 0
                Label {
                    objectName: "mouseModuleLabel"
                    text: s["keyboard.mouse"]
                    color: theme.textPrimary
                    font.bold: true; font.pixelSize: 18
                    Layout.fillWidth: true; Layout.fillHeight: true
                    verticalAlignment: Text.AlignVCenter
                    Accessible.ignored: true
                    MouseArea {
                        anchors.fill: parent
                        enabled: mouseModuleSwitch.enabled
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            mouseModuleSwitch.forceActiveFocus(Qt.MouseFocusReason)
                            backend.setMouseEnhancementEnabled(!backend.mouseEnhancementEnabled)
                        }
                    }
                }
                Switch {
                    id: mouseModuleSwitch
                    objectName: "mouseModuleSwitch"
                    Accessible.name: s["keyboard.mouse"]
                    Accessible.description: s["keyboard.mouse_help"]
                    checked: backend.mouseEnhancementEnabled
                    enabled: !backend.mouseModuleBusy
                    onClicked: backend.setMouseEnhancementEnabled(checked)
                }
            }
            Label {
                text: s["keyboard.mouse_help"]; color: theme.textSecondary
                Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            Label {
                text: backend.mouseModuleStatus; color: theme.textSecondary
                Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            Item { Layout.preferredHeight: 10 }
            Label { text: s["keyboard.local"]; color: theme.textPrimary; font.bold: true; font.pixelSize: 18 }
            Label {
                text: s["keyboard.local_help"]; color: theme.textSecondary
                Layout.fillWidth: true; wrapMode: Text.WordWrap
            }
            Button {
                text: s["keyboard.local"]
                onClicked: backend.openScreenshotInteractionSettings()
            }
            Item { Layout.preferredHeight: 18 }
        }
    }
}
