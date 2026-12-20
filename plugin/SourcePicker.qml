import QtQuick
import QtQuick.Layouts
import Qt.labs.folderlistmodel
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "State.js" as State

ColumnLayout {
  id: picker
  required property var host
  required property real availableHeight
  readonly property var tr: host.tr
  property var offers: []
  property var collapsed: []
  readonly property var diskMatches: weights ? State.localMatches(offers,modelQuery.text) : []
  readonly property var groups: State.offerGroups(weights ? hub.rows : offers,external,weights && hub.online ? "" : modelQuery.text,onlyHere ? currentDir : "",library,weights)
  property bool external: false
  property bool weights: false
  property var checks: []
  readonly property var filtered: groups.reduce((rows,g) => rows.concat(g.items),[])
  readonly property var selection: filtered.filter(r => checks.includes(r.id))
  readonly property bool selecting: visible && !folders && !confirm && selection.length > 0
  readonly property var transfer: host.snapshot && host.snapshot.download || ({})
  readonly property bool running: transfer.state === "running"
  onRunningChanged: if (!running && visible && !scan.running) reload()
  readonly property bool working: running && weights
  readonly property int weightCount: offers.filter(r => r.weight).length
  property bool folders: false
  property bool browsing: false
  property bool onlyHere: false
  readonly property string home: Quickshell.env("HOME")
  readonly property string defaultDir: home + "/.models"
  readonly property string currentDir: library ? library.workdir : defaultDir
  property var library: null
  property bool failed: false
  property var confirm: null
  readonly property int clouds: offers.filter(r => r.external).length
  readonly property int resumable: offers.filter(r => r.external && r.paused && !r.unavailable && !r.changed).length
  readonly property bool hasActive: offers.some(r => r.external && r.added)
  readonly property bool showCloudActions: visible && !folders && !confirm && !selecting && external
  readonly property bool busy: scan.running || host.pending
  spacing: Style.space(9)

  function reload() {
    if (scan.running) return
    confirm = null
    checks = []
    failed = false
    scan.running = true
  }
  onVisibleChanged: if (visible) {
    tab(false)
    reload()
  }
  function openFolders() {
    confirm = null
    checks = []
    folderField.text = currentDir
    folders = true
  }
  function tab(cloud, open = false) {
    hub.reset()
    weights = open
    checks = []
    collapsed = []
    onlyHere = false
    browsing = false
    folders = false
    confirm = null
    external = cloud
    modelQuery.clear()
    optionsList.positionViewAtBeginning()
  }
  function goBack() {
    if (confirm) confirm = null
    else if (checks.length) checks = []
    else if (browsing) {
      browsing = false
      folderField.text = currentDir
    } else if (folders) {
      folders = false
    } else if (weights && hub.dirty) {
      hub.reset()
    } else if (onlyHere) {
      onlyHere = false
      openFolders()
    } else return false
    return true
  }
  function countFor(op) { return selection.filter(r => State.canManage(r,op)).length }
  function manage(op, rows) {
    const items = rows.filter(r => State.canManage(r,op))
    if (busy || !items.length || items.length > 64) return
    const batch = State.batch(op,items)
    const needsReview = op === "delete" || op === "download" ||
        (op === "enable" && items.some(r => r.external && (!r.paused || r.changed) ||
          r.path && !r.attached)) || items.length > 1
    if (!needsReview) { submit(batch); return }
    confirm = {op,items,batch}
  }
  function submit(batch) {
    confirm = null
    checks = []
    host.request("source-batch",JSON.stringify(batch))
  }
  readonly property bool blocked: !!host.snapshot && host.snapshot.active.length > 0 && !external && !weights
  readonly property bool conflict: !!confirm && confirm.op === "download" &&
    new Set(confirm.items.map(r => r.model)).size !== confirm.items.length
  readonly property bool canApply: !!confirm && !busy && !blocked && !working && !conflict
  readonly property string confirmLabel: !confirm ? "" : tr.t(confirm.op === "delete" ? "detach" :
      confirm.op === "download" ? "downloadWeights" : confirm.op === "enable" ? "enableModel" : "disableModel") +
      "  ·  " + confirm.items.length
  Connections {
    target: picker.host
    function onSourceChanged() { if (picker.visible) picker.reload() }
  }
  Process {
    id: scan
    command: [Quickshell.env("HOME") + "/.local/bin/reactorctl","source-list"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        const rows = State.offers(text)
        picker.library = State.storage(text)
        folderField.text = picker.currentDir
        picker.browsing = false
        picker.failed = rows === null
        picker.offers = (rows || []).filter(r => !r.install)
      }
    }
    onExited: function(code) { if (code !== 0) picker.failed = true }
  }
  component Caption: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    wrapMode: Text.Wrap
    Layout.fillWidth: true
  }
  TextMetrics {
    id: dateMetrics
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    text: "8888-88-88"
  }
  TextMetrics {
    id: sizeMetrics
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    text: "8888.8 GiB"
  }
  component Action: ReactorButton {
    enabled: !picker.busy
  }
  component Tick: Item {
    id: tick
    required property var rows
    required property string label
    readonly property var choices: rows.filter(State.selectable)
    readonly property int marked: choices.filter(r => picker.checks.includes(r.id)).length
    readonly property bool full: marked > 0 && marked === choices.length
    implicitHeight: Style.space(28)
    implicitWidth: Style.space(28)
    enabled: choices.length > 0 && !picker.busy && !picker.working
    opacity: enabled ? 1 : 0.3
    activeFocusOnTab: enabled
    function toggle() { if (enabled) picker.checks = State.toggleRows(picker.checks,rows) }
    Accessible.role: Accessible.CheckBox
    Accessible.name: label
    Accessible.checked: full
    Accessible.onPressAction: toggle()
    Keys.onSpacePressed: toggle()
    Rectangle {
      anchors.centerIn: parent
      width: Style.space(15)
      height: width
      radius: Style.space(2)
      border.color: tick.activeFocus || hover.containsMouse || tick.marked ? Commons.Color.accent : Qt.alpha(Commons.Color.popups.text,0.55)
      color: tick.marked || hover.containsMouse ? Qt.alpha(Commons.Color.accent,0.2) : "transparent"
      Text {
        anchors.centerIn: parent
        font.pixelSize: Style.font.caption
        font.bold: true
        color: Commons.Color.accent
        text: tick.full ? "✓" : tick.marked ? "−" : ""
      }
    }
    MouseArea {
      id: hover
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: tick.toggle()
    }
  }
  component FilterAction: Action {
    Layout.minimumWidth: 0
    Layout.preferredWidth: hub.columnWidth
    Layout.preferredHeight: hub.fieldHeight
    opacity: enabled ? 1 : 0.5
  }
  RowLayout {
    visible: !picker.folders && !picker.confirm
    Layout.fillWidth: true
    spacing: hub.gap
    uniformCellSizes: true
    FilterAction {
      Layout.fillWidth: true
      text: picker.tr.t("localModels") + "  ·  " + (picker.offers.length-picker.clouds-picker.weightCount)
      selected: !picker.external && !picker.weights
      onClicked: picker.tab(false)
    }
    FilterAction {
      Layout.fillWidth: true
      text: picker.tr.t("cloudModels") + "  ·  " + picker.clouds
      selected: picker.external
      onClicked: picker.tab(true)
    }
    FilterAction {
      Layout.fillWidth: true
      visible: !!picker.host.snapshot && picker.host.snapshot.loader === "native"
      text: picker.tr.t("openWeights") + "  ·  " + (picker.weights ? picker.filtered.length : picker.weightCount)
      selected: picker.weights
      onClicked: picker.tab(false,true)
    }
  }
  Caption {
    visible: !picker.confirm && (!picker.weights || picker.folders)
    text: picker.folders ? picker.tr.t("folderHint") : picker.external ? picker.tr.t("cloudSourceHint") :
      picker.onlyHere ? picker.currentDir : picker.tr.t("localSourceHint").arg(picker.currentDir)
    opacity: 0.85
  }
  RowLayout {
    visible: picker.weights && !picker.folders && !picker.confirm
    Layout.fillWidth: true
    spacing: hub.gap
    Caption {
      Layout.fillWidth: false
      text: picker.tr.t(hub.online ? "hfResults" : "weightHint")
      font.bold: true
    }
    ReactorButton {
      visible: picker.diskMatches.length > 0
      text: picker.tr.t("hfLocalMatches").arg(picker.diskMatches.length) + "  ›"
      tooltipText: picker.tr.t("hfLocalHint")
      enabled: !picker.busy
      onClicked: {
        const query = modelQuery.text
        picker.tab(false)
        modelQuery.text = query
      }
    }
    Caption {
      Layout.minimumWidth: 0
      text: "󰉋  " + (picker.currentDir.startsWith(picker.home + "/") ? "~" + picker.currentDir.slice(picker.home.length) : picker.currentDir)
      maximumLineCount: 1
      elide: Text.ElideMiddle
      horizontalAlignment: Text.AlignRight
      opacity: 0.75
    }
  }
  RowLayout {
    visible: picker.folders
    Layout.fillWidth: true
    TextField {
      id: folderField
      Layout.minimumWidth: 0
      Layout.fillWidth: true
      maximumLength: 1024
      placeholderText: picker.tr.t("folderPath")
    }
    Action {
      visible: !picker.browsing
      text: picker.tr.t("browse")
      onClicked: {
        folderField.text = picker.home
        picker.browsing = true
      }
    }
    Action {
      text: picker.tr.t("applyFolder")
      enabled: !picker.busy && !picker.running && !!picker.library && folderField.text !== picker.currentDir && folderField.text !== picker.home && folderField.text !== "/" &&
        (folderField.text.startsWith("/") || folderField.text.startsWith("~/"))
      onClicked: picker.host.request("source-folder",folderField.text)
    }
  }
  RowLayout {
    visible: picker.folders && !picker.browsing
    Layout.fillWidth: true
    Action {
      Layout.fillWidth: true
      text: picker.tr.t("onlyHere")
      onClicked: { picker.tab(false); picker.onlyHere = true }
    }
    Action {
      text: picker.tr.t("useDefault")
      enabled: !picker.busy && !picker.running && picker.currentDir !== picker.defaultDir
      onClicked: picker.host.request("source-folder",picker.defaultDir)
    }
  }
  Loader {
    Layout.fillWidth: true
    active: picker.folders && picker.browsing
    visible: active
    sourceComponent: ColumnLayout {
      Action {
        text: "↑  " + picker.tr.t("parentFolder")
        enabled: folderField.text !== "/"
        onClicked: folderField.text = folderField.text.slice(0,folderField.text.lastIndexOf("/")) || "/"
      }
      ListView {
        id: browser
        Layout.fillWidth: true
        Layout.preferredHeight: Math.min(Style.space(308),Math.max(Style.space(80),picker.availableHeight-Style.space(320)))
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        LeftScrollBar { list: browser }
        model: FolderListModel {
          folder: "file://" + (folderField.text.startsWith("/") ? folderField.text : picker.home).split("/").map(part => encodeURIComponent(part)).join("/")
          showFiles: false
          showHidden: true
          showOnlyReadable: true
          sortCaseSensitive: false
          onFolderChanged: browser.positionViewAtBeginning()
        }
        delegate: Item {
          required property string fileName
          required property string filePath
          id: childFolder
          width: ListView.view.width
          height: Style.space(32)
          Text {
            anchors.left: parent.left
            anchors.leftMargin: Style.space(17)
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            font.family: Style.font.family
            font.pixelSize: Style.font.body
            textFormat: Text.PlainText
            elide: Text.ElideMiddle
            color: directoryMouse.containsMouse ? Commons.Color.accent : Commons.Color.popups.text
            text: "›  " + childFolder.fileName
          }
          MouseArea {
            id: directoryMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: folderField.text = childFolder.filePath
          }
        }
      }
    }
  }
  Caption {
    visible: picker.folders && picker.host.failed
    text: picker.tr.t("folderError")
  }
  ListView {
    id: foldersList
    visible: picker.folders && !picker.browsing && count > 0
    Layout.fillWidth: true
    Layout.preferredHeight: Math.min(Math.max(Style.space(112),picker.availableHeight-Style.space(316)),Style.space(90)*count)
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    LeftScrollBar { list: foldersList }
    model: picker.library ? picker.library.directories : []
    delegate: RowLayout {
      required property var modelData
      id: location
      width: ListView.view.width
      height: Style.space(90)
      ColumnLayout {
        Layout.leftMargin: Style.space(17)
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        spacing: Style.space(3)
        Caption {
          text: location.modelData.owners.join("  ·  ") +
              (location.modelData.links ? "   ·   " + picker.tr.t("linkCount").arg(location.modelData.links) : "") +
              (location.modelData.broken ? "   ·   " + picker.tr.t("broken").arg(location.modelData.broken) : "")
          font.bold: true
          color: Commons.Color.accent
        }
        Caption {
          text: location.modelData.path
          maximumLineCount: 1
          elide: Text.ElideMiddle
        }
        Caption {
          opacity: 0.75
          text: picker.tr.t("diskInfo").arg(location.modelData.count).arg(State.gib(location.modelData.size)).arg(State.gib(location.modelData.free))
        }
      }
      Action {
        text: picker.tr.t("openFolder")
        onClicked: Quickshell.execDetached(["/usr/bin/xdg-open",location.modelData.path])
      }
    }
  }
  Action {
    visible: picker.onlyHere && !picker.folders && !picker.confirm
    text: picker.tr.t("showAll")
    onClicked: picker.tab(false)
  }
  RowLayout {
    visible: !picker.folders && !picker.confirm
    Layout.fillWidth: true
    spacing: picker.weights ? hub.gap : Style.space(6)
    Tick {
      visible: !picker.weights
      Layout.leftMargin: Style.space(17)
      rows: picker.filtered
      label: picker.tr.t("selectAll")
    }
    TextField {
      id: modelQuery
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      Layout.preferredHeight: picker.weights ? hub.fieldHeight : implicitHeight
      maximumLength: 220
      onAccepted: if (picker.weights) hub.search()
      placeholderText: picker.tr.t(picker.weights ? "weightSearch" : picker.external ? "sourceSearch" : "folderSearch")
      onTextChanged: {
        if (picker.weights) hub.invalidate()
        picker.checks = []
        picker.collapsed = []
        optionsList.positionViewAtBeginning()
      }
      Keys.onDownPressed: optionsList.forceActiveFocus()
    }
    FilterAction {
      visible: picker.weights
      enabled: !hub.loading && !hub.pending
      selected: true
      iconText: "󰍉"
      iconSize: Style.font.body
      text: hub.loading && hub.page === 0 ? picker.tr.t("hfLoading") : picker.tr.t("hfSearch")
      onClicked: hub.search()
    }
    Action {
      visible: !picker.weights && picker.selecting
      text: picker.tr.t("checkedCount").arg(picker.selection.length) + "  ×"
      onClicked: picker.checks = []
    }
  }
  HubSearch {
    id: hub
    Layout.fillWidth: true
    visible: picker.weights && !picker.folders && !picker.confirm
    tr: picker.tr
    query: modelQuery.text
    local: picker.offers
    pending: picker.busy
    onClearQuery: modelQuery.clear()
    onResetSelection: {
      picker.checks = []
      picker.collapsed = []
      optionsList.positionViewAtBeginning()
    }
  }
  RowLayout {
    visible: hub.visible
    Layout.fillWidth: true
    spacing: hub.gap
    RowLayout {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      spacing: 0
      Tick {
        id: weightTick
        rows: picker.filtered
        label: picker.tr.t("selectAll")
        Layout.leftMargin: Style.space(17)
      }
      Caption {
        Layout.minimumWidth: 0
        text: picker.selecting ? picker.tr.t("checkedCount").arg(picker.selection.length) + "  ×" : picker.tr.t("hfSelect")
        maximumLineCount: 1
        elide: Text.ElideRight
        color: picker.selecting ? Commons.Color.accent : Commons.Color.popups.text
        opacity: weightTick.enabled ? 1 : 0.5
        MouseArea {
          anchors.fill: parent
          enabled: weightTick.enabled
          cursorShape: Qt.PointingHandCursor
          onClicked: {
            if (picker.selecting) picker.checks = []
            else weightTick.toggle()
          }
        }
      }
    }
    FilterAction {
      visible: hub.more
      enabled: !hub.loading && !hub.pending
      text: picker.tr.t(hub.loading ? "hfLoading" : "hfMore")
      onClicked: hub.search(true)
    }
    FilterAction {
      enabled: hub.dirty
      text: picker.tr.t("hfReset")
      tooltipText: picker.tr.t("resetFilters")
      onClicked: hub.reset()
    }
  }
  RowLayout {
    visible: !picker.folders && !picker.confirm && (picker.running || (picker.weights && !!picker.transfer.state))
    Layout.fillWidth: true
    Caption {
      Layout.minimumWidth: 0
      maximumLineCount: 2
      elide: Text.ElideMiddle
      text: !picker.transfer.state ? "" : picker.running ?
          picker.transfer.file + "   " + Math.floor(100*picker.transfer.received/picker.transfer.total) + "%  ·  " +
          (picker.transfer.done+1) + "/" + picker.transfer.count :
          picker.transfer.state === "failed" ? picker.tr.t("downloadFailed").arg(picker.transfer.file) :
          picker.tr.t(picker.transfer.state === "cancelled" ? "cancelled" : "downloadDone") + "  ·  " + picker.transfer.done
    }
    Action {
      visible: picker.running
      text: picker.tr.t("cancel")
      onClicked: picker.host.request("source-cancel","")
    }
  }
  Caption {
    visible: !picker.folders && !picker.confirm && (picker.blocked || picker.selection.length > 64)
    text: picker.tr.t(picker.blocked ? "sourceBusy" : "selectionLimit")
    color: Commons.Color.warning
  }
  Caption {
    visible: !picker.confirm && (picker.failed || scan.running || (!picker.folders && !optionsList.count && !(picker.weights && (hub.loading || hub.error))))
    text: picker.weights && hub.online && hub.choices.length && !hub.rows.length && !picker.failed && !scan.running ?
      picker.tr.t("hfFiltered").arg(hub.choices.length) : picker.tr.t(picker.failed ? "sourceError" : scan.running ? "reading" :
      picker.weights ? (hub.online ? hub.more ? "hfMoreHint" : "hfEmpty" : hub.customSearch ? "hfApply" : "hfPrompt") :
      modelQuery.text || picker.onlyHere ? "empty" : picker.external ? "noCloud" : "noLocal")
  }
  ListView {
    id: optionsList
    visible: !picker.folders && !picker.confirm && count > 0
    Layout.fillWidth: true
    readonly property real headerHeight: Style.space(34)
    readonly property real itemHeight: Style.space(42)
    Layout.preferredHeight: {
      const cap = Math.max(Style.space(104),picker.availableHeight - Style.space(picker.weights ? (hub.width < Style.space(460) ? 518 : 478) : 344))
      let used = 0
      for (const item of model) {
        const next = used + (item.items ? headerHeight : itemHeight)
        if (next > cap) break
        used = next
      }
      return used
    }
    function toggleGroup(key, position) {
      // Changing the flat model destroys the delegate that received the click.
      const offset = contentY - originY
      picker.confirm = null
      picker.collapsed = State.toggleFilter(picker.collapsed,key)
      forceLayout()
      currentIndex = position
      contentY = originY + Math.max(0,Math.min(offset,contentHeight-height))
    }
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    LeftScrollBar { list: optionsList }
    model: State.offerList(picker.groups,picker.collapsed)
    keyNavigationEnabled: true
    Keys.onReturnPressed: if (currentItem && !picker.busy) currentItem.choose()
    Keys.onSpacePressed: if (currentItem) currentItem.toggleCheck()
    delegate: Rectangle {
      id: entry
      required property var modelData
      required property int index
      readonly property bool header: !!modelData.items
      readonly property string details: header ? "" : modelData.weight ? "Hugging Face · " + modelData.repo :
        modelData.alias ? picker.tr.t("symlink") + "  ·  " + modelData.alias + "\n" + modelData.path :
        modelData.path || modelData.provider
      readonly property bool folded: header && picker.collapsed.includes(modelData.key)
      readonly property bool highlighted: (optionsList.activeFocus && ListView.isCurrentItem) || picker.checks.includes(modelData.id)
      width: ListView.view.width
      height: header ? optionsList.headerHeight : optionsList.itemHeight
      readonly property bool connected: !header && modelData.added
      readonly property bool paused: !header && (!!modelData.paused || (!modelData.added && !!modelData.attached))
      readonly property bool deletable: !header && State.canManage(modelData,"delete")
      readonly property string displayName: header ? modelData.title : modelData.variant === undefined ?
        State.localName(modelData) : modelData.revision ? picker.tr.t("modelRevision").arg(modelData.variant.slice(0,8)) :
        modelData.variant || picker.tr.t("modelRoot")
      readonly property string action: header ? "" : picker.weights ? "download" : connected ? "disable" : "enable"
      readonly property string pauseHint: !paused || !picker.external ? details : picker.tr.t(modelData.changed ? "changedCloud" :
          modelData.unavailable ? "offlineCloud" : "resumeHint")
      color: highlighted ? Qt.alpha(Commons.Color.accent,0.21) :
             connected ? Qt.alpha(Commons.Color.accent,0.07) : "transparent"
      function choose() {
        if (header) optionsList.toggleGroup(modelData.key,index)
        else if (!picker.blocked && !picker.working) picker.manage(action,[modelData])
      }
      function toggleCheck() { rowCheck.toggle() }
      Tick {
        id: rowCheck
        anchors.left: parent.left
        anchors.leftMargin: Style.space(17)
        anchors.verticalCenter: parent.verticalCenter
        rows: entry.header ? entry.modelData.items : [entry.modelData]
        label: entry.displayName
      }
      Loader {
        anchors.fill: parent
        anchors.leftMargin: Style.space(45)
        sourceComponent: entry.header ? category : modelRow
      }
      Component {
        id: category
        Rectangle {
          id: groupBar
          radius: Style.cornerRadius
          color: Qt.alpha(Commons.Color.accent,categoryMouse.containsMouse ? 0.18 : 0.09)
          readonly property string path: entry.modelData.path.startsWith(picker.home + "/") ?
            "~" + entry.modelData.path.slice(picker.home.length) : entry.modelData.path
          readonly property var stats: entry.modelData.items[0].stats || null
          RowLayout {
            anchors.fill: parent
            anchors.leftMargin: Style.space(8)
            anchors.rightMargin: Style.space(12)
            spacing: Style.space(8)
            Caption {
              Layout.fillWidth: false
              text: entry.folded ? "󰅂" : "󰅀"
              color: Commons.Color.accent
            }
            Caption {
              Layout.minimumWidth: 0
              Layout.leftMargin: entry.modelData.variants ? Style.space(16) : 0
              Layout.fillWidth: !groupBar.path
              Layout.maximumWidth: groupBar.path ? parent.width * 0.45 : parent.width
              text: entry.modelData.install ? picker.tr.t("downloadCatalog").arg(entry.modelData.title) : entry.modelData.title
              font.bold: true
              maximumLineCount: 1
              elide: Text.ElideRight
            }
            Caption {
              visible: !!groupBar.stats
              Layout.fillWidth: false
              text: groupBar.stats ? "↓ " + groupBar.stats.downloads + "  ♥ " + groupBar.stats.likes : ""
              color: Commons.Color.accent
            }
            Caption {
              visible: !!groupBar.path
              Layout.minimumWidth: 0
              text: groupBar.path
              maximumLineCount: 1
              elide: Text.ElideMiddle
              opacity: 0.8
            }
            Caption {
              Layout.fillWidth: false
              text: (entry.modelData.addedCount ? "✓ " + entry.modelData.addedCount + " / " : "") +
                    (entry.modelData.pausedCount ? "Ⅱ " + entry.modelData.pausedCount + " / " : "") + entry.modelData.items.length
              color: Commons.Color.accent
              font.bold: true
            }
          }
          MouseArea {
            id: categoryMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: entry.choose()
            Accessible.name: entry.modelData.title + " " + entry.modelData.path + " " + entry.modelData.items.length
            Accessible.role: Accessible.Button
            Accessible.onPressAction: entry.choose()
            PanelToolTip {
              visible: categoryMouse.containsMouse && (!!entry.modelData.path || !!groupBar.stats)
              text: groupBar.stats ? entry.modelData.title + "\n" + groupBar.stats.tags.map(t => picker.tr.t("hf-"+t)).join(" · ") : entry.modelData.path
            }
          }
        }
      }
      Component {
        id: modelRow
        RowLayout {
          spacing: Style.space(9)
          Caption {
            Layout.leftMargin: Style.space(5)
            Layout.minimumWidth: Style.space(16)
            Layout.maximumWidth: Style.space(16)
            horizontalAlignment: Text.AlignHCenter
            color: Commons.Color.accent
            font.bold: true
            font.pixelSize: Style.font.body
            text: entry.connected ? "✓" : entry.paused ? "Ⅱ" : ""
            Accessible.name: entry.connected ? picker.tr.t("inRouter") : entry.paused ? picker.tr.t("cloudPaused") : ""
          }
          Caption {
            Layout.minimumWidth: 0
            color: entry.connected ? Commons.Color.accent : Commons.Color.popups.text
            Layout.leftMargin: entry.modelData.variant !== undefined ? Style.space(16) : 0
            text: entry.displayName
            HoverHandler { id: nameHover }
            PanelToolTip {
              visible: nameHover.hovered && !!entry.modelData.path
              text: entry.modelData.id + "\n" + entry.details
            }
            wrapMode: Text.NoWrap
            font.bold: true
            maximumLineCount: 1
            elide: Text.ElideMiddle
          }
          Caption {
            id: dateCell
            readonly property var day: entry.modelData.weight ? State.weightDate(entry.modelData.createdOn) : null
            readonly property string dateHint: day ? picker.tr.t("hfCreated").arg(text) : picker.tr.t("hfDateUnknown")
            visible: !!entry.modelData.weight
            Layout.fillWidth: false
            Layout.preferredWidth: dateMetrics.advanceWidth
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.NoWrap
            opacity: day ? 0.85 : 0.5
            text: day ? day.toLocaleDateString(Qt.locale(Commons.I18n.formatLocale),picker.tr.t("hfDateFormat")) : "—"
            Accessible.name: dateHint
            HoverHandler { id: dateHover }
            PanelToolTip {
              visible: dateHover.hovered
              text: dateCell.dateHint
            }
          }
          Caption {
            Layout.fillWidth: false
            Layout.preferredWidth: entry.modelData.weight ? sizeMetrics.advanceWidth : implicitWidth
            horizontalAlignment: Text.AlignRight
            visible: !!text
            text: entry.modelData.unavailable ? picker.tr.t(picker.weights ? "nameTaken" : "unavailableCloud") :
              entry.modelData.missing ? picker.tr.t("fileMissing") :
              entry.modelData.size ? (entry.modelData.alias ? "↗  " : "") + State.gib(entry.modelData.size) :
              entry.modelData.ctx ? Math.round(entry.modelData.ctx/1024) + "K" : ""
            opacity: 0.8
          }
          Action {
            visible: entry.deletable
            Layout.preferredWidth: Style.space(82)
            enabled: !picker.busy && !picker.blocked && entry.deletable
            opacity: enabled ? 1 : 0.35
            text: picker.tr.t("detach")
            Accessible.name: text + " · " + entry.modelData.model + (entry.modelData.variant === undefined ? "" : " · " + entry.displayName)
            tooltipText: picker.tr.t("eraseFile")
            onClicked: picker.manage("delete",[entry.modelData])
          }
          Action {
            Layout.preferredWidth: Style.space(100)
            enabled: !picker.busy && !picker.blocked && !picker.working && State.canManage(entry.modelData,entry.action)
            opacity: enabled ? 1 : 0.55
            text: picker.tr.t(picker.weights ? (entry.connected ? "downloaded" : "downloadWeights") :
              entry.connected ? "disableModel" : "enableModel")
            Accessible.name: text + " · " + entry.modelData.model + (entry.modelData.variant === undefined ? "" : " · " + entry.displayName)
            tooltipText: entry.paused ? entry.pauseHint : entry.details
            onClicked: entry.choose()
          }
        }
      }
    }
  }
  ColumnLayout {
    visible: !!picker.confirm
    Layout.fillWidth: true
    spacing: Style.space(10)
    Caption {
      font.bold: true
      text: !picker.confirm ? "" : picker.confirm.op === "delete" ?
        picker.tr.t("deleteSummary").arg(picker.confirm.batch.erase.length) :
        picker.weights ? picker.tr.t("downloadSummary").arg(State.gib(picker.confirm.items.reduce((n,r)=>n+r.size,0))).arg(picker.currentDir) :
        picker.external && picker.confirm.op === "enable" ? picker.tr.t("cloudSummary") :
        picker.tr.t(picker.confirm.op === "enable" ? "enableSummary" : "disableSummary")
    }
    ListView {
      id: review
      Layout.fillWidth: true
      Layout.preferredHeight: Math.min(count*Style.space(52),Math.max(Style.space(115),picker.availableHeight-Style.space(250)))
      model: picker.confirm ? picker.confirm.items : []
      clip: true
      LeftScrollBar { list: review }
      delegate: Column {
        required property var modelData
        width: review.width
        height: Style.space(52)
        leftPadding: Style.space(20)
        Caption {
          width: parent.width-Style.space(24)
          font.bold: true
          maximumLineCount: 1
          elide: Text.ElideMiddle
          text: modelData.model + (modelData.size ? "   ·   "+State.gib(modelData.size) : "")
        }
        Caption {
          width: parent.width-Style.space(24)
          maximumLineCount: 2
          elide: Text.ElideMiddle
          opacity: 0.8
          text: (picker.confirm && picker.confirm.op === "delete" ?
            picker.tr.t("eraseFile") + "  ·  " : "") +
            (modelData.path || modelData.repo || modelData.provider) + (modelData.auto && modelData.external ? "  ·  AUTO" : "")
        }
      }
    }
    Caption {
      visible: picker.blocked || picker.conflict
      text: picker.tr.t(picker.conflict ? "hfConflict" : "sourceBusy")
      color: Commons.Color.warning
    }
  }
}
