import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "State.js" as State

ColumnLayout {
  id: hub
  required property var tr
  required property string query
  required property var local
  required property bool pending
  signal resetSelection()
  signal clearQuery()
  property var results: null
  property int page: 0
  property bool more: false
  property string error: ""
  property int skipped: 0
  readonly property bool loading: request.running
  readonly property bool online: results !== null
  readonly property bool customSearch: task.value !== "" || ability.value !== "" || order.value !== "downloads"
  readonly property var choices: online ? State.onDisk(results,local) :
    customSearch || loading || !!error ? [] : local.filter(r => r.weight)
  readonly property var rows: State.weightRows(choices,quant.value,low.text,high.text)
  readonly property var quants: Array.from(new Set(["Q2_K","Q3_K_M","Q4_K_M","Q5_K_M","Q6_K","Q8_0","F16","BF16",quant.value]
    .concat(choices.map(r => State.quantization(r.model))).filter(q => q))).sort()
  readonly property bool dirty: online || !!query || customSearch || !!error ||
    !!quant.value || !!low.text || !!high.text
  readonly property real gap: Style.space(8)
  readonly property real fieldHeight: Math.max(Style.spacing.controlHeight,Style.space(32))
  readonly property real columnWidth: Math.floor((width - 2*gap)/3)
  spacing: gap

  function invalidate() {
    request.discard = true
    results = null
    error = ""
    skipped = 0
    more = false
    page = 0
    resetSelection()
  }
  function reset() {
    invalidate()
    task.value = ""
    ability.value = ""
    order.value = "downloads"
    quant.value = ""
    low.clear()
    high.clear()
    clearQuery()
  }
  function search(next = false) {
    if (loading || pending) return
    if (!next) invalidate()
    error = ""
    request.discard = false
    request.command = [Quickshell.env("HOME") + "/.local/bin/reactorctl","source-hub",
      JSON.stringify({query:State.searchPhrase(query),task:task.value,capability:ability.value,sort:order.value,page:page})]
    request.running = true
  }
  function receive(text) {
    if (request.discard) return
    const data = State.hubResult(text)
    if (!data || data.error) { error = data ? data.error : "hub_error"; return }
    const seen = new Set((results || []).map(r => r.id))
    results = (results || []).concat(data.offers.filter(r => !seen.has(r.id)))
    more = data.more
    skipped += data.skipped
    page++
  }
  Process {
    id: request
    property bool discard: false
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: hub.receive(text)
    }
    onExited: function(code) { if (code && !discard) hub.error = "hub_error" }
  }
  component Choice: Dropdown {
    Layout.minimumWidth: 0
    Layout.fillWidth: true
    rowHeight: hub.fieldHeight
    showLabel: false
    enabled: !hub.loading
    Accessible.name: label + " · " + currentLabel()
  }
  component SizeField: TextField {
    required property string bound
    leftPadding: prefix.implicitWidth + Style.spacing.controlPaddingX + Style.space(8)
    Layout.minimumWidth: 0
    Layout.fillWidth: true
    Layout.preferredHeight: hub.fieldHeight
    trailingPadding: unit.implicitWidth + Style.space(6)
    maximumLength: 6
    validator: RegularExpressionValidator { regularExpression: /[0-9]{0,4}([.,][0-9]{0,2})?/ }
    Accessible.name: bound + " GiB"
    onTextChanged: hub.resetSelection()
    Text {
      id: prefix
      anchors.verticalCenter: parent.verticalCenter
      anchors.left: parent.left
      anchors.leftMargin: Style.spacing.controlPaddingX
      text: parent.bound
      font.family: Style.font.family
      font.pixelSize: Style.font.body
      color: Commons.Color.popups.text
      opacity: 0.8
    }
    Text {
      id: unit
      anchors.verticalCenter: parent.verticalCenter
      anchors.right: parent.right
      anchors.rightMargin: Style.spacing.controlPaddingX
      text: "GiB"
      font.family: Style.font.family
      font.pixelSize: Style.font.caption
      color: Commons.Color.popups.text
      opacity: 0.65
    }
  }
  GridLayout {
    Layout.fillWidth: true
    columns: width < Style.space(460) ? 2 : 3
    uniformCellWidths: true
    uniformCellHeights: true
    columnSpacing: hub.gap
    rowSpacing: hub.gap
    Choice {
      id: task
      label: hub.tr.t("hfTask")
      options: ["","text-generation","conversational","code","math","translation"].map(t => ({value:t,label:hub.tr.t(t ? "hf-"+t : "hfTask")}))
      onChanged: v => { value = v; hub.invalidate() }
    }
    Choice {
      id: ability
      label: hub.tr.t("hfAbility")
      options: ["","image-text-to-text","reasoning","tool-calling","multimodal","abliterated"].map(t => ({value:t,label:hub.tr.t(t ? "hf-"+t : "hfAbility")}))
      onChanged: v => { value = v; hub.invalidate() }
    }
    Choice {
      id: order
      label: hub.tr.t("hfOrder")
      value: "downloads"
      options: ["downloads","likes","trendingScore","lastModified"].map(t => ({value:t,label:hub.tr.t("hf-"+t)}))
      onChanged: v => { value = v; hub.invalidate() }
    }
    Choice {
      id: quant
      label: hub.tr.t("hfQuant")
      options: [{value:"",label:hub.tr.t("hfQuant")}].concat(hub.quants.map(q => ({value:q,label:q})))
      onChanged: v => { value = v; hub.resetSelection() }
    }
    SizeField { id: low; bound: hub.tr.t("hfMin"); placeholderText: "0" }
    SizeField { id: high; bound: hub.tr.t("hfMax"); placeholderText: "∞" }
  }
  Text {
    Layout.fillWidth: true
    visible: !!hub.error || hub.skipped > 0
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    text: hub.error ? hub.tr.t(hub.error) : hub.tr.t("hfSkipped").arg(hub.skipped)
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    color: Commons.Color.warning
  }
}
