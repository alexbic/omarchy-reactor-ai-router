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
  property bool checkedBoth: false
  property bool needsCheck: false
  property var confirmation: null
  readonly property bool ready: !!activeKey && !job && !host.pending && !!rule?.subnet
  readonly property var checkAction: ({verb: "firewall-check", prompt: "ufwConfirmCheck"})
  readonly property var action: {
    if (needsCheck) return null
    switch (rule?.state) {
      case "configured": return {verb: "firewall-remove", label: "ufwRemove", prompt: "ufwConfirmRemove"}
      case "missing": return {verb: "firewall-allow", label: "ufwAllow", prompt: "ufwConfirmAllow"}
      case "live-only": return {verb: "firewall-reconcile-allow", label: "ufwFinishAllow", prompt: "ufwConfirmFinishAllow"}
      case "saved-only": return {verb: "firewall-reconcile-remove", label: "ufwFinishRemove", prompt: "ufwConfirmFinishRemove"}
      default: return null
    }
  }
  readonly property string statusKey: {
    if (job) return ["firewall-info", "firewall-check"].includes(job.command[1]) ? "ufwChecking" : "ufwApplying"
    switch (rule?.state) {
      case "configured": return checkedBoth ? "ufwCheckedPresent" : "ufwConfigured"
      case "missing": return checkedBoth ? "ufwCheckedAbsent" : "ufwMissing"
      case "live-only": return "ufwLiveOnly"
      case "saved-only": return "ufwSavedOnly"
      case "both-present": return "ufwBothPresent"
      case "both-absent": return "ufwBothAbsent"
      case "uncertain": return "ufwUncertain"
      case "conflict": return "ufwConflict"
      case "unavailable": return "ufwUnavailable"
      case "cancelled": return "ufwCancelled"
      case "failed": return "ufwFailed"
      default: return "ufwChecking"
    }
  }
  spacing: Style.space(4)

  onReadyChanged: if (!ready) confirmation = null
  onActiveKeyChanged: {
    confirmation = null
    rule = null
    needsCheck = false
    // A close/reopen may have the same key. Never recycle a request across it.
    if (job) {
      job.stale = true
      if (job.command[1] === "firewall-info") job.running = false
    } else if (activeKey) Qt.callLater(initialRead)
  }
  // NetworkSettings unloads this view on disconnect or close. Keep only a
  // denial flag per target on the panel, never a scope, result or permission.
  Component {
    id: guard
    Item { visible: false; objectName: "reactorUfwGuard"; property var targets: [] }
  }
  function requireCheck(required) {
    let flags = Array.from(host.children).find(child => child.objectName === "reactorUfwGuard")
    if (!flags && required) flags = guard.createObject(host)
    if (!flags) return false
    const index = flags.targets.indexOf(activeKey)
    if (required && index < 0) flags.targets.push(activeKey)
    if (required === false && index >= 0) flags.targets.splice(index, 1)
    return flags.targets.includes(activeKey)
  }
  function validSubnet(subnet) {
    if (typeof subnet !== "string" || subnet.length > 18) return false
    const parts = subnet.split("/")
    if (parts.length !== 2 || !State.ipv4(parts[0]) || !/^([1-9]|[12]\d|3[01])$/.test(parts[1])) return false
    const number = ip => ip.split(".").reduce((n, octet) => n * 256 + Number(octet), 0)
    const size = Math.pow(2, 32 - Number(parts[1]))
    return number(parts[0]) === Math.floor(number(row.ip) / size) * size
  }
  function decode(text, code, status, verb) {
    const info = verb === "firewall-info"
    // A lost reply cannot tell us whether a change took effect. Retain only
    // the original, confirmed scope for a separate, read-only check.
    const failed = info ? {state:"failed"} : {state:"uncertain", subnet:rule.subnet, port:rule.port}
    if (status !== 0 || !text || text.length > 1024) return failed
    try {
      const data = JSON.parse(text)
      // The three scalar fields (including IPv4 CIDR) cannot contain a colon.
      // Count separators too: JSON.parse silently collapses duplicate keys.
      if (!data || Object.keys(data).length !== 3 || text.split(":").length !== 4) return failed
      if (code !== 0 && data.state === "unavailable" && data.subnet === "" && data.port === 0)
        return info ? data : {state:"unavailable", subnet:rule.subnet, port:rule.port}
      if (data.port !== host.snapshot.network.port || !validSubnet(data.subnet)) return failed
      if (!info && data.subnet !== rule.subnet) return failed
      if (code === 0) {
        if (!["missing", "configured"].includes(data.state)) return failed
        if (info || verb === "firewall-check") return data
        const expected = verb.endsWith("-allow") ? "configured" : "missing"
        return data.state === expected ? data : failed
      }
      if (["conflict", "unavailable", "failed", "cancelled"].includes(data.state)) return data
      if (!info && ["live-only", "saved-only", "both-present", "both-absent", "uncertain"].includes(data.state)) return data
      return failed
    } catch (e) { return failed }
  }
  function initialRead() { if (!rule) refresh() }
  function refresh() { if (!confirmation) run("firewall-info") }
  function choose(option) {
    if (ready && !confirmation && option) confirmation = option
  }
  function run(verb) {
    if (!activeKey || job) return
    if (verb !== "firewall-info" && (!ready || !confirmation || confirmation.verb !== verb ||
        (confirmation !== action && confirmation !== checkAction))) return
    const args = [Quickshell.env("HOME") + "/.local/bin/reactorctl", verb,
      "vpn:" + row.name + ":" + row.ip, "--generation", host.snapshot.generation]
    if (verb !== "firewall-info") {
      args.push("--subnet", rule.subnet, "--port", String(rule.port))
      if (verb !== "firewall-check") requireCheck(true)
    }
    confirmation = null
    job = request.createObject(settings, {command: args})
    if (job) job.running = true
    else rule = decode("", -1, -1, verb)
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
        if (stale) { Qt.callLater(settings.initialRead); return }
        const result = settings.decode(output.text, code, status, command[1])
        const info = command[1] === "firewall-info"
        const success = ["configured", "missing"].includes(result.state)
        if (!info) settings.requireCheck(!success)
        settings.needsCheck = info && success && settings.requireCheck()
        settings.checkedBoth = !info && success
        if (success && ["firewall-allow", "firewall-remove"].includes(command[1])) settings.refresh()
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
    visible: !settings.confirmation
    Layout.fillWidth: true
    spacing: Style.space(6)
    Caption {
      text: settings.tr.t("ufwTitle") + "  ·  " + settings.tr.t(settings.statusKey)
            + (settings.needsCheck && !settings.job ? " " + settings.tr.t("ufwUncertain") : "")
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
  GridLayout {
    visible: !settings.confirmation && settings.ready
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    columnSpacing: Style.space(6)
    rowSpacing: Style.space(4)
    columns: primary.implicitWidth + inspect.implicitWidth + columnSpacing <= width ? 2 : 1
    ReactorButton {
      id: primary
      objectName: "ufwAction"
      visible: !!settings.action
      text: settings.action ? settings.tr.t(settings.action.label) : ""
      onClicked: settings.choose(settings.action)
    }
    ReactorButton {
      id: inspect
      objectName: "ufwCheck"
      text: settings.tr.t("ufwCheck")
      onClicked: settings.choose(settings.checkAction)
    }
  }
  Caption {
    visible: !!settings.confirmation
    text: settings.confirmation && settings.rule && settings.row ?
          settings.tr.t(settings.confirmation.prompt)
            .arg(settings.rule.subnet).arg(settings.row.name).arg(settings.row.ip + ":" + settings.rule.port) : ""
  }
  RowLayout {
    visible: !!settings.confirmation
    Layout.alignment: Qt.AlignRight
    spacing: Style.space(6)
    ReactorButton {
      objectName: "ufwCancel"
      text: settings.tr.t("ufwCancel")
      onClicked: settings.confirmation = null
    }
    ReactorButton {
      objectName: "ufwConfirm"
      enabled: settings.ready && !!settings.confirmation
      text: settings.tr.t("ufwConfirm")
      onClicked: if (settings.confirmation) settings.run(settings.confirmation.verb)
    }
  }
}
