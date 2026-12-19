import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons
import qs.Ui

Item {
  id: panel
  required property var devices
  required property var tr
  required property real maxHeight
  readonly property color ink: Commons.Color.popups.text
  readonly property color accent: Commons.Color.accent
  implicitHeight: Math.min(maxHeight, cards.implicitHeight)
  LeftScrollBar { list: area; parent: panel }

  function amount(mib) {
    if (mib === null) return tr.t("memoryUnknown")
    return mib < 1024 ? tr.t("mib").arg(mib) : tr.t("gib").arg(Commons.I18n.formatNumber(mib/1024,1))
  }
  function tint(index) {
    return [accent, Commons.Color.warning, ink, Commons.Color.urgent][index % 4]
  }
  component Caption: Text {
    textFormat: Text.PlainText
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
    color: panel.ink
    elide: Text.ElideMiddle
    verticalAlignment: Text.AlignVCenter
  }

  Flickable {
    id: area
    anchors.fill: parent
    contentHeight: cards.implicitHeight
    clip: true
    interactive: contentHeight > height
    boundsBehavior: Flickable.StopAtBounds
    ColumnLayout {
      id: cards
      x: area.interactive ? Style.space(16) : 0
      width: panel.width - x
      spacing: Style.space(10)
      Repeater {
        model: panel.devices
        delegate: ColumnLayout {
          id: card
          required property var modelData
          readonly property var device: modelData
          readonly property var workers: device.models
          readonly property bool cpu: device.kind === "CPU"
          readonly property real ratio: device.total ? Math.min(1,device.used/device.total) : 0
          readonly property real attributed: workers.reduce((sum,m) => sum + (m.used || 0),0)
          Layout.fillWidth: true
          spacing: Style.space(4)
          RowLayout {
            Layout.fillWidth: true
            spacing: Style.space(7)
            Caption {
              Layout.preferredWidth: Style.space(41)
              text: card.device.kind
              font.bold: true
              color: panel.accent
            }
            Caption {
              Layout.fillWidth: true
              Layout.minimumWidth: 0
              text: card.device.name
              font.bold: true
            }
            Caption {
              text: card.device.total ? (card.cpu ? "RAM  " : "VRAM  ") +
                    panel.tr.t("memory").arg(Commons.I18n.formatNumber(card.device.used/1024,1))
                      .arg(Commons.I18n.formatNumber(card.device.total/1024,1)) : "—"
            }
            Caption {
              Layout.preferredWidth: Style.space(39)
              horizontalAlignment: Text.AlignRight
              text: card.device.total ? Math.round(card.ratio*100) + "%" : ""
              opacity: 0.75
            }
          }
          Rectangle {
            id: meter
            Layout.fillWidth: true
            implicitHeight: Style.space(6)
            radius: height/2
            visible: card.device.total > 0
            color: Qt.alpha(panel.ink,0.11)
            Rectangle {
              width: parent.width*card.ratio
              height: parent.height
              radius: parent.radius
              color: Qt.alpha(panel.ink,0.32)
            }
            Row {
              anchors.fill: parent
              Repeater {
                model: card.workers
                delegate: Item {
                  required property int index
                  required property var modelData
                  height: meter.height
                  width: meter.width*card.ratio*(modelData.used || 0) /
                         Math.max(1,card.attributed,card.device.used)
                  Rectangle {
                    width: Math.max(0,parent.width-1)
                    height: parent.height
                    radius: Style.space(2)
                    color: panel.tint(parent.index)
                  }
                }
              }
            }
          }
          Repeater {
            model: card.workers
            delegate: RowLayout {
              id: worker
              required property int index
              required property var modelData
              readonly property var info: modelData
              Layout.fillWidth: true
              spacing: Style.space(7)
              Rectangle {
                implicitWidth: Style.space(7)
                implicitHeight: width
                radius: width/2
                color: panel.tint(worker.index)
              }
              Caption {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                id: workerLabel
                text: worker.info.name
                MouseArea {
                  id: workerHover
                  anchors.fill: parent
                  hoverEnabled: true
                  acceptedButtons: Qt.NoButton
                  PanelToolTip {
                    visible: workerHover.containsMouse && workerLabel.truncated
                    text: worker.info.name
                  }
                }
              }
              Caption {
                visible: worker.info.shared > 0
                opacity: 0.75
                text: "GTT  " + panel.amount(worker.info.shared)
              }
              Caption {
                font.bold: true
                text: (worker.info.estimated ? "≈ " : "") + (card.cpu ? "RSS  " : "VRAM  ") + panel.amount(worker.info.used)
              }
            }
          }
        }
      }
    }
  }
}
