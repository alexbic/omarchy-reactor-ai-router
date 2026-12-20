import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.impl as ControlsImpl
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "State.js" as State

FocusScope {
  id: view
  required property var host
  required property real availableHeight
  readonly property var s: host.snapshot
  readonly property bool mainScreen: !host.editing && !host.section
  readonly property var activeRequest: s && s.active.length ? s.active[0] : null
  readonly property var t: host.tr
  readonly property color ink: Commons.Color.popups.text
  readonly property real actionWidth: Style.space(94)
  readonly property color accent: Commons.Color.accent
  readonly property real footerSpace: footer.visible ? footer.implicitHeight + Style.space(10) : 0
  implicitHeight: Math.min(stack.implicitHeight + footerSpace,availableHeight)
  property var filters: []
  function resetFilters() {
    filters = []
    search.clear()
  }
  function featureCount(key) {
    // Facets include the query and all other active filters.
    return State.filterModels(models.entries,search.text,filters.filter(k => k !== key))
                .filter(m => State.has(m,key)).length
  }
  function featureHint(row) {
    const keys = State.features().filter(k => State.has(row,k))
    const name = row.id === "auto" ? "AUTO" : row.displayName || row.id
    const title = view.s && view.s.mode === row.id ? view.t.t("selected").arg(name) : name
    if (row.id === "auto") return title + "\n" + view.t.t("autoHint")
    const labels = keys.map(k => State.symbol(k) + "  " + view.t.t("feature" + k))
    if (row.fileBytes > 0 && row.role !== "cloud") {
      const large = row.fileBytes >= 1073741824
      const size = Commons.I18n.formatNumber(row.fileBytes / (large ? 1073741824 : 1048576),1)
      labels.unshift(view.t.t("weightFileSize").arg(view.t.t(large ? "gib" : "mib").arg(size)))
    }
    if (row.source && row.source !== name + ".gguf") labels.unshift(row.source)
    if (name !== row.id) labels.push("ID  ·  " + row.id)
    if (row.projector && !State.has(row,"vision")) labels.push(view.t.t("projectorNote"))
    return [title].concat(labels).join("\n")
  }
  function edit(row) {
    if (row && row.id === "auto") {
      autoSearch.clear()
      autoPage.showJev(false)
      participants.positionViewAtBeginning()
      section("auto")
      return
    }
    if (!row || !row.policy) return
    editor.begin(row)
    host.editing = true
    page.contentY = 0
  }
  function section(name) {
    host.section = name
    page.contentY = 0
  }
  function goBack() {
    if (!s || mainScreen) { host.dismiss(); return }
    if (host.editing) {
      if (editor.submitting) return
      host.editing = false
    } else if (host.section === "auto" && autoPage.jevOpen) {
      autoPage.showJev(false)
    } else if (host.section !== "sources" || !sources.goBack()) {
      section("")
    }
    page.contentY = 0
    view.forceActiveFocus()
  }
  Keys.onEscapePressed: view.goBack()
  component Label: Text {
    textFormat: Text.PlainText
    color: view.ink
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    elide: Text.ElideRight
    verticalAlignment: Text.AlignVCenter
  }
  // The header and every model share the same cells, even when a glyph is absent.
  component Cell: Label {
    required property real cellWidth
    Layout.minimumWidth: cellWidth
    Layout.maximumWidth: cellWidth
    horizontalAlignment: Text.AlignHCenter
  }
  component FeatureCell: Item {
    id: slot
    required property string feature
    required property var entry
    readonly property bool header: !entry
    readonly property bool chosen: header && view.filters.includes(feature)
    readonly property int count: header ? view.featureCount(feature) : 0
    Layout.minimumWidth: Style.space(26)
    Layout.maximumWidth: Style.space(26)
    implicitHeight: content.implicitHeight + (header ? Style.space(9) : 0)
    Loader {
      active: slot.header
      anchors.fill: parent
      anchors.leftMargin: Style.space(1)
      anchors.rightMargin: Style.space(1)
      sourceComponent: ReactorButton {
        selected: slot.chosen
        horizontalPadding: 0
        verticalPadding: 0
        tooltipText: view.t.t("feature" + slot.feature)
        Accessible.name: tooltipText + " " + slot.count
        Accessible.role: Accessible.CheckBox
        Accessible.checked: selected
        // Omarchy focuses the button before a mouse click. Its focus fill
        // masks both the selected and idle styles after the pointer leaves.
        onClicked: {
          if (hot) focus = false
          view.filters = State.toggleFilter(view.filters,slot.feature)
        }
        Accessible.onPressAction: clicked()
      }
    }
    Column {
      id: content
      anchors.centerIn: parent
      opacity: !slot.header || slot.chosen || slot.count ? 1 : 0.48
      Label {
        anchors.horizontalCenter: parent.horizontalCenter
        text: State.cell(slot.entry,slot.feature)
        color: !slot.header || slot.chosen ? view.accent : view.ink
        font.pixelSize: slot.feature === "warm" ? Style.font.caption : Style.font.body
      }
      Label {
        anchors.horizontalCenter: parent.horizontalCenter
        visible: slot.header
        text: String(slot.count)
        color: slot.chosen ? view.accent : view.ink
        font.pixelSize: Style.font.caption
        font.bold: slot.chosen
      }
    }
    Rectangle {
      visible: slot.chosen
      anchors.bottom: parent.bottom
      anchors.horizontalCenter: parent.horizontalCenter
      width: parent.width - Style.space(4)
      height: Style.space(2)
      color: view.accent
    }
  }
  component ModelColumns: RowLayout {
    id: columns
    property var row: null
    readonly property bool isDefault: !!row && !!view.s && view.s.mode === row.id
    spacing: 0
    FeatureCell { feature: "warm"; entry: columns.row }
    Cell {
      cellWidth: Style.space(18)
      text: columns.isDefault ? "✓" : ""
      color: view.accent
      font.bold: true
    }
    Label {
      Layout.fillWidth: true
      Layout.minimumWidth: 0
      Layout.leftMargin: Style.space(4)
      text: columns.row ? (columns.row.id === "auto" ?
          "AUTO  ·  " + columns.row.count + " / " + columns.row.total : columns.row.displayName || columns.row.id) : view.t.t("modelColumn").arg(models.count)
      font.pixelSize: Style.font.caption
      elide: Text.ElideMiddle
      font.bold: !columns.row || columns.row.id === "auto"
      color: columns.isDefault ? view.accent : view.ink
    }
    Repeater {
      model: State.columns()
      delegate: FeatureCell {
        required property string modelData
        feature: modelData
        entry: columns.row
      }
    }
    Cell {
      cellWidth: Style.space(54)
      text: columns.row ? (columns.row.id === "auto" ? "—" : columns.row.role === "omarchy" ? "OM" : columns.row.role.toUpperCase()) : view.t.t("deviceColumn")
      opacity: 0.8
      font.pixelSize: Style.font.caption
    }
    Cell {
      cellWidth: Style.space(66)
      text: columns.row ? (columns.row.role === "media" ? "—" : Commons.I18n.formatNumber(columns.row.ctx/1024,0) + "K") : view.t.t("ctxColumn")
      opacity: 0.8
      font.pixelSize: Style.font.caption
    }
  }
  component CardHeading: RowLayout {
    required property string title
    Layout.fillWidth: true
    Label { text: parent.title; font.bold: true; font.pixelSize: Style.font.subtitle; Layout.fillWidth: true }
  }
  Flickable {
    id: page
    anchors.fill: parent
    anchors.bottomMargin: view.footerSpace
    contentHeight: stack.implicitHeight
    boundsBehavior: Flickable.StopAtBounds
    clip: true
    ColumnLayout {
      id: stack
      width: parent.width
      spacing: Style.space(10)
      RowLayout {
        visible: view.mainScreen || !view.s
        Layout.fillWidth: true
        ControlsImpl.IconImage {
          Layout.preferredWidth: Style.space(25)
          Layout.preferredHeight: Style.space(25)
          source: Qt.resolvedUrl("assets/reactor-logo-symbolic.svg")
          color: view.ink
          // Match the cropped provider mark without enlarging the layout slot.
          scale: 512 / 328
          sourceSize.width: Style.space(80)
          sourceSize.height: Style.space(80)
          fillMode: Image.PreserveAspectFit
          visible: status === Image.Ready
        }
        Label { text: "Reactor AI Router"; font.bold: true; font.pixelSize: Style.font.title; Layout.fillWidth: true }
        Label {
          text: !view.s ? view.t.t("offline") : host.online ? view.t.t("cloudOn") : host.usingJev ? "JEV" : view.t.t("local")
          color: view.accent
          font.pixelSize: Style.font.caption
        }
        ReactorButton {
          text: "×"
          tooltipText: view.t.t("close")
          onClicked: host.dismiss()
        }
      }
      Label {
        visible: !view.s || host.failed
        text: !view.s ? view.t.t("help") : view.t.t("error")
        Layout.fillWidth: true
        wrapMode: Text.Wrap
      }
      ReactorButton {
        visible: !view.s || host.failed
        text: view.t.t("retry")
        onClicked: host.request("status","")
      }
      NetworkSettings {
        id: network
        visible: !!view.s && view.mainScreen
        Layout.fillWidth: true
        host: view.host
        onCurlRequested: view.section("curl")
      }
      ColumnLayout {
        visible: !!view.s && host.section === "curl"
        Layout.fillWidth: true
        CardHeading { title: view.t.t("curlTitle") }
        CurlSettings { id: curl; host: view.host; preferredAddress: network.clientIp; Layout.fillWidth: true }
      }
      ColumnLayout {
        id: autoPage
        property bool jevOpen: false
        readonly property bool hasKey: !!view.s && view.s.jev !== "missing"
        function showJev(open) {
          jevOpen = open
          page.contentY = 0
          view.forceActiveFocus()
        }
        visible: !!view.s && !host.editing && host.section === "auto"
        Layout.fillWidth: true
        spacing: Style.space(10)
        CardHeading {
          title: view.t.t(autoPage.jevOpen ? "jevSettings" : "autoTitle")
          Label {
            visible: !autoPage.jevOpen
            text: "JEV"
            color: host.usingJev ? view.accent : view.ink
            opacity: host.usingJev ? 1 : 0.65
            font.pixelSize: Style.font.caption
          }
          ReactorButton {
            visible: !autoPage.jevOpen
            text: "󰒓"
            fontSize: Style.font.body
            tooltipText: view.t.t("jevSettings")
            Accessible.name: tooltipText
            onClicked: autoPage.showJev(true)
          }
          Label {
            visible: autoPage.jevOpen
            text: view.t.t(host.usingJev ? "jevOn" : "jevOff")
            color: host.usingJev ? view.accent : view.ink
            font.pixelSize: Style.font.caption
          }
          ReactorSwitch {
            visible: autoPage.jevOpen
            enabled: autoPage.hasKey
            checked: autoPage.hasKey && host.usingJev
            busy: host.pending
            Accessible.name: view.t.t(host.usingJev ? "disableJev" : "enableJev")
            onToggled: if (enabled && !busy) host.request("jev-enabled",checked ? "off" : "on")
          }
        }
        Label {
          visible: !autoPage.jevOpen
          text: view.t.t("autoHint")
          font.pixelSize: Style.font.caption
          opacity: 0.85
          Layout.fillWidth: true
          wrapMode: Text.Wrap
        }
        ColumnLayout {
          visible: autoPage.jevOpen
          Layout.fillWidth: true
          spacing: Style.space(10)
          RowLayout {
            Layout.fillWidth: true
            TextField {
              id: jevKey
              Layout.fillWidth: true
              Layout.minimumWidth: 0
              password: true
              font.letterSpacing: text.length ? Style.space(2) : 0
              passwordMaskDelay: 0
              inputMethodHints: Qt.ImhHiddenText | Qt.ImhNoPredictiveText | Qt.ImhSensitiveData
              placeholderText: view.t.t(autoPage.hasKey ? "jevready" : "keyHint")
              Accessible.name: view.t.t("keyHint")
              onVisibleChanged: if (!visible) clear()
              onAccepted: if (saveKey.enabled) saveKey.clicked()
              Connections {
                target: view.host
                function onOpenedChanged() { if (!view.host.opened) jevKey.clear() }
              }
            }
            ReactorButton {
              id: saveKey
              enabled: !host.pending && State.validJevKey(jevKey.text.trim())
              text: view.t.t(autoPage.hasKey ? "replaceKey" : "setKey")
              onClicked: if (enabled && host.saveJevKey(jevKey.text.trim())) jevKey.clear()
            }
          }
          RowLayout {
            Layout.fillWidth: true
            visible: !!view.s && (view.s.jev !== "ready" || invalidKey)
            readonly property bool invalidKey: jevKey.text.length > 0 && !State.validJevKey(jevKey.text.trim())
            Label {
              Layout.fillWidth: true
              Layout.minimumWidth: 0
              wrapMode: Text.Wrap
              font.pixelSize: Style.font.caption
              color: view.accent
              text: parent.invalidKey ? view.t.t("keyFormat") :
                view.s ? view.t.t("jev" + view.s.jev) : ""
            }
            ReactorButton {
              visible: !!view.s && !["ready","missing"].includes(view.s.jev)
              enabled: !host.pending
              text: view.t.t("retryJev")
              onClicked: host.request("jev-retry","")
            }
          }
          Label { text: "TypeSafe · JEV 1.14.0"; font.bold: true }
          Label { text: view.t.t("jevHint"); Layout.fillWidth: true; wrapMode: Text.Wrap }
          Label { text: view.t.t("fallback"); Layout.fillWidth: true; wrapMode: Text.Wrap }
        }
        TextField {
          id: autoSearch
          visible: !autoPage.jevOpen
          Layout.fillWidth: true
          placeholderText: view.t.t("search")
          maximumLength: 80
          Keys.onDownPressed: participants.forceActiveFocus()
          onAccepted: if (participants.count) view.edit(participants.model[0])
        }
        Label {
          visible: !autoPage.jevOpen && !participants.count
          text: view.t.t(autoSearch.text ? "empty" : "noMembers")
          Layout.fillWidth: true
          wrapMode: Text.Wrap
        }
        ListView {
          id: participants
          visible: !autoPage.jevOpen && count > 0
          model: State.autoParticipants(models.entries,autoSearch.text)
          Layout.fillWidth: true
          readonly property real rowHeight: Style.space(76)
          readonly property real room: view.availableHeight - view.footerSpace - Style.space(156)
          Layout.preferredHeight: rowHeight * Math.min(count,Math.max(1,Math.floor(room / rowHeight)))
          clip: true
          boundsBehavior: Flickable.StopAtBounds
          LeftScrollBar { list: participants }
          keyNavigationEnabled: true
          Keys.onReturnPressed: if (currentItem) currentItem.configure()
          delegate: Rectangle {
            id: participant
            required property var modelData
            width: ListView.view.width
            height: participants.rowHeight
            color: participants.activeFocus && ListView.isCurrentItem ? Qt.alpha(view.accent,0.12) : "transparent"
            function configure() { view.edit(modelData) }
            ColumnLayout {
              anchors.fill: parent
              anchors.leftMargin: Style.space(17)
              anchors.topMargin: Style.space(5)
              anchors.bottomMargin: Style.space(6)
              spacing: Style.space(3)
              RowLayout {
                Layout.fillWidth: true
                Label { text: participant.modelData.displayName || participant.modelData.id; font.bold: true; Layout.fillWidth: true; Layout.minimumWidth: 0 }
                Label {
                  text: participant.modelData.role.toUpperCase()
                  font.pixelSize: Style.font.caption
                  opacity: 0.7
                }
                ReactorButton {
                  Layout.preferredWidth: Style.space(140)
                  text: view.t.t("rankLabel").arg(participant.modelData.policy.priority) + "  ›"
                  onClicked: participant.configure()
                }
              }
              Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                maximumLineCount: 2
                font.pixelSize: Style.font.caption
                Layout.fillHeight: true
                verticalAlignment: Text.AlignTop
                opacity: participant.modelData.policy.description ? 1 : 0.65
                text: participant.modelData.policy.description || view.t.t("needDescription")
              }
            }
          }
        }
      }
      ColumnLayout {
        visible: !!view.s && host.section === "sources"
        Layout.fillWidth: true
        CardHeading {
          title: view.t.t(sources.folders ? "folders" : "addModels")
          ReactorButton {
            visible: !sources.confirm
            enabled: !sources.busy
            text: "󰑐"
            fontSize: Style.font.body
            tooltipText: view.t.t("retry")
            Accessible.name: tooltipText
            Layout.preferredWidth: Style.space(32)
            Layout.preferredHeight: Style.space(32)
            onClicked: sources.reload()
          }
          ReactorButton {
            visible: !sources.folders && !!sources.library
            enabled: !sources.busy
            Layout.preferredWidth: Style.space(32)
            Layout.preferredHeight: Style.space(32)
            text: "󰒓"
            fontSize: Style.font.body
            tooltipText: view.t.t("folders")
            Accessible.name: tooltipText
            onClicked: {
              sources.openFolders()
              page.contentY = 0
              view.forceActiveFocus()
            }
          }
        }
        SourcePicker { id: sources; host: view.host; availableHeight: view.availableHeight - view.footerSpace; Layout.fillWidth: true }
      }
      PolicyEditor {
        id: editor
        visible: view.host.editing && !!view.s
        host: view.host
        Layout.fillWidth: true
        onDismissed: {
          view.host.editing = false
          page.contentY = 0
          view.forceActiveFocus()
        }
      }
      ColumnLayout {
        visible: !!view.s && view.mainScreen
        Layout.fillWidth: true
        spacing: Style.space(9)
        Label {
          visible: host.usingJev && !!view.s && view.s.jev !== "ready"
          Layout.fillWidth: true
          wrapMode: Text.Wrap
          font.pixelSize: Style.font.caption
          text: view.s ? view.t.t("jev" + view.s.jev) : ""
        }
        ReactorButton {
          Layout.fillWidth: true
          visible: !!view.s && view.s.cloud === "connected"
          text: "Codex"
          selected: !!view.s && view.s.mode === "codex"
          onClicked: host.request("select","codex")
        }
        DeviceList {
          id: hardware
          Layout.fillWidth: true
          devices: view.s ? view.s.devices : []
          tr: view.t
          maxHeight: Math.max(Style.space(112),Math.min(Style.space(244),view.availableHeight*0.34))
        }
        RowLayout {
          Layout.fillWidth: true
          Label {
            Layout.fillWidth: true
            text: view.activeRequest ? view.t.t("active").arg(view.activeRequest.model) : view.s && view.s.last.model ?
              view.t.t("lastModel").arg(view.s.last.model) + " · " + State.routeSummary(view.s.last,view.t) : view.t.t("ready")
            wrapMode: Text.Wrap
            font.pixelSize: Style.font.caption
            opacity: 0.85
          }
          ReactorButton { visible: !!view.activeRequest; text: view.t.t("cancel"); onClicked: if (view.activeRequest) host.request("cancel",view.activeRequest.id) }
        }
        TextField {
          id: search
          Layout.fillWidth: true
          placeholderText: view.t.t("search")
          maximumLength: 80
          Keys.onDownPressed: models.forceActiveFocus()
          onAccepted: if (models.count) host.request("select", models.model[0].id)
        }
        Item {
          Layout.fillWidth: true
          implicitHeight: Math.max(heading.implicitHeight,clearFilters.implicitHeight)
          ModelColumns {
            id: heading
            anchors.fill: parent
            anchors.leftMargin: Style.space(16)
            anchors.rightMargin: view.actionWidth + Style.space(8)
          }
          ReactorButton {
            id: clearFilters
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            width: view.actionWidth
            visible: view.filters.length > 0 || search.text.length > 0
            text: view.t.t("reset")
            tooltipText: view.t.t("resetFilters")
            onClicked: view.resetFilters()
          }
        }
        ListView {
          id: models
          LeftScrollBar { list: models }
          property var entries: []
          property var recent: []
          function refresh() {
            const rows = view.s ? view.s.models : []
            const added = entries.length && host.section === "sources" ?
              rows.filter(r => !entries.some(m => m.id === r.id)).map(r => r.id) : []
            if (added.length) {
              recent = added.concat(recent.filter(id => !added.includes(id) && rows.some(r => r.id === id)))
              view.resetFilters()
            }
            const next = view.s ? State.withAuto(rows,recent) : []
            if (JSON.stringify(entries) !== JSON.stringify(next)) entries = next
          }
          Connections {
            target: view.host
            function onOpenedChanged() {
              if (view.host.opened && view.mainScreen) {
                view.resetFilters()
                models.positionViewAtBeginning()
              }
            }
          }
          Component.onCompleted: refresh()
          Connections { target: view; function onSChanged() { models.refresh() } }
          Layout.fillWidth: true
          Layout.preferredHeight: Style.space(38) * Math.min(Math.max(2, count), 7, Math.max(2, Math.floor((view.availableHeight-hardware.implicitHeight-network.implicitHeight-Style.space(298)) / Style.space(38))))
          clip: true
          keyNavigationEnabled: true
          boundsBehavior: Flickable.StopAtBounds
          model: State.filterModels(entries,search.text,view.filters)
          onModelChanged: {
            currentIndex = model && model.length ? 0 : -1
            positionViewAtBeginning()
          }
          Keys.onRightPressed: if (currentIndex >= 0) view.edit(model[currentIndex])
          Keys.onReturnPressed: if (currentIndex >= 0) host.request("select",model[currentIndex].id)
          delegate: Rectangle {
            required property var modelData
            id: modelRow
            required property int index
            width: ListView.view.width
            height: Style.space(38)
            radius: Style.cornerRadius
            color: (view.s && view.s.mode === modelData.id) || hover.containsMouse || (models.activeFocus && ListView.isCurrentItem) ? Qt.alpha(view.accent,0.18) : "transparent"
            ModelColumns {
              anchors.fill: parent
              anchors.rightMargin: view.actionWidth + Style.space(8)
              anchors.leftMargin: Style.space(16)
              row: modelRow.modelData
            }
            MouseArea {
              id: hover
              anchors.fill: parent
              anchors.leftMargin: Style.space(16)
              anchors.rightMargin: settings.width + Style.space(8)
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: host.request("select",modelData.id)
              PanelToolTip {
                visible: hover.containsMouse && view.mainScreen
                text: view.featureHint(modelRow.modelData)
              }
            }
            ReactorButton {
              id: settings
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              width: view.actionWidth
              horizontalPadding: Style.space(4)
              text: modelData.id === "auto" ? view.t.t("autoSettings") + "  ›" : (modelData.policy.enabled ? "AUTO " + modelData.policy.priority : view.t.t("manual")) + "  ›"
              tooltipText: view.t.t("configure")
              onClicked: view.edit(modelData)
            }
          }
          Label { visible: !models.count; text: view.t.t("empty"); anchors.centerIn: parent }
        }
        ReactorButton {
          Layout.fillWidth: true
          text: view.t.t("addModels")
          onClicked: view.section("sources")
        }
      }
    }
  }
  RowLayout {
    id: footer
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.bottom: parent.bottom
    spacing: Style.space(8)
    visible: !!view.s && !view.mainScreen
    ReactorButton {
      text: "←  " + view.t.t("back")
      enabled: !editor.submitting
      onClicked: view.goBack()
    }
    ReactorButton {
      visible: editor.visible
      enabled: !editor.submitting
      text: view.t.t(editor.resetting ? "confirmReset" : "reset")
      onClicked: { if (editor.resetting) editor.save(true); else editor.resetting = true }
    }
    ReactorButton {
      visible: editor.visible
      Layout.fillWidth: true
      enabled: editor.valid && !editor.submitting
      text: view.t.t("save")
      selected: enabled
      opacity: enabled ? 1 : 0.5
      onClicked: editor.save(false)
    }
    ReactorButton {
      visible: curl.visible
      Layout.fillWidth: true
      enabled: !!curl.commandText
      selected: enabled
      text: view.t.t(host.copied === "curl" ? "copied" : "curlCopy")
      onClicked: host.copyValue("curl",curl.commandText)
    }
    Repeater {
      model: sources.selecting ? (sources.weights ? ["download"] :
             ["enable","disable","delete"].filter(op => sources.countFor(op) > 0)) : []
      delegate: ReactorButton {
        required property string modelData
        readonly property int matches: sources.countFor(modelData)
        Layout.fillWidth: true
        enabled: matches>0 && sources.selection.length<=64 && !sources.busy && !sources.working && !sources.blocked
        opacity: enabled ? 1 : 0.4
        text: view.t.t(modelData === "download" ? "downloadWeights" : modelData === "enable" ?
              "enableModel" : modelData === "disable" ? "disableModel" : "detach") + "  ·  " + matches
        onClicked: sources.manage(modelData,sources.selection)
      }
    }
    ReactorButton {
      visible: sources.visible && !!sources.confirm
      Layout.fillWidth: true
      enabled: sources.canApply
      opacity: enabled ? 1 : 0.5
      text: sources.confirmLabel
      onClicked: if (sources.canApply) sources.submit(sources.confirm.batch)
    }
    ReactorButton {
      visible: sources.showCloudActions && sources.resumable > 0
      Layout.fillWidth: true
      enabled: !sources.busy
      text: view.t.t("resumeAll") + "  ·  " + sources.resumable
      tooltipText: view.t.t("resumeHint")
      onClicked: host.request("source-resume","")
    }
    ReactorButton {
      visible: sources.showCloudActions && (sources.hasActive || host.online)
      Layout.fillWidth: true
      enabled: !sources.busy
      text: view.t.t("disconnect")
      onClicked: host.request("disconnect","")
    }
  }
}
