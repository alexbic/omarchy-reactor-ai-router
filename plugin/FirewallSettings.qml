import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import "State.js" as State

ColumnLayout {
  id: settings
  required property var host
  required property var row
  readonly property var tr: host.tr
  readonly property string target: {
    if (!host.connected || !host.opened || !row || !State.ipv4(row.ip)) return ""
    const s = host.snapshot
    if (!State.networkProfile(s) || typeof s.generation !== "string" || !/^[0-9a-f]{16}$/.test(s.generation)) return ""
    if (!State.activeVpns(s.network).some(v => v.name === row.name && v.ip === row.ip &&
        v.kind === row.kind && v.url === row.url)) return ""
    return JSON.stringify([s.generation, row.name, row.ip, row.kind, row.url])
  }
  visible: !!target
  readonly property string activeKey: visible ? target : ""
  property var job: null
  property var rule: null
  property bool confirming: false
  readonly property bool configured: rule?.state === "configured"
  readonly property bool actionable: !!activeKey && !job && !host.pending && (configured || rule?.state === "missing")
  readonly property string statusKey: {
    switch (rule?.state) {
      case "configured": return "ufwConfigured"
      case "missing": return "ufwMissing"
      case "conflict": return "ufwConflict"
      case "unavailable": return "ufwUnavailable"
      case "cancelled": return "ufwCancelled"
      case "failed": return "ufwFailed"
      default: return "ufwChecking"
    }
  }
  spacing: Style.space(4)

  onActiveKeyChanged: {
    confirming = false
    rule = null
    // A close/reopen may have the same key. Never recycle a request across it.
    if (job) {
      job.stale = true
      if (job.command[1] === "firewall-info") job.running = false
    } else if (activeKey) Qt.callLater(refresh)
  }
  function validSubnet(subnet) {
    if (typeof subnet !== "string" || subnet.length > 18) return false
    const parts = subnet.split("/")
    if (parts.length !== 2 || !State.ipv4(parts[0]) || !/^([1-9]|[12]\d|3[01])$/.test(parts[1])) return false
    const number = ip => ip.split(".").reduce((n, octet) => n * 256 + Number(octet), 0)
    const size = Math.pow(2, 32 - Number(parts[1]))
    return number(parts[0]) === Math.floor(number(row.ip) / size) * size
  }
  function decode(text, code, status) {
    const failed = {state:"failed"}
    if (status !== 0 || !text || text.length > 1024) return failed
    try {
      const data = JSON.parse(text)
      if (!data || Object.keys(data).length !== 3) return failed
      if (data.state === "unavailable" && data.subnet === "" && data.port === 0) return data
      if (data.port !== host.snapshot.network.port || !validSubnet(data.subnet)) return failed
      if (["conflict", "unavailable", "failed", "cancelled"].includes(data.state)) return data
      return code === 0 && ["missing", "configured"].includes(data.state) ? data : failed
    } catch (e) { return failed }
  }
  function refresh() { run(false) }
  function run(change) {
    if (!activeKey || job) return
    if (change && (!confirming || !actionable)) return
    const verb = change ? (configured ? "firewall-remove" : "firewall-allow") : "firewall-info"
    const args = [Quickshell.env("HOME") + "/.local/bin/reactorctl", verb,
      "vpn:" + row.name + ":" + row.ip, "--generation", host.snapshot.generation]
    if (change) args.push("--subnet", rule.subnet, "--port", String(rule.port))
    confirming = false
    rule = null
    job = request.createObject(settings, {command: args})
    if (job) job.running = true
    else rule = {state:"failed"}
  }
  Component {
    id: request
    Process {
      id: task
      property bool stale: false
      stdout: StdioCollector { id: output; waitForEnd: true }
      // FailedToStart may clear running without emitting exited. Give a normal
      // exit its chance to supply the exit code before falling back to failure.
      onRunningChanged: if (!running) Qt.callLater(failedStart)
      function failedStart() { if (!running) finish(-1, -1) }
      onExited: (code, status) => finish(code, status)
      function finish(code, status) {
        if (settings.job !== task) return
        settings.job = null
        task.destroy()
        if (!settings.activeKey) return
        if (stale) { Qt.callLater(settings.refresh); return }
        const result = settings.decode(output.text, code, status)
        if (command[1] !== "firewall-info" && ["configured", "missing"].includes(result.state)) settings.refresh()
        else settings.rule = result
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
  RowLayout {
    visible: !settings.confirming
    Layout.fillWidth: true
    spacing: Style.space(6)
    Caption {
      text: settings.tr.t("ufwTitle") + "  ·  " + settings.tr.t(settings.statusKey)
    }
    ReactorButton {
      objectName: "ufwAction"
      visible: settings.actionable
      text: settings.tr.t(settings.configured ? "ufwRemove" : "ufwAllow")
      onClicked: if (settings.actionable) settings.confirming = true
    }
    ReactorButton {
      objectName: "ufwRefresh"
      enabled: !!settings.activeKey && !settings.job
      text: "󰑐"
      tooltipText: settings.tr.t("ufwRefresh")
      Accessible.name: tooltipText
      onClicked: settings.refresh()
    }
  }
  Caption {
    visible: settings.confirming
    text: settings.confirming && settings.rule && settings.row ?
          settings.tr.t(settings.configured ? "ufwConfirmRemove" : "ufwConfirmAllow")
            .arg(settings.rule.subnet).arg(settings.row.name).arg(settings.row.ip + ":" + settings.rule.port) : ""
  }
  RowLayout {
    visible: settings.confirming
    Layout.alignment: Qt.AlignRight
    spacing: Style.space(6)
    ReactorButton {
      objectName: "ufwCancel"
      text: settings.tr.t("ufwCancel")
      onClicked: settings.confirming = false
    }
    ReactorButton {
      objectName: "ufwConfirm"
      enabled: settings.actionable && settings.confirming
      text: settings.tr.t("ufwConfirm")
      onClicked: settings.run(true)
    }
  }
}
