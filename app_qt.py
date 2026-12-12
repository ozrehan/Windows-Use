"""DeskPilot Qt interface - premium animated UI (PySide6 / Qt Quick).

Same brain and voice as app.py; this file only replaces the window
with a GPU-animated interface: gradient orb, glass panels, smooth
page transitions, floating ball, blue control frame, speech bubble.
If PySide6 is missing, start-deskpilot.bat falls back to app.py.
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time

from PySide6.QtCore import QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import app as core  # Voice, log parsers, key helpers (tkinter-free parts)


def load_keys():
    """Saved cloud keys by provider, from api_key.txt lines."""
    keys = {}
    try:
        with open(os.path.join(HERE, "api_key.txt"),
                  encoding="utf-8") as fh:
            for line in fh:
                key = line.strip()
                if key.startswith("gsk_"):
                    keys.setdefault("groq", key)
                elif key:
                    keys.setdefault("google", key)
    except Exception:
        pass
    return keys


def save_keys(keys):
    with open(os.path.join(HERE, "api_key.txt"), "w",
              encoding="utf-8") as fh:
        for provider in ("google", "groq"):
            if provider in keys:
                fh.write(keys[provider] + "\n")


class AfterShim:
    """Voice/EmergencyStop expect tkinter's root.after; give them Qt."""

    def after(self, _ms, fn):
        QTimer.singleShot(0, fn)


