"""DeskPilot - the product face.

A small dark JARVIS-style window: type a task, press Run, watch the
agent work in the log. Stop really stops it.

How it works: the window runs run_task.py (same folder) in a worker
process and streams its output live into the log. Stop kills the worker
process, so no more clicks happen after you press it. The agent itself
has no stop button of its own - this window is what provides one.

Runs on Windows only (Windows-Use needs Windows UI Automation).
Standard library only: tkinter + subprocess.
"""
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import scrolledtext

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "run_task.py")

BG = "#05080f"
PANEL = "#0a0f1a"
CYAN = "#00d4ff"
GREEN = "#00ff9d"
RED = "#ff3355"
TEXT = "#e6f1ff"
MUTED = "#7a8aa0"
FONT = ("Consolas", 11)
FONT_BIG = ("Consolas", 20, "bold")


class GlowOverlay:
    """Blue glow border around the screen while DeskPilot is in control.

    Four thin glowing strips hug the screen edges, like the frame
    Gemini shows when it takes over, plus a small label. The strips
    never cover the middle of the screen, so your clicks always land
    on your apps - the glow can never lock you out.
    """

    # Outer to inner: deep blue fading up to bright cyan.
    SHADES = ("#0033aa", "#0055ff", "#0088ff", "#00aaff",
              "#00ccff", "#66eaff")
    THICK = 28

    def __init__(self, root):
        self.root = root
        self.wins = []
        self._lines = []  # (canvas, item, shade index)
        self._pulse_job = None
        self._phase = 0

    @property
    def win(self):
        return self.wins[0] if self.wins else None

    def show(self):
        if self.wins:
            return True
        try:
            self._build()
        except Exception:
            self.hide()  # the glow must never break a task
            return False
        self._pulse()
        return True

    def hide(self):
        if self._pulse_job is not None:
            try:
                self.root.after_cancel(self._pulse_job)
            except Exception:
                pass
            self._pulse_job = None
        for win in self.wins:
            try:
                win.destroy()
            except Exception:
                pass
        self.wins = []
        self._lines = []

    def _strip(self, x, y, w, h, horizontal):
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.attributes("-topmost", True)
        win.configure(bg=self.SHADES[0])
        canvas = tk.Canvas(win, bg=self.SHADES[0], highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        for i, shade in enumerate(self.SHADES):
            off = i * 4 + 2
            if horizontal:
                item = canvas.create_line(0, off, w, off, fill=shade, width=4)
            else:
                item = canvas.create_line(off, 0, off, h, fill=shade, width=4)
            self._lines.append((canvas, item, i))
        if sys.platform == "win32":
            self._click_through(win)
        self.wins.append(win)

    def _build(self):
        probe = tk.Toplevel(self.root)
        width = probe.winfo_screenwidth()
        height = probe.winfo_screenheight()
        probe.destroy()
        t = self.THICK
        self._strip(0, 0, width, t, True)             # top
        self._strip(0, height - t, width, t, True)    # bottom
        self._strip(0, t, t, height - 2 * t, False)   # left
        self._strip(width - t, t, t, height - 2 * t, False)  # right
        label = tk.Toplevel(self.root)
        label.overrideredirect(True)
        label.attributes("-topmost", True)
        label.configure(bg="#05080f")
        tk.Label(label,
                 text="  DESKPILOT IS CONTROLLING - press Esc to stop  ",
                 font=("Consolas", 11, "bold"), fg="#00d4ff",
                 bg="#05080f").pack()
        label.update_idletasks()
        label.geometry(f"+{(width - label.winfo_reqwidth()) // 2}+{t + 4}")
        if sys.platform == "win32":
            self._click_through(label)
        self.wins.append(label)

    @staticmethod
    def _click_through(win):
        """Windows: let clicks pass through, never steal focus."""
        try:
            import ctypes

            hwnd = win.winfo_id()
            user32 = ctypes.windll.user32
            get_long = getattr(user32, "GetWindowLongPtrW",
                               user32.GetWindowLongW)
            set_long = getattr(user32, "SetWindowLongPtrW",
                               user32.SetWindowLongW)
            style = get_long(hwnd, -20)  # GWL_EXSTYLE
            # WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE
            set_long(hwnd, -20, style | 0x20 | 0x80000 | 0x8000000)
        except Exception:
            pass

    def _pulse(self):
        if not self.wins:
            return
        self._phase = (self._phase + 1) % len(self.SHADES)
        try:
            for canvas, item, i in self._lines:
                shade = self.SHADES[(i + self._phase) % len(self.SHADES)]
                canvas.itemconfigure(item, fill=shade)
            # Stay above maximized apps: re-raise about once a second.
            if self._phase == 0:
                for win in self.wins:
                    win.attributes("-topmost", True)
                    win.lift()
        except Exception:
            pass
        self._pulse_job = self.root.after(90, self._pulse)


class EmergencyStop:
    """Global Esc key while a task runs: take back control instantly.

    Registers a system-wide Esc hotkey only while DeskPilot is
    working, so you can stop it from anywhere, whatever has focus.
    """

    def __init__(self, root, on_stop):
        self.root = root
        self.on_stop = on_stop
        self._thread = None
        self._thread_id = None

    def start(self):
        if sys.platform != "win32" or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        if self._thread_id is not None:
            try:
                import ctypes

                # WM_QUIT ends the hotkey thread's message loop.
                ctypes.windll.user32.PostThreadMessageW(
                    self._thread_id, 0x0012, 0, 0)
            except Exception:
                pass
        self._thread = None
        self._thread_id = None

    def _run(self):
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
            if not user32.RegisterHotKey(None, 1, 0, 0x1B):  # plain Esc
                return
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    self.root.after(0, self.on_stop)
            user32.UnregisterHotKey(None, 1)
        except Exception:
            pass


def bubble_text_for_line(line):
    """What the floating bubble should say for one log line, or None."""
    text = line.strip()
    if not text:
        return None
    if "Thinking:" in text:
        return text.split("Thinking:", 1)[1].strip()[:110]
    if "Tool Call:" in text:
        call = text.split("Tool Call:", 1)[1].strip()
        if call.startswith("App(") and "name=" in call:
            name = call.split("name=", 1)[1].split(")")[0].strip()
            name = name.split(",")[0].strip()
            if "switch" in call:
                return f"Switching to {name}..."
            return f"Opening {name} for you..."
        if call.startswith("Click"):
            return "Clicking for you..."
        if call.startswith("Type") or call.startswith("Multi"):
            return "Typing for you..."
        if "ctrl+v" in call:
            return "Pasting for you..."
        if call.startswith("Shortcut"):
            return "Using a shortcut..."
        if call.startswith("Scroll"):
            return "Scrolling..."
        if call.startswith("Drag"):
            return "Dragging..."
        if call.startswith("Shell"):
            return "Running a command..."
        return "Working on it..."
    if "Final Answer:" in text:
        return text.split("Final Answer:", 1)[1].strip()[:140]
    if text.startswith("Opened ") or text.startswith("Typed"):
        return text[:110]
    if text == "Done.":
        return "Done."
    if "Could not finish" in text or "Agent stopped with an error" in text:
        return "Something went wrong. Check the DeskPilot window."
    return None


def speak_text_for_line(line):
    """Lines worth saying out loud, or None. Kept short on purpose."""
    text = line.strip()
    if "Final Answer:" in text:
        return text.split("Final Answer:", 1)[1].strip()
    if text.startswith("Opened ") or text.startswith("Typed"):
        return text
    if text == "Done.":
        return "Done."
    if "Could not finish" in text:
        return "Sorry, I could not finish that task."
    return None


class StatusBubble:
    """Floating glass bubble at the top of the screen.

    Shows what DeskPilot is doing right now, Gemini-style: a glowing
    orb, a voice waveform, and one short line of text. Click-through,
    never takes focus, never covers the middle of your work.
    """

    W, H = 680, 150

    def __init__(self, root):
        self.root = root
        self.win = None
        self._anim_job = None
        self._tick = 0

    def show(self, text="Working on it..."):
        if self.win is None:
            try:
                self._build()
            except Exception:
                self.win = None
                return
            self._animate()
        self.set_text(text)

    def hide(self):
        if self._anim_job is not None:
            try:
                self.root.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None

    def set_text(self, text):
        if self.win is None or not text:
            return
        try:
            self._canvas.itemconfigure(self._text_id, text=text)
        except Exception:
            pass

    def _build(self):
        win = tk.Toplevel(self.root)
        self.win = win
        width = win.winfo_screenwidth()
        win.overrideredirect(True)
        win.geometry(f"{self.W}x{self.H}+{(width - self.W) // 2}+28")
        win.attributes("-topmost", True)
        key = "#010203"  # colour made see-through on Windows
        win.configure(bg=key)
        if sys.platform == "win32":
            try:
                win.attributes("-transparentcolor", key)
            except Exception:
                pass
        canvas = tk.Canvas(win, width=self.W, height=self.H, bg=key,
                           highlightthickness=0)
        canvas.pack()
        self._canvas = canvas
        # Orb: glowing rings with a four-point sparkle.
        cx, cy = 70, 62
        for r, shade in ((46, "#0033aa"), (36, "#0066ff"), (26, "#00d4ff")):
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r,
                               outline=shade, width=2)
        star = []
        for dx, dy in ((0, -20), (5, -5), (20, 0), (5, 5),
                       (0, 20), (-5, 5), (-20, 0), (-5, -5)):
            star += [cx + dx, cy + dy]
        canvas.create_polygon(star, fill="#4dd8ff", outline="#bdf3ff")
        # Bubble: rounded glass panel with a little tail.
        x0, y0, x1, y1, r = 140, 22, self.W - 12, 104, 26
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r,
               x1, y1 - r, x1, y1, x1 - r, y1, x0 + 70, y1,
               x0 + 46, y1 + 20, x0 + 40, y1, x0 + r, y1,
               x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        canvas.create_polygon(pts, smooth=True, fill="#0a1626",
                              outline="#00aaff", width=2)
        # Waveform bars inside the bubble.
        self._bars = []
        for i in range(5):
            bx = x0 + 30 + i * 13
            bar = canvas.create_line(bx, 52, bx, 74, fill="#00d4ff",
                                     width=5, capstyle="round")
            self._bars.append((bar, bx))
        self._text_id = canvas.create_text(
            x0 + 110, 63, anchor="w", width=self.W - x0 - 140,
            text="Working on it...", fill="#e6f1ff",
            font=("Segoe UI", 15))
        if sys.platform == "win32":
            GlowOverlay._click_through(win)

    def _animate(self):
        if self.win is None:
            return
        self._tick += 1
        try:
            import math

            for i, (bar, bx) in enumerate(self._bars):
                h = 8 + 10 * abs(math.sin(self._tick / 3 + i * 1.1))
                self._canvas.coords(bar, bx, 63 - h, bx, 63 + h)
        except Exception:
            pass
        self._anim_job = self.root.after(90, self._animate)


