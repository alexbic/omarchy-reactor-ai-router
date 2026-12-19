import QtQuick
import qs.Commons
import qs.Ui

ToggleSwitch {
  trackHeight: Style.space(16)
  activeFocusOnTab: enabled
  hasCursor: activeFocus
  opacity: enabled ? 1 : 0.4
  Accessible.role: Accessible.CheckBox
  Accessible.checked: checked
  Accessible.onPressAction: if (enabled && !busy) toggled()
  Keys.onReturnPressed: if (enabled && !busy) toggled()
  Keys.onSpacePressed: if (enabled && !busy) toggled()
}
