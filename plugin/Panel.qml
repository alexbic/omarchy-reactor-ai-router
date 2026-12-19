import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "State.js" as State

Item {
  id: root
  property var shell: null
  property var manifest: null
  property bool opened: false
  property var snapshot: null
  property bool failed: false
  property string section: ""
  readonly property bool pending: task.running
  readonly property bool usingJev: connected && snapshot.jev !== "missing" && snapshot.jevEnabled === true
  property bool editing: false
  readonly property bool saving: writer.running
  readonly property int port: connected ? snapshot.port : 19480
  readonly property string endpoint: "http://127.0.0.1:" + port + "/v1"
  property string copied: ""
  signal sourceChanged()
  signal policyResult(bool ok)
  function copyNetwork(ip) {
    if (!connected || clipboard.running || !snapshot.network.active || !State.ipv4(ip) || ip === "0.0.0.0") return
    clipboard.kind = ip
    clipboard.command = ["/usr/bin/wl-copy", "--type", "text/plain", "--", "http://" + ip + ":" + snapshot.network.port + "/v1"]
    clipboard.running = true
  }
  function copyValue(kind, command = "") {
    if (!connected || clipboard.running) return
    if (kind !== "endpoint" && (kind !== "curl" || !command)) return
    clipboard.kind = kind
    clipboard.pending = kind === "endpoint" ? endpoint : command
    clipboard.command = ["/usr/bin/wl-copy", "--type", "text/plain"]
    clipboard.stdinEnabled = true
    clipboard.running = true
  }
  function savePolicy(data) {
    if (!connected || writer.running) return false
    failed = false
    writer.pending = JSON.stringify(data)
    writer.command = [Quickshell.env("HOME") + "/.local/bin/reactorctl", "policy", "--generation", snapshot.generation]
    writer.stdinEnabled = true
    writer.running = true
    return true
  }
  Process {
    id: clipboard
    property string kind: ""
    property string pending: ""
    onStarted: {
      if (stdinEnabled) { write(pending); pending = ""; stdinEnabled = false }
    }
    onExited: function(code) {
      if (code === 0) { root.copied = kind; copiedTimer.restart() }
      else root.failed = true
    }
  }
  Timer { id: copiedTimer; interval: 1400; onTriggered: root.copied = "" }
  Process {
    id: writer
    property string pending: ""
    onStarted: { write(pending); pending = ""; stdinEnabled = false }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        const s = State.decode(text)
        if (s) root.snapshot = s
      }
    }
    onExited: function(code) {
      root.failed = code !== 0
      root.policyResult(code === 0)
      if (code === 0) root.request("status","")
    }
  }
  readonly property bool connected: snapshot !== null
  readonly property bool online: connected && (snapshot.cloud === "connected" || snapshot.models.some(m => m.role === "cloud"))
  readonly property var tr: strings
  function open(payload) { opened = true; request("status", "") }
  function close() { opened = false }
  function dismiss() {
    if (shell && manifest) shell.hide(manifest.id)
    else close()
  }
  function saveJevKey(value) {
    if (!connected || task.running || !State.validJevKey(value)) return false
    failed = false
    task.command = [Quickshell.env("HOME") + "/.local/bin/reactorctl", "jev-key", "--generation", snapshot.generation]
    task.secret = value
    task.stdinEnabled = true
    task.running = true
    return true
  }
  function request(action, value) {
    if (task.running || (action !== "status" && !connected)) return
    failed = false
    var args = [Quickshell.env("HOME") + "/.local/bin/reactorctl", action]
    if (action !== "status") args.push(value, "--generation", snapshot.generation)
    task.command = args
    task.running = true
  }
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }
  FileView {
    id: stateFile
    path: Quickshell.env("XDG_RUNTIME_DIR") + "/omarchy-reactor-ai-router/status.json"
    watchChanges: true
    preload: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: root.snapshot = State.decode(text())
    onLoadFailed: root.snapshot = null
  }
  Process {
    id: task
    property string secret: ""
    onStarted: {
      if (stdinEnabled) {
        write(secret)
        secret = ""
        stdinEnabled = false
      }
    }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        const s = State.decode(text)
        if (s) root.snapshot = s
      }
    }
    onExited: function(code) {
      secret = ""
      stdinEnabled = false
      if (code === 0 && command[1] === "network-copy") {
        root.copied = "network"
        copiedTimer.restart()
      }
      if (code === 0 && (command[1].startsWith("source-") || command[1] === "disconnect")) root.sourceChanged()
      if (code === 0 && command[1] === "select") root.section = ""
      if (code !== 0) {
        root.failed = true
        if (command[1] === "status") root.snapshot = null
      }
    }
  }
  Timer {
    running: root.opened
    interval: 4000
    repeat: true
    onTriggered: if (!root.editing && root.section !== "sources" && !root.failed) root.request("status","")
  }
  FontMetrics {
    id: nameMetrics
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
  }
  PanelWindow {
    id: popup
    WlrLayershell.namespace: "omarchy-reactor-settings"
    visible: root.opened
    anchors { top: true; bottom: true; left: true; right: true }
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive
    color: Qt.rgba(0, 0, 0, 0.26)
    onVisibleChanged: if (visible) view.forceActiveFocus()
    onClosed: root.dismiss()
    readonly property real inset: Style.spacing.popupPadding
    // Reserve 25 characters for model names, independently of active filters.
    readonly property real fixedColumns: State.features().length * Style.space(26)
      + Style.space(18) + Style.space(54) + Style.space(66) + Style.space(8) + Style.space(94)
    readonly property real preferredWidth: Math.max(Style.space(512), fixedColumns + Style.space(16) + nameMetrics.advanceWidth("0".repeat(25)))
    MouseArea {
      anchors.fill: parent
      onClicked: root.dismiss()
    }
    Rectangle {
      anchors.centerIn: parent
      width: Math.max(0, Math.min(popup.width - 2 * popup.inset, popup.preferredWidth + 2 * popup.inset))
      height: view.implicitHeight + 2 * popup.inset
      radius: Style.cornerRadius
      color: Commons.Color.popups.background
      border.color: Commons.Color.popups.border
      border.width: Math.max(1, Style.space(2))
      MouseArea { anchors.fill: parent }
      ReactorView {
        id: view
        anchors.fill: parent
        anchors.margins: popup.inset
        host: root
        focus: true
        availableHeight: Math.max(0, Math.min(popup.height - 4 * popup.inset, Style.space(738)))
      }
    }
  }
}
