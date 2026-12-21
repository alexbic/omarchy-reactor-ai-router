import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons

Rectangle {
  id: tabs
  required property var settings
  readonly property var tr: settings.tr
  visible: tabs.settings.networkProfile
  enabled: settings.networkAvailable
  implicitWidth: Math.max(Style.space(354),buttons.implicitWidth + 2 * buttons.spacing)
  implicitHeight: buttons.implicitHeight + 2 * buttons.spacing
  radius: Style.cornerRadius
  color: Qt.alpha(Commons.Color.popups.text,0.06)

  component TabIndicator: Rectangle {
    visible: parent.selected
    anchors.horizontalCenter: parent.horizontalCenter
    anchors.bottom: parent.bottom
    anchors.bottomMargin: Style.space(2)
    width: Math.max(0,parent.width - 2 * Style.space(10))
    height: 2
    color: Commons.Color.accent
  }

  RowLayout {
    id: buttons
    // Keep any leftover pixels in the outer margins, not in one of the tabs.
    readonly property real cellWidth: Math.max(0, Math.floor((tabs.width - 4 * spacing) / 3))
    anchors.centerIn: parent
    width: 3 * cellWidth + 2 * spacing
    spacing: Style.space(3)
    uniformCellSizes: true
    ReactorButton {
      objectName: "tabLocal"
      Layout.fillWidth: true
      Layout.fillHeight: true
      Layout.minimumWidth: 0
      text: tabs.tr.t("tabLocal")
      selected: tabs.settings.currentTab === "local"
      onClicked: tabs.settings.showTab("local")
      TabIndicator {}
    }
    ReactorButton {
      objectName: "tabVpn"
      Layout.fillWidth: true
      Layout.fillHeight: true
      Layout.minimumWidth: 0
      text: tabs.tr.t("tabVpn")
      selected: tabs.settings.currentTab === "vpn"
      onClicked: tabs.settings.showTab("vpn")
      TabIndicator {}
    }
    ReactorButton {
      objectName: "tabProxy"
      Layout.fillWidth: true
      Layout.fillHeight: true
      Layout.minimumWidth: 0
      text: tabs.tr.t("tabProxy")
      selected: tabs.settings.currentTab === "proxy"
      onClicked: tabs.settings.showTab("proxy")
      TabIndicator {}
    }
  }
}
