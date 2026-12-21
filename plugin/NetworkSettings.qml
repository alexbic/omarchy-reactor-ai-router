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
  readonly property string generation: host.snapshot && host.snapshot.generation || ""
  readonly property bool networkProfile: State.networkProfile(host.snapshot)
  readonly property bool networkAvailable: networkProfile && host.connected && visible && host.opened
  readonly property var net: networkProfile ? host.snapshot.network : null
  readonly property string endpoint: State.endpoint(host.snapshot)
  readonly property string mode: endpoint ? (net && net.mode || "local") : ""
  // Follow the listener until the user explicitly browses another tab.
  readonly property string currentTab: networkProfile ? (editor || mode || "local") : mode
  readonly property bool sharing: networkProfile && !!net && net.active && !!endpoint
  readonly property string suffix: sharing ? net.suffix : ""
  readonly property var activeRows: State.activeVpns(net)
  readonly property var choices: networkAvailable && currentTab === "vpn" ? State.availableVpns(entries,net) : []
  readonly property string access: JSON.stringify([networkProfile,mode,endpoint,activeRows])
  readonly property var selectedVpn: activeRows.find(row => row.url === pickedUrl) || activeRows[0] || null
  readonly property string proxyAddress: networkAvailable && currentTab === "proxy" && mode === "proxy" ? endpoint : ""
  readonly property string address: currentTab === "local" ? State.localEndpoint(host.snapshot) : currentTab === "vpn" ? (selectedVpn ? selectedVpn.url : "") : (proxy.text === proxyAddress ? proxyAddress : "")
  readonly property bool canUseAddress: visible && host.opened && host.connected && !host.pending && State.activeEndpoint(host.snapshot,address)
  readonly property bool tokenVisible: networkAvailable && details && sharing && currentTab === mode && !!address
  readonly property bool firewallVisible: tokenVisible && currentTab === "vpn" && !!selectedVpn && State.ipv4(selectedVpn.ip)
  readonly property var scan: discovery.item ? discovery.item.scanner : null
  readonly property var readKey: monitor.item ? monitor.item.reader : null
  readonly property var hideTimer: monitor.item ? monitor.item.timeout : null
  property int secretEpoch: 0
  property string editor: ""
  property var entries: []
  property string helper: "unavailable"
  property var observed: null
  property bool scanned: false
  property int scanEpoch: 0
  property bool confirming: false
  property string secret: ""
  property bool revealing: false
  property string pickedUrl: ""
  property bool details: false
  signal curlRequested(string url)
  spacing: Style.space(6)

  function conceal() {
    revealing = false
    secret = ""
    ++secretEpoch
    if (hideTimer) hideTimer.stop()
    if (readKey && readKey.running) readKey.running = false
    confirming = false
  }
  function resetControls(tab = "") {
    details = false
    pickedUrl = ""
    ++scanEpoch
    if (scan && scan.running) scan.running = false
    entries = []
    helper = "unavailable"
    observed = null
    scanned = false
    proxy.clear()
    conceal()
    editor = tab
    if (proxyAddress) proxy.text = proxyAddress
  }
  function showTab(tab) {
    if (!networkAvailable || !["local","vpn","proxy"].includes(tab)) return
    if (tab !== currentTab) resetControls(tab)
    else editor = tab
  }
  function pickVpn(url) {
    if (!networkAvailable || currentTab !== "vpn" || !activeRows.some(row => row.url === url)) return
    pickedUrl = url
  }
  function useAddress(url, curl) {
    if (!canUseAddress || url !== address) return
    if (curl) curlRequested(url)
    else host.copyValue("endpoint",url)
  }
  function useLocal() {
    if (!networkAvailable || host.pending) return
    showTab("local")
    conceal()
    // Local status does not rule out an unreadable grant on disk.
    host.request("network-off", "")
  }
  function openVpn() {
    showTab("vpn")
  }
  function refreshVpn() {
    if (!networkAvailable || !scan || currentTab !== "vpn" || scan.running) return
    scan.epoch = scanEpoch
    scan.running = true
  }
  function applyScan(text, job = scan) {
    if (!networkAvailable || !scan || currentTab !== "vpn" || job !== scan || scan.epoch !== scanEpoch) return
    const info = State.networkInfo(text)
    const rows = info ? info.interfaces : []
    if (JSON.stringify(entries) !== JSON.stringify(rows)) entries = rows
    helper = info ? info.helper : "unavailable"
    observed = info ? info.observed : null
    scanned = true
  }
  function useVpn(row) {
    if (!networkAvailable || !row || host.pending || !scan || scan.running || currentTab !== "vpn" || !State.validNetwork(net) ||
        !State.availableVpns(entries,net).some(e => e.name === row.name && e.ip === row.ip && e.kind === row.kind)) return
    conceal()
    host.request(net.mode === "proxy" ? "network-on" : "network-add", "vpn:" + row.name + ":" + row.ip)
  }
  function removeVpn(row) {
    if (!networkAvailable || currentTab !== "vpn" || !row || host.pending || !State.activeVpns(net).some(e => e.name === row.name && e.ip === row.ip)) return
    conceal()
    host.request("network-remove", "vpn:" + row.name + ":" + row.ip)
  }
  function copyVpn(row) {
    if (!networkAvailable || currentTab !== "vpn" || !row || host.pending || !State.activeVpns(net).some(e =>
        e.name === row.name && e.ip === row.ip && e.url === row.url)) return
    host.copyValue("endpoint",row.url)
  }
  function useProxy(url) {
    if (!networkAvailable || host.pending || currentTab !== "proxy" || !State.proxyUrl(url)) return
    conceal()
    host.request("network-on", "proxy:" + url)
  }
  function openProxy() {
    if (!networkAvailable || host.pending) return
    showTab("proxy")
    if (mode === "proxy") proxy.text = net.url
    proxy.forceActiveFocus()
    proxy.selectAll()
  }
  function toggleReveal() {
    if (!tokenVisible || host.pending || !readKey || readKey.running) return
    if (revealing) { conceal(); return }
    confirming = false
    revealing = true
    hideTimer.restart()
    readKey.epoch = ++secretEpoch
    readKey.command = [Quickshell.env("HOME") + "/.local/bin/reactorctl","network-read","--generation",generation]
    readKey.running = true
  }
  function copyToken() {
    if (tokenVisible && !host.pending) host.request("network-copy","")
  }
  function rotateToken() {
    if (!tokenVisible || host.pending) return
    const confirmed = confirming
    conceal()
    if (confirmed) host.request("network-rotate","")
    else confirming = true
  }
  onNetworkProfileChanged: resetControls()
  onEditorChanged: if (!networkProfile && editor) resetControls()
  onGenerationChanged: resetControls()
  onSuffixChanged: conceal()
  onAccessChanged: {
    conceal()
    if (!activeRows.some(row => row.url === pickedUrl)) pickedUrl = ""
  }
  onModeChanged: details = false
  onTokenVisibleChanged: if (!tokenVisible) conceal()
  onProxyAddressChanged: proxy.text = proxyAddress
  onNetworkAvailableChanged: if (!networkAvailable) resetControls()

  // Destroy the scanner when leaving VPN. A late result cannot belong to a new tab.
  Loader {
    id: discovery
    visible: false
    active: settings.networkAvailable && settings.currentTab === "vpn"
    onLoaded: Qt.callLater(settings.refreshVpn)
    sourceComponent: Item {
      property alias scanner: scanProcess
      Timer {
        running: settings.networkAvailable && settings.currentTab === "vpn"
        interval: 3000
        repeat: true
        onTriggered: settings.refreshVpn()
      }
      Process {
        id: scanProcess
        property int epoch: -1
        command: [Quickshell.env("HOME") + "/.local/bin/reactorctl","network-info"]
        stdout: StdioCollector {
          waitForEnd: true
          onStreamFinished: settings.applyScan(text,scanProcess)
        }
        onExited: code => {
          if (code !== 0) settings.applyScan("",scanProcess)
        }
      }
    }
  }
  Loader {
    id: monitor
    visible: false
    active: settings.tokenVisible
    sourceComponent: Item {
      property alias reader: keyProcess
      property alias timeout: secretTimeout
      Timer { id: secretTimeout; interval: 15000; onTriggered: settings.conceal() }
      Process {
        id: keyProcess
        property int epoch: -1
        readonly property bool current: settings.tokenVisible && settings.revealing &&
          settings.readKey === keyProcess && settings.secretEpoch === epoch
        stdout: SplitParser {
          onRead: line => {
            if (!keyProcess.current) return
            settings.secret = State.networkSecret(line, settings.suffix)
            if (!settings.secret) settings.host.failed = true
          }
        }
        onExited: code => {
          if (code !== 0 && keyProcess.current) {
            settings.conceal()
            settings.host.failed = true
          }
        }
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
  FontMetrics {
    id: actionMetrics
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    readonly property real labelWidth: Math.max(advanceWidth(settings.tr.t("accessCopy")),
      advanceWidth(settings.tr.t("copied")),advanceWidth(settings.tr.t("accessCurl")))
  }
  component AddressAction: Action {
    enabled: settings.canUseAddress
    Layout.preferredWidth: Math.ceil(actionMetrics.labelWidth + 2 * horizontalPadding + Style.space(4))
    Layout.preferredHeight: curlButton.implicitHeight
  }
  readonly property string vpnHint: !scanned ? "…" : tr.t(activeRows.length >= 16 ? "networkLimit" : choices.length ? "networkChoose" : "networkEmpty")
  RowLayout {
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    spacing: Style.space(6)
    Rectangle {
      visible: settings.currentTab !== "proxy"
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      implicitHeight: Math.max(curlButton.implicitHeight,urlText.implicitHeight)
      color: Qt.alpha(Commons.Color.popups.text,0.06)
      radius: Style.cornerRadius
      Caption {
        id: urlText
        objectName: "accessUrl"
        anchors.fill: parent
        leftPadding: Style.space(8)
        rightPadding: leftPadding
        topPadding: Style.space(3)
        bottomPadding: topPadding
        verticalAlignment: Text.AlignVCenter
        text: settings.address || (settings.currentTab === "vpn" ? settings.vpnHint : "—")
        font.pixelSize: Style.font.body
        wrapMode: Text.WrapAnywhere
      }
    }
    TextField {
      id: proxy
      objectName: "accessProxyUrl"
      visible: settings.currentTab === "proxy"
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      maximumLength: 272
      placeholderText: "https://api.example.org/v1"
      readonly property bool valid: State.proxyUrl(text)
      foreground: valid || !text ? Commons.Color.popups.text : Commons.Color.warning
      Keys.onEscapePressed: text = settings.proxyAddress
    }
    AddressAction {
      objectName: "accessCopy"
      text: settings.tr.t(settings.address && settings.host.copied === settings.address ? "copied" : "accessCopy")
      tooltipText: settings.tr.t("copyEndpoint")
      onClicked: settings.useAddress(settings.address,false)
    }
    AddressAction {
      id: curlButton
      objectName: "accessCurl"
      text: settings.tr.t("accessCurl")
      tooltipText: settings.tr.t("curlTitle")
      onClicked: settings.useAddress(settings.address,true)
    }
  }
  RowLayout {
    visible: settings.networkProfile
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    spacing: Style.space(6)
    Caption {
      objectName: "accessActive"
      Layout.fillWidth: !vpnPicker.visible
      text: settings.mode ? settings.tr.t("accessActive").arg(settings.tr.t(settings.mode === "vpn" ? "tabVpn" :
            settings.mode === "proxy" ? "tabProxy" : "tabLocal")) : settings.tr.t("notListening")
      color: settings.mode ? Commons.Color.accent : Commons.Color.warning
      font.bold: true
    }
    Dropdown {
      id: vpnPicker
      objectName: "accessVpnPick"
      visible: settings.currentTab === "vpn" && settings.activeRows.length > 1
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      label: settings.tr.t("accessVpnPick")
      options: settings.activeRows.map(row => ({value:row.url,label:row.name + " · " + row.ip}))
      value: settings.selectedVpn ? settings.selectedVpn.url : ""
      onChanged: url => {
        settings.pickVpn(url)
        vpnPicker.value = Qt.binding(() => settings.selectedVpn ? settings.selectedVpn.url : "")
      }
    }
    Action {
      objectName: "accessDisable"
      visible: settings.networkProfile && settings.currentTab === "local"
      text: settings.tr.t("accessDisable")
      onClicked: settings.useLocal()
    }
    Action {
      objectName: "accessProxyApply"
      visible: settings.currentTab === "proxy"
      enabled: settings.networkAvailable && !settings.host.pending && proxy.valid && proxy.text !== settings.proxyAddress
      text: settings.tr.t("accessProxyApply")
      onClicked: settings.useProxy(proxy.text)
    }
    Action {
      objectName: "accessDetails"
      visible: settings.currentTab !== "local"
      text: settings.tr.t("accessDetails")
      selected: settings.details
      onClicked: settings.details = !settings.details
    }
  }
  Caption {
    visible: settings.details && settings.currentTab === "proxy" && !!settings.net
    text: settings.net ? settings.tr.t("proxyHint").arg(settings.net.port) : ""
  }
  RowLayout {
    visible: settings.details && settings.currentTab === "vpn" && !!settings.selectedVpn
    Layout.fillWidth: true
    Caption {
      text: settings.selectedVpn ? settings.selectedVpn.name + "  ·  " + settings.selectedVpn.kind : ""
      font.bold: true
    }
    Action {
      objectName: "accessVpnRemove"
      text: settings.tr.t("networkRemove")
      onClicked: settings.removeVpn(settings.selectedVpn)
    }
  }
  Loader {
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    active: settings.firewallVisible
    visible: active
    sourceComponent: FirewallSettings {
      host: settings.host
      row: settings.selectedVpn
    }
  }
  Caption {
    visible: settings.details && settings.currentTab === "vpn" && !!settings.selectedVpn
    text: settings.vpnHint
  }
  Item {
    id: vpnList
    visible: settings.choices.length > 0 && (settings.details || !settings.selectedVpn)
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    Layout.preferredHeight: Math.min(vpnFlick.contentHeight,Style.space(132))
    Flickable {
      id: vpnFlick
      anchors.fill: parent
      contentHeight: items.implicitHeight
      boundsBehavior: Flickable.StopAtBounds
      clip: true
      ColumnLayout {
        id: items
        x: vpnFlick.contentHeight > vpnFlick.height ? Style.space(14) : 0
        width: Math.max(0,vpnFlick.width - x)
        spacing: Style.space(4)
        Repeater {
          model: vpnList.visible ? settings.choices : []
          delegate: RowLayout {
            id: vpnRow
            required property var modelData
            Layout.fillWidth: true
            spacing: Style.space(6)
            Caption {
              text: vpnRow.modelData.name + "  ·  " + vpnRow.modelData.kind + "  ·  " + vpnRow.modelData.ip
              wrapMode: Text.WrapAnywhere
            }
            Action {
              enabled: !settings.host.pending && !!settings.scan && !settings.scan.running
              text: settings.tr.t(settings.mode === "proxy" ? "networkReplace" : "networkAdd")
              onClicked: settings.useVpn(vpnRow.modelData)
            }
          }
        }
      }
    }
    LeftScrollBar { parent: vpnList; list: vpnFlick }
  }
  Caption {
    visible: settings.details && settings.currentTab === "vpn" && settings.scanned
    text: settings.tr.t("networkDiscovery").arg(settings.tr.t(settings.helper === "ready" ? "helper_ready" :
          settings.helper === "absent" ? "helper_absent" : "helper_unavailable"))
          .arg(settings.observed === null ? "—" : settings.observed)
    opacity: 0.8
  }
  RowLayout {
    visible: settings.tokenVisible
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
      enabled: !!settings.readKey && !settings.readKey.running && !settings.host.pending
      text: settings.revealing ? "󰈉" : "󰈈"
      fontSize: Style.font.body
      selected: settings.revealing
      tooltipText: settings.tr.t(settings.revealing ? "hideToken" : "showToken")
      Accessible.name: tooltipText
      onClicked: settings.toggleReveal()
    }
    Action {
      text: settings.tr.t(settings.host.copied === "network" ? "copied" : "copyNetworkKey")
      onClicked: settings.copyToken()
    }
    Action {
      text: settings.tr.t(settings.confirming ? "confirmRotate" : "rotateKey")
      onClicked: settings.rotateToken()
    }
  }
  RowLayout {
    visible: settings.tokenVisible && settings.confirming
    Layout.fillWidth: true
    Caption { text: settings.tr.t("rotateHint") }
    Action { text: settings.tr.t("cancel"); onClicked: settings.confirming = false }
  }
}