class Backend(QObject):
    activity = Signal(str, str)       # time, text
    logLine = Signal(str)
    statusChanged = Signal(str, str)  # text, colour
    stateChanged = Signal(str)        # idle/listening/working/speaking
    bubbleChanged = Signal(str, bool)
    glowChanged = Signal(bool)
    liveChanged = Signal(bool)
    footerChanged = Signal(str)
    keySaved = Signal(str)
    taskText = Signal(str)

    def __init__(self):
        super().__init__()
        self._proc = None
        self._lines = queue.Queue()
        self._running = False
        self._live = False
        self._voice_task = False
        self.voice_on = True
        self.vision = False
        shim = AfterShim()
        self.voice = core.Voice(shim, self._on_voice_text,
                                self._on_voice_status)
        self.voice.on_speaking = self._on_speaking
        self.emergency = core.EmergencyStop(shim, self.stop_task)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._drain)
        self._timer.start(120)
        QTimer.singleShot(600, self._glow_test)

    # ----- helpers -----
    def _footer(self):
        keys = load_keys()
        if "google" in keys and "groq" in keys:
            return "Brain: google gemini-2.5-flash + groq backup"
        if "google" in keys:
            return "Brain: google gemini-2.5-flash (cloud)"
        if "groq" in keys:
            return "Brain: groq (cloud) - Gemini key recommended"
        return "Brain: local model - add a free Gemini key in Settings"

    @Slot(result=str)
    def footer(self):
        return self._footer()

    def _glow_test(self):
        self.glowChanged.emit(True)
        self.logLine.emit("Blue frame test: a glowing blue border "
                          "should hug all four edges right now.\n")
        QTimer.singleShot(2500, lambda: self.glowChanged.emit(False))

    def _set_state(self, state):
        self.stateChanged.emit(state)

    # ----- tasks -----
    @Slot(str)
    def run_task(self, task):
        task = (task or "").strip()
        if not task or self._running:
            return
        self._running = True
        self.statusChanged.emit("Working", "#00d4ff")
        self._set_state("working")
        self.bubbleChanged.emit("On it...", True)
        self.glowChanged.emit(True)
        self.emergency.start()
        self.activity.emit(time.strftime("%H:%M"), task[:80])
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["ANONYMIZED_TELEMETRY"] = "false"
        cmd = [sys.executable, "-u", os.path.join(HERE, "run_task.py")]
        if self.vision:
            cmd.append("--vision")
        cmd.append(task)
        try:
            self._proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                cwd=HERE, env=env)
        except Exception as exc:
            self.logLine.emit(f"Could not start: {exc}\n")
            self._finish()
            return
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        proc = self._proc
        for line in proc.stdout:
            self._lines.put(line)
        proc.wait()
        self._lines.put(None)

    def _drain(self):
        try:
            while True:
                line = self._lines.get_nowait()
                if line is None:
                    self._finish()
                    return
                self.logLine.emit(line)
                bubble = core.bubble_text_for_line(line)
                if bubble:
                    self.bubbleChanged.emit(bubble, True)
                    self.activity.emit(time.strftime("%H:%M"), bubble)
                spoken = core.speak_text_for_line(line)
                if spoken and self.voice_on:
                    self.voice.speak(spoken)
        except queue.Empty:
            pass

    def _finish(self):
        self._running = False
        self._voice_task = False
        self.emergency.stop()
        self.glowChanged.emit(False)
        self.statusChanged.emit("Agent Ready", "#00ff9d")
        self._set_state("listening" if self._live else "idle")
        QTimer.singleShot(3000, lambda: self.bubbleChanged.emit("", False))

    @Slot()
    def stop_task(self):
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass
        self.voice.stop_speaking()
        self.logLine.emit("Stopped by you.\n")

    # ----- voice -----
    def _on_speaking(self, speaking):
        if speaking:
            self._set_state("speaking")
        elif self._running:
            self._set_state("working")
        elif self._live:
            self._set_state("listening")
        else:
            self._set_state("idle")

    def _on_voice_status(self, text):
        self.logLine.emit(text + "\n")

    def _on_voice_text(self, text):
        self.logLine.emit(f"Heard: {text}\n")
        self.taskText.emit(text)
        self._voice_task = True
        if self.voice_on:
            self.voice.speak("On it.")
        self.run_task(text)

    @Slot()
    def toggle_talk(self):
        self.voice.toggle_listen()
        self._set_state("listening" if self.voice.recording else "idle")

    @Slot()
    def toggle_live(self):
        if self._live:
            self._live = False
            self.voice.barge_in = False
            self.voice.stop_speaking()
            self.liveChanged.emit(False)
            self._set_state("idle")
            self.bubbleChanged.emit("", False)
            return
        self._live = True
        self.voice.barge_in = True
        self.liveChanged.emit(True)
        self.logLine.emit("Live talk on. Just speak - talk over it "
                          "anytime to interrupt.\n")
        if self.voice_on:
            self.voice.speak("Hi, I am listening. What should I do?")
        threading.Thread(target=self._live_loop, daemon=True).start()

    def _live_loop(self):
        while self._live:
            while self._live and (self.voice.speaking or self._running):
                time.sleep(0.2)
            if not self._live:
                break
            QTimer.singleShot(0, lambda: self._set_state("listening"))
            QTimer.singleShot(
                0, lambda: self.bubbleChanged.emit("Listening...", True))
            text = self.voice.listen_once()
            if not self._live or not text:
                continue
            QTimer.singleShot(0, lambda t=text: self._on_voice_text(t))
            time.sleep(1)
            while self._live and (self._running or self.voice.speaking):
                time.sleep(0.3)

    # ----- settings -----
    @Slot(str)
    def save_key(self, key):
        key = (key or "").strip()
        if not key:
            return
        provider = "groq" if key.startswith("gsk_") else "google"
        keys = load_keys()
        keys[provider] = key
        save_keys(keys)
        self.keySaved.emit("Cloud key saved. Next task uses the "
                           "big cloud model.")
        self.footerChanged.emit(self._footer())

    @Slot(bool)
    def set_voice_on(self, on):
        self.voice_on = on

    @Slot(bool)
    def set_vision(self, on):
        self.vision = on