class Voice:
    """Live two-way voice, like Gemini: talk, interrupt, reply.

    Listening uses faster-whisper on this laptop with silence
    detection, so you just speak and stop. Speaking uses a natural
    Microsoft voice; if you start talking while it speaks, it stops
    and listens (barge-in). Every part is optional: if the voice
    packages are missing, DeskPilot says so and text mode works.
    """

    def __init__(self, root, on_text, on_status):
        self.root = root
        self.on_text = on_text
        self.on_status = on_status
        self.on_speaking = None  # optional callback(bool)
        self._recording = False
        self._frames = []
        self._stream = None
        self._model = None
        self._speak_queue = queue.Queue()
        self._speaking = False
        self._stop_speak = threading.Event()
        self.barge_in = False  # monitor mic while speaking
        threading.Thread(target=self._speak_loop, daemon=True).start()

    @property
    def speaking(self):
        return self._speaking

    # ----- listening (push-to-talk) -----
    def toggle_listen(self):
        if self._recording:
            self._stop_listen()
        else:
            self._start_listen()

    @property
    def recording(self):
        return self._recording

    def _start_listen(self):
        try:
            import sounddevice as sd
        except Exception:
            self.on_status("Voice packages are not installed. Run "
                           "start-deskpilot.bat once to add them.")
            return
        self.stop_speaking()
        self._frames = []

        def callback(indata, frames, time_info, status):
            self._frames.append(indata.copy())

        try:
            self._stream = sd.InputStream(
                samplerate=16000, channels=1, dtype="float32",
                callback=callback)
            self._stream.start()
        except Exception as exc:
            self.on_status(f"Could not open the microphone: {exc}")
            return
        self._recording = True
        self.on_status("Listening... speak, then press Talk again.")

    def _stop_listen(self):
        self._recording = False
        try:
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
        except Exception:
            pass
        self._stream = None
        self.on_status("Hearing you... turning speech into text.")
        threading.Thread(target=self._transcribe_and_deliver,
                         daemon=True).start()

    def _transcribe_frames(self, frames):
        import numpy as np
        from faster_whisper import WhisperModel

        if self._model is None:
            self.on_status("Loading the voice model, one time...")
            self._model = WhisperModel("base", device="auto",
                                       compute_type="int8")
        if not frames:
            return ""
        audio = np.concatenate(frames, axis=0).flatten()
        segments, _info = self._model.transcribe(audio, language="en")
        return " ".join(seg.text.strip() for seg in segments).strip()

    def _transcribe_and_deliver(self):
        try:
            text = self._transcribe_frames(self._frames)
        except Exception as exc:
            self.on_status(f"Voice failed: {exc}")
            return
        if text:
            self.root.after(0, lambda: self.on_text(text))
        else:
            self.on_status("I did not catch that. Try again.")

    # ----- listening (live: speak, pause, done) -----
    def listen_once(self, wait_seconds=25):
        """Block until the user speaks and pauses. Returns text.

        Silence detection: recording starts when the mic hears a
        voice and ends after about 1.4 seconds of quiet, so the
        conversation flows without pressing anything.
        """
        import time as _time

        try:
            import sounddevice as sd
        except Exception:
            self.on_status("Voice packages are not installed. Run "
                           "start-deskpilot.bat once to add them.")
            return ""
        frames = []
        levels = []

        def callback(indata, n, time_info, status):
            frames.append(indata.copy())
            levels.append(float((indata ** 2).mean() ** 0.5))

        try:
            stream = sd.InputStream(samplerate=16000, channels=1,
                                    dtype="float32", callback=callback)
            stream.start()
        except Exception as exc:
            self.on_status(f"Could not open the microphone: {exc}")
            return ""
        self._recording = True
        started = None
        last_voice = None
        t0 = _time.time()
        try:
            while True:
                _time.sleep(0.1)
                now = _time.time()
                loud = levels and max(levels[-3:]) > 0.02
                if loud:
                    if started is None:
                        started = now
                    last_voice = now
                if started is None and now - t0 > wait_seconds:
                    return ""
                if started is not None and now - last_voice > 1.4:
                    break
                if started is not None and now - started > 30:
                    break
        finally:
            self._recording = False
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        try:
            return self._transcribe_frames(frames)
        except Exception as exc:
            self.on_status(f"Voice failed: {exc}")
            return ""

    # ----- speaking (interruptible) -----
    def speak(self, text):
        if text:
            self._speak_queue.put(text)

    def stop_speaking(self):
        """Stop talking right now and drop anything queued."""
        self._stop_speak.set()
        try:
            while True:
                self._speak_queue.get_nowait()
        except queue.Empty:
            pass
        if sys.platform == "win32":
            try:
                import ctypes

                winmm = ctypes.windll.winmm
                winmm.mciSendStringW("stop deskpilot_tts", None, 0, None)
                winmm.mciSendStringW("close deskpilot_tts", None, 0, None)
            except Exception:
                pass

    def _speak_loop(self):
        while True:
            text = self._speak_queue.get()
            self._stop_speak.clear()
            self._speaking = True
            if self.on_speaking:
                self.root.after(0, lambda: self.on_speaking(True))
            try:
                self._speak_once(text)
            except Exception:
                pass
            self._speaking = False
            if self.on_speaking:
                self.root.after(0, lambda: self.on_speaking(False))

    def _speak_once(self, text):
        # Natural voice first (needs internet), Windows voice fallback.
        try:
            import asyncio
            import os
            import tempfile

            import edge_tts

            path = os.path.join(tempfile.gettempdir(), "deskpilot-tts.mp3")

            async def _make():
                comm = edge_tts.Communicate(text, "en-IN-NeerjaNeural")
                await comm.save(path)

            asyncio.run(_make())
            if self._stop_speak.is_set():
                return
            if sys.platform == "win32" and self._play_mp3(path):
                return
        except Exception:
            pass
        if self._stop_speak.is_set():
            return
        try:
            import pyttsx3

            engine = pyttsx3.init()
            engine.setProperty("rate", 175)
            engine.say(text)
            engine.runAndWait()
            engine.stop()
        except Exception:
            pass

    def _play_mp3(self, path):
        """Play with barge-in: if the user starts talking, stop."""
        import time as _time

        try:
            import ctypes

            winmm = ctypes.windll.winmm
            winmm.mciSendStringW(
                f'open "{path}" type mpegvideo alias deskpilot_tts',
                None, 0, None)
            winmm.mciSendStringW("play deskpilot_tts", None, 0, None)
            monitor = None
            levels = []
            if self.barge_in:
                try:
                    import sounddevice as sd

                    def callback(indata, n, time_info, status):
                        levels.append(float((indata ** 2).mean() ** 0.5))

                    monitor = sd.InputStream(
                        samplerate=16000, channels=1, dtype="float32",
                        callback=callback)
                    monitor.start()
                except Exception:
                    monitor = None
            buf = ctypes.create_unicode_buffer(64)
            try:
                while True:
                    if self._stop_speak.is_set():
                        break
                    # Barge-in: sustained loud voice over the speaker.
                    if len(levels) >= 6 and \
                            sum(1 for v in levels[-6:] if v > 0.10) >= 5:
                        self.on_status("You interrupted - listening.")
                        break
                    winmm.mciSendStringW("status deskpilot_tts mode",
                                         buf, 64, None)
                    if buf.value != "playing":
                        break
                    _time.sleep(0.1)
            finally:
                if monitor is not None:
                    try:
                        monitor.stop()
                        monitor.close()
                    except Exception:
                        pass
                winmm.mciSendStringW("stop deskpilot_tts", None, 0, None)
                winmm.mciSendStringW("close deskpilot_tts", None, 0, None)
            return True
        except Exception:
            return False


