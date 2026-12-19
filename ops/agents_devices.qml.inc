  // The Agents panel owns the polling lifetime. No device data in usage stats.
  component ReactorDevices: Column {
    id: monitor
    property var devices: []
    property bool failed: false
    readonly property bool ru: Commons.I18n.language === "ru"
    spacing: Style.space(12)

    function memory(mib) {
      if (mib === null) return "—"
      return mib < 1024 ? mib + " MiB" : Commons.I18n.formatNumber(mib/1024, 1) + " GiB"
    }
    function readDevices(text) {
      try {
        if (!text || text.length > 131072) throw Error()
        const rows = JSON.parse(text)
        if (!Array.isArray(rows) || !rows.length || rows.length > 33 ||
            rows.some(d => !Array.isArray(d.models) || d.models.length > 64)) throw Error()
        devices = rows
        failed = false
      } catch (e) {
        failed = true
        devices = []
      }
    }

    Timer {
      interval: 2000
      repeat: true
      triggeredOnStart: true
      running: root.opened && root.indexShown && monitor.visible
      onTriggered: if (!probe.running) probe.running = true
    }
    Process {
      id: probe
      command: [Quickshell.env("HOME") + "/.local/bin/reactorctl", "devices"]
      stdout: StdioCollector {
        waitForEnd: true
        onStreamFinished: monitor.readDevices(text)
      }
      onExited: function(code) { if (code) monitor.readDevices("") }
    }

    TextMetrics {
      id: valueSize
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      text: "00h 00m"
    }
    Text {
      visible: !monitor.devices.length
      text: monitor.failed ? (monitor.ru ? "Устройства недоступны" : "Devices unavailable")
                           : (monitor.ru ? "Проверка устройств…" : "Checking devices…")
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      color: root.dim
    }

    Repeater {
      model: monitor.devices.length
      delegate: Column {
        id: card
        required property int index
        readonly property var info: monitor.devices[index] || {kind:"", name:"", total:0, used:0, models:[]}
        readonly property real usage: info.total ? Math.min(1, info.used / info.total) : 0
        readonly property string detail: info.name + "\n" + (info.kind === "CPU" ? "RAM" : "VRAM") +
            "  " + monitor.memory(info.used) + " / " + (info.total ? monitor.memory(info.total) : "—")
        width: monitor.width
        spacing: Style.space(4)

        Item {
          width: card.width
          implicitHeight: Math.max(kind.implicitHeight, percent.implicitHeight)
          Text {
            id: kind
            width: parent.width * root.labelColumnRatio
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            text: card.info.kind
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }
          Text {
            x: Math.ceil(valueSize.advanceWidth * 5/7)
            width: Math.max(0, ram.x - x - Style.space(6))
            anchors.baseline: kind.baseline
            textFormat: Text.PlainText
            text: card.info.shortName || ""
            elide: Text.ElideMiddle
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            color: root.dim
          }
          Text {
            id: ram
            anchors.right: kind.right
            anchors.rightMargin: Style.space(10)
            anchors.baseline: kind.baseline
            text: card.info.kind === "CPU" ? "RAM" : "VRAM"
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
          Meter {
            anchors.left: kind.right
            anchors.right: percent.left
            anchors.rightMargin: Style.space(20)
            anchors.verticalCenter: parent.verticalCenter
            value: card.usage
            alarming: card.usage >= 0.9
          }
          Text {
            id: percent
            width: Math.ceil(valueSize.advanceWidth)
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: card.info.total ? Math.round(card.usage * 100) + "%" : "—"
            horizontalAlignment: Text.AlignRight
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            color: card.usage >= 0.9 ? root.urgent : root.dim
          }
          HoverHandler { id: headHover }
          PanelToolTip { visible: headHover.hovered; text: card.detail }
        }

        Repeater {
          model: Math.max(1, card.info.models.length)
          delegate: Item {
            id: worker
            required property int index
            readonly property var info: card.info.models[index] || null
            readonly property bool busy: !!info && info.active
            width: card.width
            implicitHeight: title.implicitHeight
            Text {
              id: mark
              anchors.verticalCenter: parent.verticalCenter
              width: Style.space(19)
              text: worker.busy ? "▶" : worker.info ? "●" : "○"
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              color: worker.busy ? Commons.Color.accent : root.dim
            }
            Text {
              id: title
              anchors.left: mark.right
              anchors.right: amount.left
              anchors.rightMargin: Style.space(8)
              textFormat: Text.PlainText
              text: worker.info ? worker.info.name : monitor.ru ? "Нет модели" : "No model loaded"
              color: worker.busy ? root.foreground : root.dim
              font.bold: worker.busy
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              elide: Text.ElideMiddle
            }
            Text {
              id: amount
              anchors.right: parent.right
              anchors.baseline: title.baseline
              text: worker.info ? (worker.info.estimated ? "≈ " : "") + monitor.memory(worker.info.used) : ""
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              color: root.dim
            }
            HoverHandler { id: modelHover }
            PanelToolTip {
              visible: modelHover.hovered
              text: !worker.info ? card.detail : worker.info.name + "\n" +
                    (worker.busy ? (monitor.ru ? "Выполняет запрос" : "Processing request")
                                 : (monitor.ru ? "В памяти" : "Loaded")) + " · " +
                    (card.info.kind === "CPU" ? "RSS " : "VRAM ") + amount.text +
                    (worker.info.shared ? " · GTT " + monitor.memory(worker.info.shared) : "")
            }
          }
        }
      }
    }
  }
