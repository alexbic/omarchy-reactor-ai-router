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
  readonly property var net: host.snapshot && host.snapshot.network || ({active:false,bind:"",port:19482,suffix:""})
  readonly property bool sharing: net.active
  readonly property string binding: net.bind
  readonly property string suffix: net.suffix
  readonly property string clientIp: !sharing ? "127.0.0.1" : binding !== "0.0.0.0" ? binding :
    entries.length ? entries[0].ip : ""
  readonly property string currentIp: sharing ? binding : "127.0.0.1"
  readonly property string nextIp: State.nextAddress(net)
  readonly property string url: sharing ? networkUrl(binding) : host.endpoint
  readonly property string copyId: sharing ? clientIp : "endpoint"
  property var assigned: []
  readonly property var entries: assigned.filter(e => e.wired === true)
  property bool requested: false
  readonly property bool external: sharing || requested
  property bool manual: false
  property bool confirming: false
  property string secret: ""
  property bool revealing: false
  signal curlRequested()
  spacing: Style.space(6)

  function conceal() {
    revealing = false
    secret = ""
    hideTimer.stop()
    confirming = false
  }
  function networkUrl(ip) {
    return "http://" + ip + ":" + net.port + "/v1"
  }
  function updateAddress(ip) {
    conceal()
    manual = false
    requested = !sharing && ip !== "127.0.0.1"
    if (ip === "127.0.0.1") {
      if (binding) host.request("network-off","")
    } else if (!sharing || ip !== binding) host.request("network-on",ip)
  }
  function resetControls() {
    requested = false
    manual = false
    picker.close()
    conceal()
  }
  onSharingChanged: {
    requested = false
    if (!sharing) resetControls()
    else if (visible) scan.running = true
  }
  onSuffixChanged: conceal()
  onBindingChanged: {
    conceal()
    if (visible && binding === "0.0.0.0") scan.running = true
  }
  onVisibleChanged: {
    if (!visible) resetControls()
    else if (settings.sharing) scan.running = true
  }
  Connections {
    target: settings.host
    function onOpenedChanged() {
      if (!settings.host.opened) settings.resetControls()
      else if (settings.sharing) scan.running = true
    }
  }
  Process {
    id: scan
    command: [Quickshell.env("HOME") + "/.local/bin/reactorctl","network-info"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: settings.assigned = State.interfaces(text,true)
    }
  }
  Timer { id: hideTimer; interval: 15000; onTriggered: settings.conceal() }
  Process {
    id: readKey
    stdout: SplitParser {
      onRead: line => {
        if (!settings.revealing || !settings.visible || !settings.sharing) return
        settings.secret = State.networkSecret(line, settings.suffix)
        if (!settings.secret) settings.host.failed = true
      }
    }
    onExited: code => {
      if (code !== 0 && settings.revealing) {
        settings.conceal()
        settings.host.failed = true
      }
    }
  }
  component Caption: Text {
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    color: Commons.Color.popups.text
  }
  component Action: ReactorButton {
    enabled: !settings.host.pending
  }
  RowLayout {
    Layout.fillWidth: true
    spacing: Style.space(6)
    Action {
      visible: !!settings.host.snapshot && !!settings.host.snapshot.network
      text: settings.external ? "󰖟" : "󰌢"
      fontSize: Style.font.body
      selected: settings.external
      tooltipText: settings.external ? settings.tr.t("networkActive") :
                   settings.nextIp === "0.0.0.0" ? settings.tr.t("networkWarning") :
                   settings.tr.t("networkTitle").arg(settings.nextIp)
      Accessible.name: tooltipText
      onClicked: {
        if (!settings.external) scan.running = true
        settings.updateAddress(settings.external ? "127.0.0.1" : settings.nextIp)
      }
    }
    Action {
      visible: !settings.external
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      leftAlign: true
      fontSize: Style.font.body
      text: settings.host.copied === "endpoint" ? settings.tr.t("copied") : settings.host.endpoint
      tooltipText: settings.tr.t("copyEndpoint")
      onClicked: settings.host.copyValue("endpoint")
    }
    Dropdown {
      id: picker
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      visible: settings.external && !settings.manual
      enabled: !settings.host.pending
      readonly property string displayed: !settings.sharing ? settings.tr.t("selectIp") : popupOpen ? settings.currentIp :
        settings.copyId && settings.host.copied === settings.copyId ? settings.tr.t("copied") : settings.url
      value: displayed
      options: [{value:"0.0.0.0",label:settings.networkUrl("0.0.0.0") + "  ·  " + settings.tr.t("allInterfaces")}]
               .concat(settings.entries.map(e => ({value:e.ip,label:settings.networkUrl(e.ip) + "  ·  " + e.name})),
                       [{value:"manual",label:settings.tr.t("manualIp")}])
      onPopupOpenChanged: if (popupOpen) {
        settings.conceal()
        scan.running = true
      }
      onChanged: ip => {
        // The shared dropdown assigns value before emitting changed.
        value = Qt.binding(() => picker.displayed)
        if (ip !== "manual") { settings.updateAddress(ip); return }
        settings.manual = true
        address.text = settings.sharing ? settings.binding : settings.nextIp
        Qt.callLater(() => { address.forceActiveFocus(); address.selectAll() })
      }
      MouseArea {
        anchors.fill: parent
        anchors.rightMargin: Style.spacing.controlHeight
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: {
          if (!settings.sharing || !settings.clientIp) picker.open()
          else settings.host.copyNetwork(settings.clientIp)
        }
        PanelToolTip {
          visible: settings.sharing && parent.containsMouse && !picker.popupOpen
          text: !settings.clientIp ? settings.tr.t("noAddress") : settings.tr.t("copyEndpoint") +
                (settings.binding === "0.0.0.0" ? "  ·  " + settings.networkUrl(settings.clientIp) : "")
        }
      }
    }
    TextField {
      id: address
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      visible: settings.external && settings.manual
      maximumLength: 15
      placeholderText: settings.tr.t("manualIp")
      readonly property bool valid: State.ipv4(text) &&
        (text === "0.0.0.0" || settings.assigned.some(e => e.ip === text))
      foreground: valid ? Commons.Color.popups.text : Commons.Color.warning
      onAccepted: if (valid && !settings.host.pending) settings.updateAddress(text)
      Keys.onEscapePressed: settings.manual = false
      onActiveFocusChanged: if (!activeFocus) settings.manual = false
      PanelToolTip {
        visible: address.activeFocus
        text: settings.tr.t(address.valid ? "applyIp" : "invalidIp")
      }
    }
    Action {
      text: "cURL"
      enabled: true
      tooltipText: settings.tr.t("curlTitle")
      onClicked: settings.curlRequested()
    }
  }
  RowLayout {
    visible: settings.sharing
    Layout.fillWidth: true
    spacing: Style.space(6)
    Rectangle {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      implicitHeight: Math.max(eye.implicitHeight,token.implicitHeight + Style.space(10))
      color: Qt.alpha(Commons.Color.popups.text,0.06)
      radius: Style.cornerRadius
      Caption {
        id: token
        anchors.fill: parent
        anchors.leftMargin: Style.space(10)
        anchors.rightMargin: Style.space(10)
        verticalAlignment: Text.AlignVCenter
        wrapMode: Text.WrapAnywhere
        text: settings.secret || "rnet_••••••••••••" + settings.suffix
        Accessible.name: settings.tr.t("networkToken")
      }
    }
    Action {
      id: eye
      enabled: !readKey.running && !settings.host.pending
      text: settings.revealing ? "󰈉" : "󰈈"
      fontSize: Style.font.body
      selected: settings.revealing
      tooltipText: settings.tr.t(settings.revealing ? "hideToken" : "showToken")
      Accessible.name: tooltipText
      onClicked: {
        if (settings.revealing) { settings.conceal(); return }
        settings.confirming = false
        settings.revealing = true
        hideTimer.restart()
        readKey.command = [Quickshell.env("HOME") + "/.local/bin/reactorctl","network-read",
                           "--generation",settings.host.snapshot.generation]
        readKey.running = true
      }
    }
    Action {
      text: settings.tr.t(settings.host.copied === "network" ? "copied" : "copyNetworkKey")
      onClicked: settings.host.request("network-copy","")
    }
    Action {
      text: settings.tr.t(settings.confirming ? "confirmRotate" : "rotateKey")
      onClicked: {
        const confirmed = settings.confirming
        settings.conceal()
        if (confirmed) settings.host.request("network-rotate","")
        else settings.confirming = true
      }
    }
  }
  RowLayout {
    visible: settings.sharing && settings.confirming
    Layout.fillWidth: true
    Caption { text: settings.tr.t("rotateHint") }
    Action { text: settings.tr.t("cancel"); onClicked: settings.confirming = false }
  }
  Caption {
    visible: !settings.sharing && (!!settings.binding || (settings.requested && !settings.host.pending))
    text: settings.tr.t("notListening")
  }
}
