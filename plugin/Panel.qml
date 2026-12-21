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
  property string accessWarning: ""
  property string latestRevision: ""
  // Unlike accessEpoch, this also advances on routine status updates.
  property int snapshotSerial: 0
  property int lastLoss: 0
  function loseSnapshot() {
    // Keep the revision floor and invalidate CLI work started before this loss.
    lastLoss = ++snapshotSerial
    snapshot = null
  }
  function acceptSnapshot(text, job = null) {
    if (job && job.startSerial < lastLoss) return
    const next = State.decode(text)
    if (!next) {
      if (!job) loseSnapshot()
      return
    }
    // A legacy response has no ordering evidence after another update.
    if (job && !next.snapshotRevision && job.startSerial !== snapshotSerial) return
    // A pre-profile service has no revision. It can revoke access, never lower the floor.
    if (next.accessProfile === "unconfirmed") {
      if (next.snapshotRevision && !State.newerRevision(next.snapshotRevision,latestRevision)) return
      latestRevision = next.snapshotRevision || latestRevision
      accessWarning = next.networkReportedActive ? "legacyNetworkActive" : "accessUnconfirmed"
      loseSnapshot()
      return
    }
    if (!State.newerRevision(next.snapshotRevision,latestRevision)) return
    latestRevision = next.snapshotRevision || ""
    ++snapshotSerial
    // A task started before a profile switch must not restore its old authority,
    // even with a higher revision or after a network → local → network round trip.
    if (!connected || snapshot.accessProfile !== next.accessProfile) lastLoss = snapshotSerial
    if (!connected) failed = false
    accessWarning = ""
    snapshot = next
  }
  property bool failed: false
  property string section: ""
  readonly property bool pending: task.running
  readonly property bool usingJev: connected && snapshot.jev !== "missing" && snapshot.jevEnabled === true
  property bool editing: false
  readonly property bool saving: writer.running
  readonly property string endpoint: State.endpoint(snapshot)
  property string copied: ""
  readonly property string accessKey: snapshot ? JSON.stringify([snapshot.accessProfile,snapshot.generation,snapshot.port,snapshot.network]) : ""
  property int accessEpoch: 0
  onAccessKeyChanged: {
    ++accessEpoch
    copied = ""
    copiedTimer.stop()
    clipboard.pending = ""
    clipboard.address = ""
    clipboard.kind = ""
    if (clipboard.running) clipboard.running = false
    if (task.running && task.command[1].startsWith("network-") && !State.networkProfile(snapshot))
      task.running = false
  }
  signal sourceChanged()
  signal policyResult(bool ok)
  function clipboardCurrent() {
    return connected && clipboard.epoch === accessEpoch &&
      (clipboard.kind === "curl" ? State.curlTargets(snapshot).some(row => row.value === clipboard.address) :
       State.activeEndpoint(snapshot,clipboard.address))
  }
  function copyValue(kind, value = "", address = "") {
    if (!connected || pending || clipboard.running) return
    if (kind === "endpoint") {
      address = value || endpoint
      if (!State.activeEndpoint(snapshot,address)) return
    } else if (kind !== "curl" || typeof value !== "string" ||
               !State.curlTargets(snapshot).some(row => row.value === address) ||
               !["/models","/chat/completions"].some(path => value.endsWith(State.shellArg(address + path)))) return
    clipboard.epoch = accessEpoch
    clipboard.address = address
    clipboard.kind = kind === "endpoint" ? address : kind
    clipboard.pending = kind === "endpoint" ? address : value
    clipboard.command = ["/usr/bin/wl-copy", "--type", "text/plain"]
    clipboard.stdinEnabled = true
    clipboard.running = true
  }
  function savePolicy(data) {
    if (!connected || writer.running) return false
    failed = false
    writer.startSerial = snapshotSerial
    writer.pending = JSON.stringify(data)
    writer.command = [Quickshell.env("HOME") + "/.local/bin/reactorctl", "policy", "--generation", snapshot.generation]
    writer.stdinEnabled = true
    writer.running = true
    return true
  }
  Process {
    id: clipboard
    property string kind: ""
    property string address: ""
    property int epoch: -1
    property string pending: ""
    onStarted: {
      if (root.clipboardCurrent()) write(pending)
      pending = ""
      stdinEnabled = false
    }
    onExited: function(code) {
      if (!root.clipboardCurrent()) return
      if (code === 0) { root.copied = kind; copiedTimer.restart() }
      else root.failed = true
    }
  }
  Timer { id: copiedTimer; interval: 1400; onTriggered: root.copied = "" }
  Process {
    id: writer
    property int startSerial: -1
    property string pending: ""
    onStarted: { write(pending); pending = ""; stdinEnabled = false }
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: root.acceptSnapshot(text,writer)
    }
    onExited: function(code) {
      if (startSerial === root.snapshotSerial) root.failed = code !== 0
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
    task.startSerial = snapshotSerial
    task.command = [Quickshell.env("HOME") + "/.local/bin/reactorctl", "jev-key", "--generation", snapshot.generation]
    task.secret = value
    task.stdinEnabled = true
    task.running = true
    return true
  }
  function request(action, value) {
    if (task.running || (action !== "status" && !connected)) return
    if (typeof action !== "string") return
    if (action.startsWith("network-")) {
      if (!State.networkProfile(snapshot)) return
      if ((action === "network-copy" || action === "network-rotate") &&
          (!snapshot.network || !snapshot.network.active || !endpoint)) return
    }
    failed = false
    var args = [Quickshell.env("HOME") + "/.local/bin/reactorctl", action]
    if (action !== "status") args.push(value, "--generation", snapshot.generation)
    task.startSerial = snapshotSerial
    task.epoch = accessEpoch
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
    onLoaded: root.acceptSnapshot(text())
    onLoadFailed: root.loseSnapshot()
  }
  Process {
    id: task
    property int startSerial: -1
    property int epoch: -1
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
      onStreamFinished: root.acceptSnapshot(text,task)
    }
    onExited: function(code) {
      secret = ""
      stdinEnabled = false
      if (code === 0 && command[1] === "network-copy" && State.networkProfile(root.snapshot) && epoch === root.accessEpoch) {
        root.copied = "network"
        copiedTimer.restart()
      }
      if (code === 0 && (command[1].startsWith("source-") || command[1] === "disconnect")) root.sourceChanged()
      if (code === 0 && command[1] === "select") root.section = ""
      if (code !== 0 && startSerial === root.snapshotSerial) {
        root.failed = true
        if (command[1] === "status") root.loseSnapshot()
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
    readonly property real preferredWidth: Math.max(Style.space(512), fixedColumns + Style.space(16)
      + Style.space(4) + 2 * view.cardPadding + Math.ceil(nameMetrics.advanceWidth("0".repeat(25))))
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