QML = r'''
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Effects

ApplicationWindow {
    id: win
    width: 1180; height: 780
    minimumWidth: 980; minimumHeight: 640
    visible: true
    title: "DeskPilot - AI that runs your Windows"
    color: "#050a18"

    property string uiState: "idle"
    property string page: "Home"
    property bool live: false
    property color accent: uiState === "listening" ? "#00ff9d"
        : uiState === "speaking" ? "#66eaff" : "#00aaff"

    // ambient background glow
    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0; color: "#071228" }
            GradientStop { position: 0.55; color: "#050a18" }
            GradientStop { position: 1; color: "#04060f" }
        }
    }
    Rectangle {
        width: 700; height: 700; radius: 350
        x: win.width - 420; y: -380
        color: "#0a2a66"; opacity: 0.35
        layer.enabled: true
        layer.effect: MultiEffect { blurEnabled: true; blur: 1.0; blurMax: 120 }
    }

    RowLayout {
        anchors.fill: parent
        spacing: 0

        // ---------- sidebar ----------
        Rectangle {
            Layout.preferredWidth: 216
            Layout.fillHeight: true
            color: "#070d1f"
            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 18
                spacing: 6
                RowLayout {
                    spacing: 10
                    Orb { size: 42; state: win.uiState }
                    Text { text: "DeskPilot"; color: "#e6f1ff"
                           font.pixelSize: 19; font.bold: true
                           font.family: "Segoe UI" }
                }
                Item { Layout.preferredHeight: 22 }
                NavButton { label: "Home"; glyph: "⌂"; active: win.page === "Home"
                            onClicked: win.page = "Home" }
                NavButton { label: "Settings"; glyph: "⚙"; active: win.page === "Settings"
                            onClicked: win.page = "Settings" }
                NavButton { label: "Shortcuts"; glyph: "⚡"; active: win.page === "Shortcuts"
                            onClicked: win.page = "Shortcuts" }
                NavButton { label: "About"; glyph: "ⓘ"; active: win.page === "About"
                            onClicked: win.page = "About" }
                Item { Layout.fillHeight: true }
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 74; radius: 16
                    color: "#0a1428"; border.color: "#16305c"; border.width: 1
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 14; spacing: 3
                        RowLayout {
                            spacing: 8
                            Rectangle { id: statusDot; width: 10; height: 10
                                        radius: 5; color: "#00ff9d" }
                            Text { id: statusText; text: "Agent Ready"
                                   color: "#e6f1ff"; font.pixelSize: 14
                                   font.family: "Segoe UI" }
                        }
                        Text { text: "On your command"; color: "#7a8aa0"
                               font.pixelSize: 12; font.family: "Segoe UI" }
                    }
                }
            }
        }

        // ---------- pages ----------
        StackLayout {
            Layout.fillWidth: true; Layout.fillHeight: true
            currentIndex: win.page === "Home" ? 0 : win.page === "Settings" ? 1
                          : win.page === "Shortcuts" ? 2 : 3

            // HOME
            ColumnLayout {
                spacing: 0
                Item { Layout.preferredHeight: 26 }
                Orb { size: 262; state: win.uiState
                      Layout.alignment: Qt.AlignHCenter }
                Text { text: "How can I help you today?"
                       color: "#e6f1ff"; font.pixelSize: 30
                       font.family: "Segoe UI"
                       Layout.alignment: Qt.AlignHCenter
                       Layout.topMargin: 6 }
                Item { Layout.preferredHeight: 26 }
                Rectangle {
                    Layout.fillWidth: true
                    Layout.leftMargin: 44; Layout.rightMargin: 44
                    implicitHeight: 66; radius: 33
                    color: "#0a1428"; border.color: win.accent; border.width: 2
                    Behavior on border.color { ColorAnimation { duration: 400 } }
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 10; anchors.rightMargin: 10
                        spacing: 8
                        RoundBtn { glyph: "🎤"; onClicked: backend.toggle_talk() }
                        TextField {
                            id: taskField
                            Layout.fillWidth: true
                            placeholderText: "Type a command or speak..."
                            placeholderTextColor: "#7a8aa0"
                            color: "#e6f1ff"; font.pixelSize: 16
                            font.family: "Segoe UI"
                            background: Rectangle { color: "transparent" }
                            onAccepted: { backend.run_task(text); text = "" }
                        }
                        RoundBtn { glyph: "➤"
                                   onClicked: { backend.run_task(taskField.text)
                                                taskField.text = "" } }
                    }
                }
                RowLayout {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.topMargin: 14; spacing: 10
                    PillBtn { id: liveBtn; label: win.live ? "Live: ON" : "Live talk"
                              fg: win.live ? "#050a18" : "#00ff9d"
                              bg: win.live ? "#00ff9d" : "#0a1428"
                              onClicked: backend.toggle_live() }
                    PillBtn { label: "Stop"; fg: "#ff3355"; bg: "#0a1428"
                              onClicked: backend.stop_task() }
                    CheckBox { id: visionBox; text: "Vision"
                               onToggled: backend.set_vision(checked)
                               contentItem: Text { text: visionBox.text
                                   color: "#7a8aa0"; font.pixelSize: 14
                                   leftPadding: visionBox.indicator.width + 6
                                   verticalAlignment: Text.AlignVCenter } }
                }
                Rectangle {
                    Layout.fillWidth: true; Layout.fillHeight: true
                    Layout.margins: 44; Layout.topMargin: 18
                    radius: 20; color: "#0a1428"
                    border.color: "#16305c"; border.width: 1
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 20; spacing: 8
                        RowLayout {
                            Text { text: "Activity"; color: "#e6f1ff"
                                   font.pixelSize: 17; font.bold: true
                                   font.family: "Segoe UI" }
                            Item { Layout.fillWidth: true }
                            PillBtn { label: "Clear"; fg: "#7a8aa0"; bg: "#0d1a33"
                                      onClicked: activityModel.clear() }
                        }
                        ListView {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            model: ListModel { id: activityModel }
                            spacing: 10; clip: true
                            delegate: RowLayout {
                                spacing: 14; width: ListView.view.width
                                Rectangle { width: 9; height: 9; radius: 4.5
                                            color: index % 4 === 0 ? "#00ff9d"
                                                : index % 4 === 1 ? "#00d4ff"
                                                : index % 4 === 2 ? "#b388ff" : "#0088ff" }
                                Text { text: when; color: "#7a8aa0"
                                       font.pixelSize: 14; font.family: "Segoe UI" }
                                Text { text: what; color: "#e6f1ff"
                                       font.pixelSize: 14; font.family: "Segoe UI"
                                       Layout.fillWidth: true; elide: Text.ElideRight }
                            }
                        }
                    }
                }
            }

            // SETTINGS
            ColumnLayout {
                spacing: 14
                Text { text: "Settings"; color: "#e6f1ff"; font.pixelSize: 28
                       font.bold: true; font.family: "Segoe UI"
                       Layout.leftMargin: 44; Layout.topMargin: 30 }
                RowLayout {
                    Layout.leftMargin: 44; Layout.rightMargin: 44; spacing: 10
                    Text { text: "Cloud key:"; color: "#7a8aa0"
                           font.pixelSize: 15; font.family: "Segoe UI" }
                    TextField {
                        id: keyField; Layout.fillWidth: true
                        echoMode: TextInput.Password
                        placeholderText: "Paste free Gemini or Groq key"
                        placeholderTextColor: "#7a8aa0"
                        color: "#e6f1ff"; font.pixelSize: 15
                        background: Rectangle { radius: 14; color: "#0a1428"
                                                border.color: "#16305c" }
                        onAccepted: backend.save_key(text)
                    }
                    PillBtn { label: "Save key"; fg: "#00d4ff"; bg: "#0a1428"
                              onClicked: backend.save_key(keyField.text) }
                }
                Text { id: keyStatus; text: ""; color: "#00ff9d"
                       font.pixelSize: 14; Layout.leftMargin: 44 }
                CheckBox { id: voiceBox; text: "Voice replies"; checked: true
                           Layout.leftMargin: 44
                           onToggled: backend.set_voice_on(checked)
                           contentItem: Text { text: voiceBox.text
                               color: "#7a8aa0"; font.pixelSize: 15
                               leftPadding: voiceBox.indicator.width + 6
                               verticalAlignment: Text.AlignVCenter } }
                Text { id: footerText; text: backend.footer()
                       color: "#7a8aa0"; font.pixelSize: 13
                       Layout.leftMargin: 44; wrapMode: Text.WordWrap
                       Layout.fillWidth: true; Layout.rightMargin: 44 }
                Rectangle {
                    Layout.fillWidth: true; Layout.fillHeight: true
                    Layout.margins: 44; radius: 16; color: "#0a1428"
                    border.color: "#16305c"; border.width: 1
                    ScrollView {
                        anchors.fill: parent; anchors.margins: 14
                        TextArea { id: logArea; readOnly: true
                                   color: "#e6f1ff"; font.pixelSize: 13
                                   font.family: "Consolas"
                                   background: Rectangle { color: "transparent" } }
                    }
                }
            }

            // SHORTCUTS
            ColumnLayout {
                spacing: 12
                Text { text: "Shortcuts"; color: "#e6f1ff"; font.pixelSize: 28
                       font.bold: true; font.family: "Segoe UI"
                       Layout.leftMargin: 44; Layout.topMargin: 30 }
                Repeater {
                    model: [
                        ["Open Notepad and type hello", "open notepad and type hello"],
                        ["Word page about APJ Abdul Kalam", "open microsoft word and write total page about apj abdul kalam"],
                        ["WhatsApp message", "open whatsapp and message to jashwanth hi"],
                        ["Chrome search", "open chrome and search for the weather in Hyderabad"],
                        ["Calculator", "open calculator"]
                    ]
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.leftMargin: 44; Layout.rightMargin: 44
                        implicitHeight: 56; radius: 16; color: "#0a1428"
                        border.color: "#16305c"; border.width: 1
                        Text { text: modelData[0]; color: "#e6f1ff"
                               font.pixelSize: 15; font.family: "Segoe UI"
                               anchors.verticalCenter: parent.verticalCenter
                               x: 20 }
                        MouseArea { anchors.fill: parent
                            onClicked: { taskField.text = modelData[1]
                                         win.page = "Home" } }
                    }
                }
                Item { Layout.fillHeight: true }
            }

            // ABOUT
            ColumnLayout {
                spacing: 14
                Text { text: "About DeskPilot"; color: "#e6f1ff"
                       font.pixelSize: 28; font.bold: true
                       font.family: "Segoe UI"
                       Layout.leftMargin: 44; Layout.topMargin: 30 }
                Text {
                    Layout.leftMargin: 44; Layout.rightMargin: 44
                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                    color: "#7a8aa0"; font.pixelSize: 15
                    font.family: "Segoe UI"; lineHeight: 1.5
                    text: "AI that runs your Windows. It reads the screen as text, "
                        + "clicks and types with your cursor, talks and listens "
                        + "live, and shows a blue frame while it is in control. "
                        + "Press Esc anytime to take back control.\n\n"
                        + "Built on Windows-Use (MIT) by Jeomon George. "
                        + "Brain: Gemini free tier with automatic fallback, "
                        + "or local Ollama."
                }
                Item { Layout.fillHeight: true }
            }
        }
    }

    // ---------- floating ball ----------
    Window {
        id: ballWin
        width: 110; height: 110
        visible: true
        flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        color: "transparent"
        x: Screen.width - 150; y: Screen.height - 190
        Orb { size: 110; state: win.uiState; anchors.centerIn: parent }
        MouseArea {
            anchors.fill: parent
            property point start
            property bool moved: false
            onPressed: { start = Qt.point(mouseX, mouseY); moved = false }
            onPositionChanged: {
                var dx = mouseX - start.x, dy = mouseY - start.y
                if (Math.abs(dx) + Math.abs(dy) > 5) moved = true
                if (moved) { ballWin.x += dx; ballWin.y += dy }
            }
            onReleased: if (!moved) backend.toggle_live()
        }
    }

    // ---------- blue control frame ----------
    Window {
        id: glowWin
        visible: false
        flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
               | Qt.Tool | Qt.WindowTransparentForInput
        color: "transparent"
        x: 0; y: 0; width: Screen.width; height: Screen.height
        Rectangle {
            anchors.fill: parent; color: "transparent"
            border.color: "#0088ff"; border.width: 5
            Rectangle { anchors.fill: parent; anchors.margins: 5
                        color: "transparent"; border.color: "#00d4ff"
                        border.width: 2; opacity: glowPulse.opacity }
            SequentialAnimation on opacity {
                loops: Animation.Infinite
                NumberAnimation { from: 1; to: 0.55; duration: 700 }
                NumberAnimation { from: 0.55; to: 1; duration: 700 }
            }
        }
        Rectangle {
            id: glowPulse; anchors.fill: parent; color: "transparent"
            border.color: "#66eaff"; border.width: 1
            SequentialAnimation on opacity {
                loops: Animation.Infinite
                NumberAnimation { from: 0.2; to: 0.9; duration: 700 }
                NumberAnimation { from: 0.9; to: 0.2; duration: 700 }
            }
        }
        Rectangle {
            anchors.top: parent.top; anchors.topMargin: 12
            anchors.horizontalCenter: parent.horizontalCenter
            width: glowLabel.implicitWidth + 36; height: 38; radius: 19
            color: "#0a1428"; border.color: "#00aaff"; border.width: 1
            Text { id: glowLabel; anchors.centerIn: parent
                   text: "DESKPILOT IS CONTROLLING - press Esc to stop"
                   color: "#66eaff"; font.pixelSize: 14; font.bold: true
                   font.family: "Segoe UI" }
        }
    }

    // ---------- speech bubble ----------
    Window {
        id: bubbleWin
        width: 640; height: 110
        visible: false
        flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
               | Qt.Tool | Qt.WindowTransparentForInput
        color: "transparent"
        x: (Screen.width - width) / 2; y: 56
        Rectangle {
            anchors.fill: parent; anchors.margins: 8; radius: 26
            color: "#0d1a33"; border.color: win.accent; border.width: 2
            RowLayout {
                anchors.fill: parent; anchors.margins: 20; spacing: 16
                Orb { size: 58; state: win.uiState }
                Text { id: bubbleText; text: ""; color: "#e6f1ff"
                       font.pixelSize: 19; font.family: "Segoe UI"
                       Layout.fillWidth: true; wrapMode: Text.WordWrap }
            }
        }
    }

    Connections {
        target: backend
        function onActivity(when, what) {
            activityModel.insert(0, { when: when, what: what })
            while (activityModel.count > 8) activityModel.remove(8)
        }
        function onLogLine(line) { logArea.text += line }
        function onStatusChanged(text, colour) {
            statusText.text = text; statusDot.color = colour
        }
        function onStateChanged(state) { win.uiState = state }
        function onBubbleChanged(text, show) {
            bubbleText.text = text; bubbleWin.visible = show
        }
        function onGlowChanged(show) { glowWin.visible = show }
        function onLiveChanged(on) { win.live = on }
        function onFooterChanged(text) { footerText.text = text }
        function onKeySaved(text) { keyStatus.text = text; keyField.text = "" }
        function onTaskText(text) { taskField.text = text }
    }
}
'''