def click_coords_for_line(line):
    """(x, y) when a log line is a mouse click/move, else None."""
    if "Tool Call:" not in line:
        return None
    call = line.split("Tool Call:", 1)[1].strip()
    if not call.startswith(("Click", "Move", "Drag")):
        return None
    m = re.search(r"loc=\[(\d+),\s*(\d+)\]", call)
    if not m:
        m = re.search(r"x=(\d+),\s*y=(\d+)", call)
    if not m:
        m = re.search(r"\((\d+),\s*(\d+)\)", call)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)))


class ClickRipple:
    """Expanding ring where DeskPilot clicks, so control is visible.

    Drawn from the agent's own log coordinates. Click-through and
    gone in half a second - it only shows, never blocks.
    """

    SIZE = 96

    def __init__(self, root):
        self.root = root
        self.win = None
        self._job = None
        self._radius = 0

    def show_at(self, x, y):
        self.hide()
        try:
            win = tk.Toplevel(self.root)
            self.win = win
            half = self.SIZE // 2
            win.overrideredirect(True)
            win.geometry(f"{self.SIZE}x{self.SIZE}+{x - half}+{y - half}")
            win.attributes("-topmost", True)
            key = "#010203"
            win.configure(bg=key)
            if sys.platform == "win32":
                try:
                    win.attributes("-transparentcolor", key)
                except Exception:
                    pass
                GlowOverlay._click_through(win)
            self._canvas = tk.Canvas(win, width=self.SIZE,
                                     height=self.SIZE, bg=key,
                                     highlightthickness=0)
            self._canvas.pack()
            self._ring = self._canvas.create_oval(
                half - 6, half - 6, half + 6, half + 6,
                outline="#00d4ff", width=3)
            self._dot = self._canvas.create_oval(
                half - 3, half - 3, half + 3, half + 3,
                fill="#4dd8ff", outline="")
            self._radius = 6
            self._grow()
        except Exception:
            self.hide()

    def _grow(self):
        if self.win is None:
            return
        self._radius += 6
        half = self.SIZE // 2
        if self._radius >= half - 2:
            self.hide()
            return
        try:
            r = self._radius
            self._canvas.coords(self._ring, half - r, half - r,
                                half + r, half + r)
        except Exception:
            self.hide()
            return
        self._job = self.root.after(45, self._grow)

    def hide(self):
        if self._job is not None:
            try:
                self.root.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None


