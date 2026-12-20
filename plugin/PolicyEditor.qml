import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "State.js" as State

ColumnLayout {
  id: editor
  required property var host
  readonly property var tr: host.tr
  property var item: null
  property bool participate: false
  property var tasks: []
  property bool resetting: false
  property bool submitting: false
  readonly property var description: State.descriptionInfo(desc.text)
  readonly property bool valid: !participate || (rank.acceptableInput && description.remaining >= 0 &&
    description.count > 0 && tasks.length > 0)
  signal dismissed()
  spacing: Style.space(9)

  function begin(row) {
    item = row
    participate = row.policy.enabled
    tasks = row.policy.tasks.slice()
    rank.text = String(row.policy.priority)
    desc.text = row.policy.description
    desc.cursorPosition = 0
    keywords.text = row.policy.keywords
    resetting = false
    submitting = false
  }
  function toggleTask(task) {
    tasks = tasks.indexOf(task) === -1 ? tasks.concat([task]) : tasks.filter(t => t !== task)
  }
  function save(reset) {
    if (!item || submitting || (!reset && !valid)) return
    const change = { id: item.id, revision: item.policy.revision, reset: reset }
    if (!reset) {
      // Turning AUTO off preserves the stored rules even if the hidden draft is invalid.
      const saved = item.policy
      change.policy = participate ? {
        enabled: true, priority: Number(rank.text), tasks: tasks,
        description: description.text, keywords: keywords.text.trim()
      } : {
        enabled: false, priority: saved.priority, tasks: saved.tasks,
        description: saved.description, keywords: saved.keywords
      }
    }
    submitting = host.savePolicy(change)
  }
  Connections {
    target: editor.host
    function onPolicyResult(ok) {
      if (!editor.submitting) return
      editor.submitting = false
      if (ok) editor.dismissed()
    }
  }
  component Caption: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    wrapMode: Text.Wrap
    Layout.fillWidth: true
  }
  RowLayout {
    Layout.fillWidth: true
    spacing: Style.space(5)
    Caption {
      Layout.minimumWidth: 0
      text: editor.item ? editor.item.displayName || editor.item.id : ""
      font.bold: true
      font.pixelSize: Style.font.subtitle
    }
    Caption {
      Layout.fillWidth: false
      text: "AUTO"
      font.bold: true
      color: editor.participate ? Commons.Color.accent : Commons.Color.popups.text
    }
    ReactorSwitch {
      checked: editor.participate
      busy: editor.submitting
      Accessible.name: editor.tr.t("participate")
      onToggled: if (!busy) {
        editor.participate = !editor.participate
        editor.resetting = false
      }
    }
  }
  Caption {
    opacity: 0.8
    text: editor.item ? editor.tr.t("info").arg(editor.item.role.toUpperCase()).arg(Commons.I18n.formatNumber(editor.item.ctx)).arg(editor.tr.t(editor.item.tools ? "toolsOn" : "toolsOff")) : ""
  }
  ColumnLayout {
    visible: editor.participate
    Layout.fillWidth: true
    spacing: editor.spacing
    Caption {
      visible: !!editor.item && editor.item.role === "cloud"
      text: editor.tr.t("autoCloudHint")
      color: Commons.Color.accent
    }
    RowLayout {
      Layout.fillWidth: true
      Caption {
        Layout.minimumWidth: 0
        text: editor.tr.t("description")
        font.bold: true
      }
      Caption {
        id: counter
        Layout.fillWidth: false
        readonly property int leftCount: editor.description.remaining
        readonly property string hint: leftCount < 0 ? editor.tr.t("removeChars").arg(-leftCount) :
          leftCount === 0 ? editor.tr.t("limitReached") :
          editor.description.warn ? editor.tr.t("charsLeft").arg(leftCount) : ""
        text: (hint ? hint + "  ·  " : "") + editor.description.count + " / " + editor.description.limit
        color: leftCount < 0 ? Commons.Color.urgent :
          editor.description.warn ? Commons.Color.warning : Commons.Color.popups.text
        font.bold: editor.description.warn
        opacity: editor.description.warn ? 1 : 0.75
      }
    }
    Rectangle {
      Layout.fillWidth: true
      implicitHeight: Math.max(Style.space(94), Math.min(Style.space(156), desc.contentHeight + Style.space(14)))
      color: Qt.alpha(Commons.Color.popups.text,0.055)
      radius: Style.cornerRadius
      border.width: editor.description.warn ? 2 : 1
      border.color: editor.description.warn ? counter.color : desc.activeFocus ? Commons.Color.accent : Qt.alpha(Commons.Color.popups.text,0.35)
      Flickable {
        id: scroll
        anchors.fill: parent
        anchors.margins: Style.space(7)
        contentHeight: desc.contentHeight
        clip: true
        TextEdit {
          id: desc
          Accessible.name: editor.tr.t("description")
          Accessible.description: counter.text
          width: scroll.width
          textFormat: TextEdit.PlainText
          wrapMode: TextEdit.Wrap
          selectByMouse: true
          activeFocusOnTab: true
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          color: Commons.Color.popups.text
          selectionColor: Commons.Color.accent
          selectedTextColor: Commons.Color.background
          onCursorRectangleChanged: {
            if (!activeFocus) return
            if (cursorRectangle.y < scroll.contentY) scroll.contentY = cursorRectangle.y
            else if (cursorRectangle.y + cursorRectangle.height > scroll.contentY + scroll.height)
              scroll.contentY = cursorRectangle.y + cursorRectangle.height - scroll.height
          }
        }
      }
    }
    RowLayout {
      Layout.fillWidth: true
      Caption { text: editor.tr.t("priority"); font.bold: true }
      TextField {
        id: rank
        Layout.preferredWidth: Style.space(76)
        maximumLength: 3
        validator: IntValidator { bottom: 0; top: 100; locale: "C" }
        horizontalAlignment: TextInput.AlignHCenter
      }
    }
    Caption { text: editor.tr.t("tasks"); font.bold: true }
    Flow {
      Layout.fillWidth: true
      Layout.preferredHeight: childrenRect.height
      spacing: Style.space(5)
      Repeater {
        model: editor.item && editor.item.role === "media" ? editor.item.capabilities : ["short","chatTask","code","analysis","tools"]
        delegate: ReactorButton {
          required property string modelData
          readonly property string keyName: modelData === "chatTask" ? "chat" : modelData
          readonly property bool chosen: editor.tasks.indexOf(keyName) >= 0
          visible: keyName !== "tools" || (!!editor.item && editor.item.tools)
          text: (chosen ? "✓ " : "") + editor.tr.t(["image","video"].includes(modelData) ? "feature"+modelData : modelData)
          selected: chosen
          onClicked: if (editor.item.role !== "media") editor.toggleTask(keyName)
        }
      }
    }
    Caption { text: editor.tr.t("keywords"); font.bold: true }
    TextField {
      id: keywords
      Layout.fillWidth: true
      maximumLength: 160
      placeholderText: editor.tr.t("examples")
    }
  }
  Caption {
    text: !editor.participate ? editor.tr.t("manualOnly") : !editor.description.count ? editor.tr.t("needDescription") :
      !rank.acceptableInput || !editor.tasks.length ? editor.tr.t("check") : editor.tr.t("rule")
    opacity: 0.8
  }
}
