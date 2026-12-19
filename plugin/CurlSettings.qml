import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "State.js" as State

ColumnLayout {
  id: settings
  required property var host
  readonly property var tr: host.tr
  readonly property var snapshot: host.snapshot
  readonly property var net: snapshot && snapshot.network
  readonly property bool sharing: !!net && net.active
  required property string preferredAddress
  property var entries: []
  property string address: "127.0.0.1"
  property string modelId: "auto"
  property bool chat: true
  property bool stream: false
  readonly property bool local: address === "127.0.0.1"
  readonly property var targets: [{value:"127.0.0.1",label:host.endpoint}].concat(
    sharing ? entries.filter(e => net.bind === "0.0.0.0" || net.bind === e.ip).map(e =>
      ({value:e.ip,label:e.name + "  ·  http://" + e.ip + ":" + net.port + "/v1"})) : [])
  readonly property var profiles: snapshot ? [{value:"auto",label:"AUTO"}].concat(
    snapshot.models.filter(m => m.role !== "cloud").map(m => ({value:m.id,label:m.id}))) : []
  readonly property string commandText: State.curlCommand(snapshot,address,chat,modelId,prompt.text,stream)
  spacing: Style.space(10)

  function chooseAddress(ip) {
    address = ip
    if (!profiles.some(m => m.value === modelId)) modelId = "auto"
  }
  onVisibleChanged: {
    if (visible && snapshot) {
      modelId = snapshot.mode
      chooseAddress("127.0.0.1")
      prompt.text = tr.t("curlSample")
      if (sharing) scan.running = true
    } else prompt.clear()
  }
  onTargetsChanged: if (!targets.some(t => t.value === address)) chooseAddress("127.0.0.1")
  Process {
    id: scan
    command: [Quickshell.env("HOME") + "/.local/bin/reactorctl","network-info"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        settings.entries = State.interfaces(text,settings.net && settings.net.bind !== "0.0.0.0")
        if (settings.targets.some(t => t.value === settings.preferredAddress))
          settings.chooseAddress(settings.preferredAddress)
      }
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
    visible: settings.sharing
    Layout.fillWidth: true
    label: settings.tr.t("curlAddress")
    value: settings.address
    options: settings.targets
    onChanged: value => settings.chooseAddress(value)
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
    text: settings.tr.t(settings.local ? "curlLocal" : "curlNetwork")
    opacity: 0.8
  }
}
