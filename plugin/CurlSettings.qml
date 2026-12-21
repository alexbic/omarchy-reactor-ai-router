import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "State.js" as State

ColumnLayout {
  id: settings
  required property var host
  readonly property var tr: host.tr
  readonly property var snapshot: host.snapshot
  readonly property string localUrl: State.localEndpoint(snapshot)
  readonly property bool networkProfile: State.networkProfile(snapshot)
  readonly property bool sharing: networkProfile && targets.length > 1
  readonly property var targets: State.curlTargets(snapshot)
  property string selectedUrl: ""
  property string selectedIdentity: ""
  // Never substitute the new primary URL for an expired selection.
  readonly property string address: targets.some(row => row.value === selectedUrl) ? selectedUrl : ""
  function selectTarget(url) {
    selectedUrl = targets.some(row => row.value === url) ? url : ""
  }

  // Pin only the chosen endpoint. A refresh may reorder or replace other VPNs.
  function targetIdentity() {
    if (!State.activeEndpoint(snapshot, selectedUrl)) return ""
    const vpn = State.networkProfile(snapshot) &&
      State.activeVpns(snapshot.network).find(row => row.url === selectedUrl)
    return JSON.stringify([snapshot.generation, selectedUrl, vpn ? [vpn.name, vpn.ip, vpn.kind] : null])
  }
  onSelectedUrlChanged: selectedIdentity = targetIdentity()
  onSnapshotChanged: if (selectedUrl && selectedIdentity !== targetIdentity()) selectedUrl = ""
  onNetworkProfileChanged: selectedUrl = ""

  property string modelId: "auto"
  property bool chat: true
  property bool stream: false
  readonly property var profiles: snapshot ? [{value:"auto",label:"AUTO"}].concat(
    snapshot.models.filter(m => m.role !== "cloud").map(m => ({value:m.id,label:m.id}))) : []
  readonly property string commandText: State.curlCommand(snapshot,address,chat,modelId,prompt.text,stream)
  spacing: Style.space(10)

  onVisibleChanged: {
    if (visible && snapshot) {
      modelId = profiles.some(m => m.value === snapshot.mode) ? snapshot.mode : "auto"
      prompt.text = tr.t("curlSample")
    } else {
      selectedUrl = ""
      prompt.clear()
    }
  }
  component Caption: Text {
    Layout.fillWidth: true
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    color: Commons.Color.popups.text
  }
  component Action: ReactorButton {
    Layout.fillWidth: true
  }
  Dropdown {
    id: targetPicker
    visible: settings.sharing || (!settings.address && settings.targets.length > 0)
    Layout.fillWidth: true
    label: settings.tr.t("curlAddress")
    value: settings.address
    options: settings.targets
    onChanged: url => {
      settings.selectTarget(url)
      targetPicker.value = Qt.binding(() => settings.address)
    }
  }
  RowLayout {
    Layout.fillWidth: true
    Action {
      text: "GET  /models"
      selected: !settings.chat
      onClicked: settings.chat = false
    }
    Action {
      text: "POST  /chat/completions"
      selected: settings.chat
      onClicked: settings.chat = true
    }
  }
  SearchableDropdown {
    visible: settings.chat
    Layout.fillWidth: true
    label: settings.tr.t("curlModel")
    value: settings.modelId
    options: settings.profiles
    onChanged: value => settings.modelId = value
  }
  TextField {
    id: prompt
    visible: settings.chat
    Layout.fillWidth: true
    maximumLength: 1024
    placeholderText: settings.tr.t("curlPrompt")
  }
  Toggle {
    visible: settings.chat
    Layout.fillWidth: true
    label: settings.tr.t("curlStream")
    checked: settings.stream
    onClicked: settings.stream = !settings.stream
  }
  Rectangle {
    Layout.fillWidth: true
    implicitHeight: Math.min(Style.space(190),preview.implicitHeight + Style.space(20))
    color: Qt.alpha(Commons.Color.popups.text,0.06)
    radius: Style.cornerRadius
    Flickable {
      anchors.fill: parent
      anchors.margins: Style.space(10)
      contentHeight: preview.implicitHeight
      onContentHeightChanged: contentY = 0
      clip: true
      boundsBehavior: Flickable.StopAtBounds
      Caption {
        id: preview
        width: parent.width
        text: settings.commandText
      }
    }
  }
  Caption {
    visible: settings.chat && settings.modelId === "auto" && settings.host.usingJev
    text: settings.tr.t("curlJev")
  }
  Caption {
    visible: settings.networkProfile || !!settings.address
    text: !settings.networkProfile ? settings.tr.t("curlLoopback") : !settings.address ? settings.tr.t("notListening") :
          settings.tr.t(settings.address === settings.localUrl ? "curlLocal" : "curlNetwork")
    opacity: 0.8
  }
}