ORB_QML = r'''
import QtQuick
import QtQuick.Effects

Item {
    id: orb
    property int size: 300
    property string state: "idle"
    width: size; height: size

    property color cEdge: state === "listening" ? "#005a3c" : "#00288c"
    property color cMid: state === "listening" ? "#00c882"
        : state === "speaking" ? "#00b4ff" : "#0082ff"
    property color cCore: state === "listening" ? "#96ffd2" : "#6ee6ff"
    property color cTint: state === "listening" ? "#00a0ff" : "#783cff"
    Behavior on cMid { ColorAnimation { duration: 500 } }
    Behavior on cCore { ColorAnimation { duration: 500 } }

    // glow
    Rectangle {
        anchors.centerIn: parent
        width: orb.size * 0.86; height: width; radius: width / 2
        color: orb.cMid; opacity: 0.5
        layer.enabled: true
        layer.effect: MultiEffect { blurEnabled: true; blur: 1.0; blurMax: 90 }
        SequentialAnimation on scale {
            loops: Animation.Infinite
            NumberAnimation { from: 1; to: 1.12; duration: 1600
                              easing.type: Easing.InOutSine }
            NumberAnimation { from: 1.12; to: 1; duration: 1600
                              easing.type: Easing.InOutSine }
        }
    }
    // orbit rings
    Repeater {
        model: [0.92, 1.0]
        Rectangle {
            anchors.centerIn: parent
            width: orb.size * modelData; height: width; radius: width / 2
            color: "transparent"; border.color: orb.cMid
            border.width: 1.5; opacity: 0.35 - index * 0.15
            SequentialAnimation on scale {
                loops: Animation.Infinite
                NumberAnimation { from: 1; to: 1.03; duration: 2200
                                  easing.type: Easing.InOutSine }
                NumberAnimation { from: 1.03; to: 1; duration: 2200
                                  easing.type: Easing.InOutSine }
            }
        }
    }
    // sphere
    Rectangle {
        id: sphere
        anchors.centerIn: parent
        width: orb.size * 0.68; height: width; radius: width / 2
        gradient: Gradient {
            GradientStop { position: 0; color: orb.cCore }
            GradientStop { position: 0.45; color: orb.cMid }
            GradientStop { position: 1; color: orb.cEdge }
        }
        // purple pool
        Rectangle {
            width: parent.width * 0.75; height: width; radius: width / 2
            x: -parent.width * 0.18; y: parent.height * 0.42
            color: orb.cTint; opacity: 0.55
            layer.enabled: true
            layer.effect: MultiEffect { blurEnabled: true; blur: 1.0; blurMax: 60 }
        }
        // wave
        Canvas {
            id: wave
            anchors.fill: parent
            property real phase: 0
            NumberAnimation on phase {
                from: 0; to: Math.PI * 2; duration: 2600
                loops: Animation.Infinite
            }
            onPhaseChanged: requestPaint()
            onPaint: {
                var ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                ctx.save()
                ctx.beginPath()
                ctx.arc(width/2, height/2, width/2, 0, Math.PI*2)
                ctx.clip()
                ctx.beginPath()
                var amp = orb.state === "speaking" || orb.state === "listening"
                          ? height * 0.10 : height * 0.06
                for (var x = 0; x <= width; x += 4) {
                    var y = height/2 + amp * Math.sin(x / (width*0.30) + phase)
                    if (x === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
                }
                for (var x2 = width; x2 >= 0; x2 -= 4) {
                    var t = 1 - Math.pow((x2 - width/2) / (width/2), 2)
                    var thick = height * 0.11 * Math.sqrt(Math.max(t, 0))
                    var y2 = height/2 + amp * Math.sin(x2 / (width*0.30) + phase) + thick
                    ctx.lineTo(x2, y2)
                }
                ctx.closePath()
                ctx.fillStyle = "rgba(190,240,255,0.55)"
                ctx.fill()
                ctx.restore()
            }
        }
        // specular highlight
        Rectangle {
            width: parent.width * 0.34; height: parent.height * 0.20
            radius: height / 2
            x: parent.width * 0.16; y: parent.height * 0.10
            color: "#ffffff"; opacity: 0.35
            layer.enabled: true
            layer.effect: MultiEffect { blurEnabled: true; blur: 1.0; blurMax: 40 }
        }
        border.color: "#bdf3ff"; border.width: 1
    }
}
'''

