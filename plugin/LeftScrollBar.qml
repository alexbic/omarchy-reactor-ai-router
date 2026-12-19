import QtQuick
import QtQuick.Controls.Basic as Basic
import qs.Commons
import qs.Commons as Commons

Basic.ScrollBar {
  id: bar
  required property Flickable list
  parent: list
  orientation: Qt.Vertical
  size: Math.min(1,list.visibleArea.heightRatio)
  Binding {
    target: bar
    property: "position"
    value: Math.max(0,bar.list.visibleArea.yPosition)
    when: !bar.pressed
    restoreMode: Binding.RestoreNone
  }
  onPositionChanged: {
    if (pressed) {
      list.cancelFlick()
      list.contentY = list.originY + Math.max(0,Math.min(1-size,position))*list.contentHeight
    }
  }
  anchors.left: list.left
  anchors.top: list.top
  anchors.bottom: list.bottom
  z: 3
  width: Style.space(12)
  padding: Style.space(3)
  policy: list.contentHeight > list.height ? Basic.ScrollBar.AlwaysOn : Basic.ScrollBar.AlwaysOff
  minimumSize: Math.min(1, Style.space(26) / Math.max(1,height))
  interactive: true
  hoverEnabled: true
  background: Rectangle {
    color: Qt.alpha(Commons.Color.popups.text,0.08)
    radius: width/2
  }
  contentItem: Rectangle {
    implicitWidth: Style.space(6)
    radius: width/2
    color: Commons.Color.accent
    opacity: bar.hovered || bar.pressed ? 1 : 0.68
  }
}