class FloatingBall:
    """Gemini-style floating orb, always on screen.

    Click it to start or stop live talk. Drag it anywhere. Its
    colour shows the state: cyan idle, green listening, blue
    working, bright pulsing while speaking.
    """

    SIZE = 96
    COLORS = {"idle": "#00d4ff", "listening": "#00ff9d",
              "working": "#0088ff", "speaking": "#66eaff"}

    def __init__(self, root, on_click):
        self.root = root
        self.on_click = on_click
        self.win = None
        self.state = "idle"
        self._anim_job = None
        self._tick = 0
        self._drag = None
        try:
            self._build()
            self._animate()
        except Exception:
            self.win = None  # the ball must never break the app

    def _build(self):
        win = tk.Toplevel(self.root)
        self.win = win
        width = win.winfo_screenwidth()
        height = win.winfo_screenheight()
        win.overrideredirect(True)
        win.geometry(f"{self.SIZE}x{self.SIZE}"
                     f"+{width - self.SIZE - 36}+{height - self.SIZE - 90}")
        win.attributes("-topmost", True)
        key = "#010203"
        win.configure(bg=key)
        if sys.platform == "win32":
            try:
                win.attributes("-transparentcolor", key)
            except Exception:
                pass
        canvas = tk.Canvas(win, width=self.SIZE, height=self.SIZE,
                           bg=key, highlightthickness=0, cursor="hand2")
        canvas.pack()
        self._canvas = canvas
        c = self.SIZE // 2
        self._rings = []
        for r in (44, 36, 28):
            ring = canvas.create_oval(c - r, c - r, c + r, c + r,
                                      outline=self.COLORS["idle"], width=2)
            self._rings.append(ring)
        canvas.create_oval(c - 24, c - 24, c + 24, c + 24,
                           fill="#0a1626", outline="")
        star = []
        for dx, dy in ((0, -17), (4, -4), (17, 0), (4, 4),
                       (0, 17), (-4, 4), (-17, 0), (-4, -4)):
            star += [c + dx, c + dy]
        self._star = canvas.create_polygon(star, fill="#4dd8ff",
                                           outline="#bdf3ff")
        canvas.bind("<ButtonPress-1>", self._press)
        canvas.bind("<B1-Motion>", self._motion)
        canvas.bind("<ButtonRelease-1>", self._release)

    def _press(self, event):
        self._drag = (event.x_root, event.y_root,
                      self.win.winfo_x(), self.win.winfo_y(), False)

    def _motion(self, event):
        if not self._drag:
            return
        x0, y0, wx, wy, _moved = self._drag
        dx, dy = event.x_root - x0, event.y_root - y0
        if abs(dx) + abs(dy) > 5:
            self._drag = (x0, y0, wx, wy, True)
            self.win.geometry(f"+{wx + dx}+{wy + dy}")

    def _release(self, event):
        moved = self._drag[4] if self._drag else True
        self._drag = None
        if not moved and self.on_click:
            self.on_click()

    def set_state(self, state):
        self.state = state
        if self.win is None:
            return
        try:
            color = self.COLORS.get(state, self.COLORS["idle"])
            for ring in self._rings:
                self._canvas.itemconfigure(ring, outline=color)
            self._canvas.itemconfigure(self._star, fill=color)
        except Exception:
            pass

    def _animate(self):
        if self.win is None:
            return
        self._tick += 1
        try:
            import math

            c = self.SIZE // 2
            base = (44, 36, 28)
            amp = 3 if self.state in ("listening", "speaking") else 1
            for ring, r0 in zip(self._rings, base):
                r = r0 + amp * math.sin(self._tick / 4 + r0)
                self._canvas.coords(ring, c - r, c - r, c + r, c + r)
            if self._tick % 12 == 0:
                self.win.attributes("-topmost", True)
                self.win.lift()
        except Exception:
            pass
        self._anim_job = self.root.after(90, self._animate)