COMPONENTS_QML = {
    "NavButton": r'''
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Button {
    id: btn
    property string label: ""
    property string glyph: ""
    property bool active: false
    Layout.fillWidth: true
    implicitHeight: 50
    background: Rectangle {
        radius: 14
        color: btn.active ? "#123a7a" : btn.hovered ? "#0d1a33" : "transparent"
        border.color: btn.active ? "#0088ff" : "transparent"; border.width: 1
        Behavior on color { ColorAnimation { duration: 200 } }
    }
    contentItem: RowLayout {
        spacing: 12
        Text { text: btn.glyph; color: btn.active ? "#66eaff" : "#7a8aa0"
               font.pixelSize: 18; Layout.leftMargin: 14 }
        Text { text: btn.label; color: btn.active ? "#e6f1ff" : "#9db2cc"
               font.pixelSize: 15; font.family: "Segoe UI" }
        Item { Layout.fillWidth: true }
    }
}
''',
    "RoundBtn": r'''
import QtQuick
import QtQuick.Controls

Button {
    id: btn
    property string glyph: ""
    implicitWidth: 48; implicitHeight: 48
    background: Rectangle {
        radius: 24; color: btn.hovered ? "#16305c" : "#0d1a33"
        Behavior on color { ColorAnimation { duration: 200 } }
    }
    contentItem: Text {
        text: btn.glyph; color: "#e6f1ff"; font.pixelSize: 18
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
    }
}
''',
    "PillBtn": r'''
import QtQuick
import QtQuick.Controls

Button {
    id: btn
    property string label: ""
    property color fg: "#e6f1ff"
    property color bg: "#0a1428"
    implicitHeight: 42
    leftPadding: 22; rightPadding: 22
    background: Rectangle {
        radius: 21; color: btn.bg
        border.color: "#16305c"; border.width: 1
        Behavior on color { ColorAnimation { duration: 250 } }
    }
    contentItem: Text {
        text: btn.label; color: btn.fg; font.pixelSize: 14
        font.family: "Segoe UI"
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
    }
}
''',
}


def main():
    app = QGuiApplication(sys.argv)
    app.setApplicationName("DeskPilot")
    backend = Backend()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("backend", backend)
    # Register inline components as types via a temp import path.
    import tempfile

    qml_dir = tempfile.mkdtemp(prefix="deskpilot-qml-")
    with open(os.path.join(qml_dir, "Orb.qml"), "w",
              encoding="utf-8") as fh:
        fh.write(ORB_QML)
    for name, src in COMPONENTS_QML.items():
        with open(os.path.join(qml_dir, name + ".qml"), "w",
                  encoding="utf-8") as fh:
            fh.write(src)
    engine.addImportPath(qml_dir)
    engine.loadData(QML.encode("utf-8"), QUrl.fromLocalFile(
        os.path.join(qml_dir, "main.qml")))
    if not engine.rootObjects():
        print("DeskPilot Qt UI failed to load.")
        return 1
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