class DeskPilotApp:
    def __init__(self, root):
        self.root = root
        self.root.title("DeskPilot - AI that runs your Windows")
        self.root.configure(bg=BG)
        self.root.minsize(760, 560)
        self._proc = None
        self._lines = queue.Queue()
        self._running = False
        self._stopping = False
        self.glow = GlowOverlay(root)
        self.emergency = EmergencyStop(root, self.stop_task)
        self.bubble = StatusBubble(root)
        self.ripple = ClickRipple(root)
        self.voice = Voice(root, self._on_voice_text, self._on_voice_status)
        self.voice.on_speaking = self._on_speaking
        self._voice_task = False
        self._live = False
        self.ball = FloatingBall(root, self._toggle_live)

        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=16, pady=(14, 2))
        orb = tk.Canvas(header, width=54, height=54, bg=BG,
                        highlightthickness=0)
        orb.pack(side="left", padx=(0, 10))
        for r, shade in ((25, "#0055ff"), (19, "#00aaff"), (13, "#00d4ff")):
            orb.create_oval(27 - r, 27 - r, 27 + r, 27 + r,
                            outline=shade, width=2)
        star = []
        for dx, dy in ((0, -11), (3, -3), (11, 0), (3, 3),
                       (0, 11), (-3, 3), (-11, 0), (-3, -3)):
            star += [27 + dx, 27 + dy]
        orb.create_polygon(star, fill="#4dd8ff", outline="#bdf3ff")
        title_box = tk.Frame(header, bg=BG)
        title_box.pack(side="left")
        tk.Label(title_box, text="DESKPILOT", font=FONT_BIG, fg=CYAN,
                 bg=BG).pack(anchor="w")
        tk.Label(title_box, text="AI that runs your Windows",
                 font=("Consolas", 9), fg=MUTED, bg=BG).pack(anchor="w")
        self.status = tk.Label(header, text=" Ready ", font=FONT,
                               fg=GREEN, bg=PANEL)
        self.status.pack(side="right", ipady=4)

        tk.Label(root, text="Type a task, press Talk, or click the "
                 "floating ball for live conversation.",
                 font=FONT, fg=MUTED, bg=BG).pack(anchor="w", padx=16)

        task_row = tk.Frame(root, bg=BG)
        task_row.pack(fill="x", padx=16, pady=(12, 8))
        self.task = tk.Entry(task_row, font=FONT, bg=PANEL, fg=TEXT,
                             insertbackground=CYAN, relief="flat")
        self.task.pack(side="left", fill="x", expand=True, ipady=8)
        self.task.bind("<Return>", lambda e: self.run_task())
        self.talk_btn = tk.Button(task_row, text=" Talk ", font=FONT,
                                  bg=PANEL, fg=CYAN, relief="flat",
                                  activebackground=PANEL,
                                  activeforeground=CYAN,
                                  command=self._toggle_talk)
        self.talk_btn.pack(side="left", padx=(8, 0), ipady=6)
        self.live_btn = tk.Button(task_row, text=" Live talk ", font=FONT,
                                  bg=PANEL, fg=GREEN, relief="flat",
                                  activebackground=PANEL,
                                  activeforeground=GREEN,
                                  command=self._toggle_live)
        self.live_btn.pack(side="left", padx=(8, 0), ipady=6)
        self.vision = tk.BooleanVar(value=False)
        self.vision_box = tk.Checkbutton(
            task_row, text="Vision", font=FONT, variable=self.vision,
            bg=BG, fg=MUTED, activebackground=BG, activeforeground=TEXT,
            selectcolor=PANEL, relief="flat")
        self.vision_box.pack(side="left", padx=(8, 0))
        self.run_btn = tk.Button(task_row, text=" Run ", font=FONT,
                                 bg=CYAN, fg=BG, relief="flat",
                                 activebackground=CYAN,
                                 command=self.run_task)
        self.run_btn.pack(side="left", padx=(8, 0), ipady=6)
        self.stop_btn = tk.Button(task_row, text=" Stop ", font=FONT,
                                  bg=RED, fg="#ffffff", relief="flat",
                                  activebackground=RED,
                                  command=self.stop_task,
                                  state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0), ipady=6)

        # Cloud key: paste a free Groq/Gemini key once and DeskPilot
        # saves it to api_key.txt itself. The key stays on this laptop
        # only - it is never put in config.json (public on GitHub).
        key_row = tk.Frame(root, bg=BG)
        key_row.pack(fill="x", padx=16, pady=(0, 8))
        tk.Label(key_row, text="Cloud key:", font=FONT, fg=MUTED,
                 bg=BG).pack(side="left")
        self.key_entry = tk.Entry(key_row, font=FONT, bg=PANEL, fg=TEXT,
                                  insertbackground=CYAN, relief="flat",
                                  show="*")
        self.key_entry.pack(side="left", fill="x", expand=True,
                            padx=(8, 0), ipady=6)
        self.key_entry.bind("<Return>", lambda e: self._save_key())
        tk.Button(key_row, text=" Save key ", font=FONT, bg=PANEL,
                  fg=CYAN, relief="flat", activebackground=PANEL,
                  activeforeground=CYAN,
                  command=self._save_key).pack(side="left", padx=(8, 0),
                                               ipady=4)
        self.key_status = tk.Label(key_row, text="", font=FONT,
                                   fg=GREEN, bg=BG)
        self.key_status.pack(side="left", padx=(8, 0))
        self.voice_on = tk.BooleanVar(value=True)
        tk.Checkbutton(
            key_row, text="Voice replies", font=FONT,
            variable=self.voice_on, bg=BG, fg=MUTED,
            activebackground=BG, activeforeground=TEXT,
            selectcolor=PANEL, relief="flat").pack(side="left",
                                                   padx=(8, 0))

        self.log = scrolledtext.ScrolledText(
            root, font=FONT, bg=PANEL, fg=TEXT, relief="flat",
            insertbackground=CYAN, state="disabled")
        self.log.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        self.footer = tk.Label(root, text=self._footer_text(),
                               font=("Consolas", 9), fg=MUTED, bg=BG,
                               wraplength=720, justify="left")
        self.footer.pack(anchor="w", padx=16, pady=(0, 12))

        self.task.focus_set()
        self.root.after(150, self._drain)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # Blue frame self-test: flash it once so the user can confirm
        # the border light works on this screen before any task.
        self.root.after(600, self._glow_test)

    def _glow_test(self):
        width = self.root.winfo_screenwidth()
        height = self.root.winfo_screenheight()
        if self.glow.show():
            self._write(f"Blue frame test on your {width}x{height} "
                        "screen: a glowing blue border should hug "
                        "all four edges right now.\n")
            self.root.after(2500, self.glow.hide)
        else:
            self._write("Blue frame could not start on this screen. "
                        "Tell Lupus - the task still runs without it.\n")

    def _write(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_status(self, text, color):
        self.status.configure(text=text, fg=color)

    def _saved_keys(self):
        """Saved cloud keys by provider, from api_key.txt lines."""
        keys = {}
        try:
            with open(os.path.join(HERE, "api_key.txt"),
                      encoding="utf-8") as f:
                for line in f:
                    key = line.strip()
                    if key.startswith("gsk_"):
                        keys.setdefault("groq", key)
                    elif key.startswith("AIza"):
                        keys.setdefault("google", key)
                    elif key:
                        keys.setdefault("google", key)
        except Exception:
            pass
        return keys

    def _footer_text(self):
        keys = self._saved_keys()
        if keys:
            # Best brain first; the runner falls back automatically
            # when a free limit is hit, so keys are pasted once only.
            if "google" in keys:
                main = "google gemini-2.5-flash"
                backup = " + groq backup" if "groq" in keys else ""
            else:
                main = "groq openai/gpt-oss-120b"
                backup = ""
            return (f"Cloud mode: {main}{backup} - big model, fast. "
                    "If a free limit is hit, DeskPilot switches brain "
                    "by itself; you never change keys. Needs internet; "
                    "screen contents go to the cloud while a task "
                    "runs. Tick Vision for apps the text list cannot "
                    "see - with a Google key the cloud model sees "
                    "screenshots too.")
        return ("Local mode: Ollama qwen2.5, fully on this laptop. "
                "For a much smarter, faster brain, paste a free Google "
                "Gemini key (aistudio.google.com) in the Cloud key box "
                "above and press Save key. Start with a harmless task, "
                "like opening Notepad. Tick Vision only with a Google "
                "key - the local vision model cannot click or type.")

    def _save_key(self):
        key = self.key_entry.get().strip()
        if not key:
            self.key_status.configure(text="Paste the key first.",
                                      fg=RED)
            return
        # Keep every provider's key: saving a Google key does not
        # erase the Groq backup, and the other way round.
        keys = self._saved_keys()
        if key.startswith("gsk_"):
            keys["groq"] = key
        else:
            keys["google"] = key
        try:
            with open(os.path.join(HERE, "api_key.txt"), "w",
                      encoding="utf-8") as f:
                for provider in ("google", "groq"):
                    if provider in keys:
                        f.write(keys[provider] + "\n")
        except Exception as exc:  # noqa: BLE001 - show it, don't crash
            self.key_status.configure(text=f"Could not save: {exc}",
                                      fg=RED)
            return
        self.key_entry.delete(0, "end")
        self.key_status.configure(text="Saved. Cloud mode on.", fg=GREEN)
        self.footer.configure(text=self._footer_text())
        self._write("Cloud key saved. The next task uses the big "
                    "cloud model.\n")

    def run_task(self):
        if self._running:
            return
        task = self.task.get().strip()
        if not task:
            self._write("Type a task first, then press Run.\n")
            return
        if not os.path.isfile(RUNNER):
            self._write("run_task.py is missing from this folder.\n")
            return
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["ANONYMIZED_TELEMETRY"] = "false"
        cmd = [sys.executable, "-u", RUNNER]
        if self.vision.get():
            cmd.append("--vision")
        cmd.append(task)
        try:
            self._proc = subprocess.Popen(
                cmd,
                cwd=HERE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                env=env)
        except Exception as exc:  # noqa: BLE001 - show it, don't crash
            self._write(f"Could not start the agent: {exc}\n")
            return
        self._running = True
        self._stopping = False
        if not self.glow.show():
            self._write("Blue frame could not start on this screen; "
                        "the task still runs. Press Esc to stop.\n")
        self.bubble.show("On it...")
        self.ball.set_state("working")
        self.emergency.start()
        self.run_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._set_status("Working...", CYAN)
        self._write(f"\n>>> {task}\n")
        self._write("Blue frame on: DeskPilot is controlling. "
                    "Press Esc anytime to take back control.\n")
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        try:
            for line in self._proc.stdout:
                self._lines.put(line)
        except Exception:
            pass
        finally:
            self._lines.put(None)

    def _drain(self):
        finished = False
        while True:
            try:
                line = self._lines.get_nowait()
            except queue.Empty:
                break
            if line is None:
                finished = True
                break
            self._write(line)
            bubble = bubble_text_for_line(line)
            if bubble:
                self.bubble.set_text(bubble)
            spoken = speak_text_for_line(line)
            if spoken and self.voice_on.get():
                self.voice.speak(spoken)
            coords = click_coords_for_line(line)
            if coords:
                self.ripple.show_at(*coords)
        if finished and self._running:
            self._finish()
        self.root.after(150, self._drain)

    def _finish(self):
        code = self._proc.poll() if self._proc else None
        stopping = self._stopping
        self._stopping = False
        self._proc = None
        self._running = False
        self._voice_task = False
        self.ball.set_state("listening" if self._live else "idle")
        self.glow.hide()
        self.emergency.stop()
        # Let the final bubble message linger a moment, then fade out.
        self.root.after(3000, self.bubble.hide)
        self.run_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        if stopping:
            # The user pressed Stop: terminated on purpose, not an error.
            self._set_status("Stopped", RED)
            self._write("Stopped.\n")
        elif code == 0:
            self._set_status("Done", GREEN)
            self._write("Done.\n")
        elif code is None:
            self._set_status("Stopped", RED)
            self._write("Stopped.\n")
        else:
            self._set_status("Error", RED)
            self._write(f"Agent stopped with an error (code {code}).\n")

    # ----- voice -----
    # ----- live conversation -----
    def _on_speaking(self, speaking):
        if speaking:
            self.ball.set_state("speaking")
        elif self._running:
            self.ball.set_state("working")
        elif self._live:
            self.ball.set_state("listening")
        else:
            self.ball.set_state("idle")

    def _toggle_live(self):
        if self._live:
            self._live = False
            self.voice.barge_in = False
            self.voice.stop_speaking()
            self.live_btn.configure(text=" Live talk ", bg=PANEL, fg=GREEN)
            self.ball.set_state("idle")
            self._write("Live talk off.\n")
            self.bubble.hide()
            return
        self._live = True
        self.voice.barge_in = True
        self.live_btn.configure(text=" Live: ON ", bg=GREEN, fg=BG)
        self._write("Live talk on. Just speak - DeskPilot listens, "
                    "does the task, talks back. Talk over it anytime "
                    "to interrupt. Click the ball or Live to stop.\n")
        if self.voice_on.get():
            self.voice.speak("Hi, I am listening. What should I do?")
        threading.Thread(target=self._live_loop, daemon=True).start()

    def _live_loop(self):
        import time as _time

        while self._live:
            # Wait for any current speech/task to finish first.
            while self._live and (self.voice.speaking or self._running):
                _time.sleep(0.2)
            if not self._live:
                break
            self.root.after(0, lambda: self.ball.set_state("listening"))
            self.root.after(0, lambda: self.bubble.show("Listening..."))
            text = self.voice.listen_once()
            if not self._live:
                break
            if not text:
                continue
            done = threading.Event()

            def _deliver(t=text):
                self._on_voice_text(t)
                done.set()

            self.root.after(0, _deliver)
            done.wait(timeout=5)
            # Wait for the task and spoken answer to complete.
            _time.sleep(1)
            while self._live and (self._running or self.voice.speaking):
                _time.sleep(0.3)

    def _toggle_talk(self):
        self.voice.toggle_listen()
        if self.voice.recording:
            self.talk_btn.configure(text=" Listening... ", bg=RED,
                                    fg="#ffffff")
            self.bubble.show("Listening... speak your task.")
        else:
            self.talk_btn.configure(text=" Talk ", bg=PANEL, fg=CYAN)

    def _on_voice_status(self, text):
        self.root.after(0, lambda: self._voice_status(text))

    def _voice_status(self, text):
        self._write(text + "\n")
        self.bubble.show(text)
        if not self.voice.recording:
            self.talk_btn.configure(text=" Talk ", bg=PANEL, fg=CYAN)
            if not self._running:
                self.root.after(3000, self.bubble.hide)

    def _on_voice_text(self, text):
        self._write(f"Heard: {text}\n")
        self.task.delete(0, "end")
        self.task.insert(0, text)
        self._voice_task = True
        if self.voice_on.get():
            self.voice.speak("On it.")
        self.run_task()

    def stop_task(self):
        if not self._running or self._proc is None:
            return
        self._stopping = True
        self._set_status("Stopping...", RED)
        self.stop_btn.configure(state="disabled")
        try:
            self._proc.terminate()
        except Exception:
            pass
        threading.Thread(target=self._force_kill, daemon=True).start()

    def _force_kill(self):
        proc = self._proc
        if proc is None:
            return
        try:
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _on_close(self):
        self._live = False
        self.voice.stop_speaking()
        self.glow.hide()
        self.bubble.hide()
        self.ripple.hide()
        self.emergency.stop()
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass
        self.root.destroy()


def main():
    root = tk.Tk()
    DeskPilotApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
