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

BG = "#050a18"
SIDEBAR = "#070d1f"
PANEL = "#0a1428"
PANEL2 = "#0d1a33"
CYAN = "#00d4ff"
ACCENT = "#0088ff"
GREEN = "#00ff9d"
RED = "#ff3355"
TEXT = "#e6f1ff"
MUTED = "#7a8aa0"
FONT = ("Segoe UI", 11)
FONT_BIG = ("Segoe UI", 20, "bold")
FONT_LOG = ("Consolas", 10)

# Modern rounded widgets when available (installed by setup);
# plain tkinter with the same layout as fallback.
try:
    import customtkinter as ctk

    ctk.set_appearance_mode("dark")
    HAS_CTK = True
except Exception:
    ctk = None
    HAS_CTK = False

# Real rendered graphics (gradients, glow, blur) via Pillow.
try:
    from PIL import Image, ImageDraw, ImageFilter, ImageTk

    HAS_PIL = True
except Exception:
    HAS_PIL = False


def _lerp_color(c1, c2, t):
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))


ORB_PALETTES = {
    "idle": ((0, 40, 140), (0, 130, 255), (110, 230, 255), (120, 60, 255)),
    "listening": ((0, 90, 60), (0, 200, 130), (150, 255, 210), (0, 160, 255)),
    "working": ((0, 30, 160), (0, 100, 255), (90, 200, 255), (90, 40, 220)),
    "speaking": ((0, 70, 160), (0, 180, 255), (190, 250, 255), (140, 80, 255)),
}


def render_orb(size, state="idle", phase=0.0, bg=None):
    """A glossy gradient orb with glow and a wave, as a PIL image."""
    import math

    ss = 3
    s = size * ss
    edge, mid, core, tint = ORB_PALETTES.get(state, ORB_PALETTES["idle"])
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    cx = cy = s // 2
    r = int(s * 0.34)

    # Outer glow.
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gr = int(r * (1.38 + 0.05 * math.sin(phase)))
    gd.ellipse([cx - gr, cy - gr, cx + gr, cy + gr],
               fill=mid + (70,))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(s // 14)))

    # Faint orbit rings.
    rings = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rings)
    for k, alpha in ((1.28, 70), (1.45, 40)):
        rr = int(r * k + 4 * ss * math.sin(phase + k * 3))
        rd.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                   outline=mid + (alpha,), width=2 * ss)
    img.alpha_composite(rings)

    # Sphere: radial gradient, highlight toward top-left.
    sphere = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sphere)
    steps = 90
    for i in range(steps, 0, -1):
        t = i / steps
        rr = int(r * t)
        ox = int(-r * 0.28 * (1 - t))
        oy = int(-r * 0.34 * (1 - t))
        if t > 0.55:
            col = _lerp_color(mid, edge, (t - 0.55) / 0.45)
        else:
            col = _lerp_color(core, mid, t / 0.55)
        sd.ellipse([cx + ox - rr, cy + oy - rr,
                    cx + ox + rr, cy + oy + rr], fill=col + (255,))
    # Purple tint pooling at bottom-left.
    tint_img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    td = ImageDraw.Draw(tint_img)
    td.ellipse([cx - r, cy - int(r * 0.1), cx + int(r * 0.5),
                cy + r], fill=tint + (110,))
    sphere.alpha_composite(tint_img.filter(
        ImageFilter.GaussianBlur(s // 16)))

    # Wave band across the middle.
    wave = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wave)
    pts_top, pts_bot = [], []
    for x in range(cx - r, cx + r + 1, 4 * ss):
        y = cy + int(r * 0.22 * math.sin((x - cx) / (r * 0.62) + phase))
        thick = int(r * 0.13 * (1 - ((x - cx) / r) ** 2) ** 0.5) \
            if abs(x - cx) < r else 0
        pts_top.append((x, y - thick))
        pts_bot.append((x, y + thick))
    wd.polygon(pts_top + pts_bot[::-1], fill=(170, 240, 255, 120))
    sphere.alpha_composite(wave.filter(ImageFilter.GaussianBlur(3 * ss)))

    # Clip everything to the sphere, add rim light + specular dot.
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).ellipse([cx - r, cy - r, cx + r, cy + r],
                                 fill=255)
    sphere.putalpha(mask)
    img.alpha_composite(sphere)
    rim = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    rd2 = ImageDraw.Draw(rim)
    rd2.arc([cx - r, cy - r, cx + r, cy + r], start=200, end=340,
            fill=(220, 250, 255, 200), width=3 * ss)
    rd2.ellipse([cx - int(r * 0.55), cy - int(r * 0.72),
                 cx - int(r * 0.18), cy - int(r * 0.42)],
                fill=(255, 255, 255, 45))
    img.alpha_composite(rim.filter(ImageFilter.GaussianBlur(2 * ss)))
    img = img.resize((size, size), Image.LANCZOS)
    if bg is not None:
        base = Image.new("RGBA", (size, size), bg + (255,))
        base.alpha_composite(img)
        return base
    return img


def render_icon(name, size=22, color=(200, 220, 245)):
    """Clean line icons drawn at 4x and downscaled."""
    ss = 4
    s = size * ss
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    w = 2 * ss
    c = s // 2
    if name == "home":
        d.line([(c - 8 * ss, c), (c, c - 9 * ss), (c + 8 * ss, c)],
               fill=color + (255,), width=w, joint="curve")
        d.line([(c - 6 * ss, c - 2 * ss), (c - 6 * ss, c + 8 * ss),
                (c + 6 * ss, c + 8 * ss), (c + 6 * ss, c - 2 * ss)],
               fill=color + (255,), width=w, joint="curve")
    elif name == "settings":
        import math

        for k in range(8):
            a = k * math.pi / 4
            x1, y1 = c + 6 * ss * math.cos(a), c + 6 * ss * math.sin(a)
            x2, y2 = c + 9 * ss * math.cos(a), c + 9 * ss * math.sin(a)
            d.line([(x1, y1), (x2, y2)], fill=color + (255,), width=w)
        d.ellipse([c - 6 * ss, c - 6 * ss, c + 6 * ss, c + 6 * ss],
                  outline=color + (255,), width=w)
        d.ellipse([c - 2 * ss, c - 2 * ss, c + 2 * ss, c + 2 * ss],
                  fill=color + (255,))
    elif name == "bolt":
        d.polygon([(c + 2 * ss, c - 10 * ss), (c - 6 * ss, c + 2 * ss),
                   (c - 1 * ss, c + 2 * ss), (c - 2 * ss, c + 10 * ss),
                   (c + 6 * ss, c - 2 * ss), (c + 1 * ss, c - 2 * ss)],
                  fill=color + (255,))
    elif name == "info":
        d.ellipse([c - 9 * ss, c - 9 * ss, c + 9 * ss, c + 9 * ss],
                  outline=color + (255,), width=w)
        d.ellipse([c - ss, c - 6 * ss, c + ss, c - 4 * ss],
                  fill=color + (255,))
        d.line([(c, c - 1 * ss), (c, c + 6 * ss)],
               fill=color + (255,), width=w)
    elif name == "mic":
        d.rounded_rectangle([c - 3 * ss, c - 9 * ss, c + 3 * ss,
                             c + 2 * ss], radius=3 * ss,
                            fill=color + (255,))
        d.arc([c - 7 * ss, c - 6 * ss, c + 7 * ss, c + 6 * ss],
              start=0, end=180, fill=color + (255,), width=w)
        d.line([(c, c + 6 * ss), (c, c + 9 * ss)],
               fill=color + (255,), width=w)
    elif name == "send":
        d.polygon([(c - 9 * ss, c), (c + 9 * ss, c - 8 * ss),
                   (c + 3 * ss, c + 9 * ss), (c, c + 3 * ss)],
                  fill=color + (255,))
    return img.resize((size, size), Image.LANCZOS)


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
        self._frames = {}
        self._label = tk.Label(win, bg=key, borderwidth=0,
                               cursor="hand2")
        self._label.pack()
        self._show_frame()
        self._label.bind("<ButtonPress-1>", self._press)
        self._label.bind("<B1-Motion>", self._motion)
        self._label.bind("<ButtonRelease-1>", self._release)

    def _show_frame(self):
        if not HAS_PIL:
            return
        import math

        if self.state not in self._frames:
            self._frames[self.state] = [
                ImageTk.PhotoImage(render_orb(self.SIZE, self.state,
                                              phase=k * math.pi / 6))
                for k in range(12)]
        frame = self._frames[self.state][self._tick % 12]
        self._label.configure(image=frame)
        self._label.image = frame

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
        if self.win is not None:
            try:
                self._show_frame()
            except Exception:
                pass

    def _animate(self):
        if self.win is None:
            return
        self._tick += 1
        try:
            self._show_frame()
            if self._tick % 12 == 0:
                self.win.attributes("-topmost", True)
                self.win.lift()
        except Exception:
            pass
        self._anim_job = self.root.after(110, self._animate)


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

        # ----- layout: sidebar + pages, like the reference design -----
        self._activity_items = []
        self._orb_state = "idle"
        self._orb_tick = 0

        sidebar = self._frame(root, SIDEBAR, radius=0)
        sidebar.pack(side="left", fill="y")
        sidebar.configure(width=196)
        sidebar.pack_propagate(False)

        logo_row = self._frame(sidebar, SIDEBAR, radius=0)
        logo_row.pack(fill="x", padx=16, pady=(18, 22))
        if HAS_PIL:
            self._logo_img = ImageTk.PhotoImage(
                render_orb(40, "idle", bg=(7, 13, 31)))
            tk.Label(logo_row, image=self._logo_img, bg=SIDEBAR,
                     borderwidth=0).pack(side="left")
        else:
            logo = tk.Canvas(logo_row, width=34, height=34, bg=SIDEBAR,
                             highlightthickness=0)
            logo.pack(side="left")
            logo.create_oval(3, 3, 31, 31, outline=ACCENT, width=2)
            logo.create_text(17, 17, text="D", fill=CYAN,
                             font=("Segoe UI", 13, "bold"))
        tk.Label(logo_row, text="DeskPilot", font=("Segoe UI", 15, "bold"),
                 fg=TEXT, bg=SIDEBAR).pack(side="left", padx=(8, 0))

        self._nav = {}
        self._nav_icons = {}
        for name, icon in (("Home", "home"), ("Settings", "settings"),
                           ("Shortcuts", "bolt"), ("About", "info")):
            btn = self._button(sidebar, name, SIDEBAR, TEXT,
                               command=lambda n=name: self._show_page(n),
                               anchor="w")
            if HAS_PIL and HAS_CTK:
                img = ctk.CTkImage(render_icon(icon, 44), size=(22, 22))
                self._nav_icons[name] = img
                btn.configure(image=img, compound="left")
            btn.pack(fill="x", padx=12, pady=3, ipady=4)
            self._nav[name] = btn

        status_card = self._frame(sidebar, PANEL, radius=14)
        status_card.pack(side="bottom", fill="x", padx=12, pady=14)
        dot_row = self._frame(status_card, PANEL, radius=0)
        dot_row.pack(fill="x", padx=12, pady=(10, 0))
        dot = tk.Canvas(dot_row, width=12, height=12, bg=PANEL,
                        highlightthickness=0)
        dot.pack(side="left")
        self._status_dot = dot.create_oval(2, 2, 10, 10, fill=GREEN,
                                           outline="")
        self._status_dot_canvas = dot
        self.status = tk.Label(dot_row, text="Agent Ready", font=FONT,
                               fg=TEXT, bg=PANEL)
        self.status.pack(side="left", padx=(6, 0))
        tk.Label(status_card, text="On your command",
                 font=("Segoe UI", 9), fg=MUTED, bg=PANEL).pack(
                     anchor="w", padx=12, pady=(2, 10))

        content = self._frame(root, BG, radius=0)
        content.pack(side="left", fill="both", expand=True)
        self._pages = {}
        for name in ("Home", "Settings", "Shortcuts", "About"):
            page = self._frame(content, BG, radius=0)
            self._pages[name] = page

        # ----- Home: orb, command bar, activity -----
        home = self._pages["Home"]
        self._orb_frames = {}
        self.orb = tk.Label(home, bg=BG, borderwidth=0)
        self.orb.pack(pady=(10, 0))
        self._draw_orb()
        tk.Label(home, text="How can I help you today?",
                 font=("Segoe UI", 20), fg=TEXT, bg=BG).pack(pady=(4, 16))

        bar = self._frame(home, PANEL, radius=32)
        bar.pack(fill="x", padx=36)
        if HAS_CTK:
            bar.configure(border_width=2, border_color=ACCENT)
        self._bar = bar
        self.mic_btn = self._icon_button(bar, "mic", PANEL2,
                                         self._toggle_talk)
        self.mic_btn.pack(side="left", padx=(10, 4), pady=10)
        self.task = self._entry(bar)
        self.task.pack(side="left", fill="x", expand=True, ipady=10)
        self.task.bind("<Return>", lambda e: self.run_task())
        self._placeholder = "Type a command or speak..."
        if not HAS_CTK:
            self.task.insert(0, self._placeholder)
            self.task.configure(fg=MUTED)
            self.task.bind("<FocusIn>", self._placeholder_in)
            self.task.bind("<FocusOut>", self._placeholder_out)
        self.send_btn = self._icon_button(bar, "send", PANEL2,
                                          self.run_task)
        self.send_btn.pack(side="right", padx=(4, 10), pady=10)

        pills = self._frame(home, BG, radius=0)
        pills.pack(pady=(12, 4))
        self.live_btn = self._button(pills, "Live talk", PANEL, GREEN,
                                     command=self._toggle_live)
        self.live_btn.pack(side="left", padx=4, ipady=3)
        self.stop_btn = self._button(pills, "Stop", PANEL, RED,
                                     command=self.stop_task)
        self.stop_btn.pack(side="left", padx=4, ipady=3)
        self._btn_state(self.stop_btn, False)
        self.vision = tk.BooleanVar(value=False)
        self.vision_box = tk.Checkbutton(
            pills, text="Vision", font=FONT, variable=self.vision,
            bg=BG, fg=MUTED, activebackground=BG, activeforeground=TEXT,
            selectcolor=PANEL, relief="flat")
        self.vision_box.pack(side="left", padx=8)

        activity = self._frame(home, PANEL, radius=16)
        activity.pack(fill="both", expand=True, padx=36, pady=(10, 18))
        act_head = self._frame(activity, PANEL, radius=0)
        act_head.pack(fill="x", padx=16, pady=(12, 6))
        tk.Label(act_head, text="Activity", font=("Segoe UI", 13, "bold"),
                 fg=TEXT, bg=PANEL).pack(side="left")
        clear = self._button(act_head, "Clear", PANEL2, MUTED,
                             command=self._clear_activity)
        clear.pack(side="right", ipady=2)
        self._activity_box = self._frame(activity, PANEL, radius=0)
        self._activity_box.pack(fill="both", expand=True, padx=16,
                                pady=(0, 12))

        # ----- Settings: key, voice, log -----
        settings = self._pages["Settings"]
        tk.Label(settings, text="Settings", font=FONT_BIG, fg=TEXT,
                 bg=BG).pack(anchor="w", padx=36, pady=(24, 16))
        key_row = self._frame(settings, BG, radius=0)
        key_row.pack(fill="x", padx=36, pady=(0, 8))
        tk.Label(key_row, text="Cloud key:", font=FONT, fg=MUTED,
                 bg=BG).pack(side="left")
        self.key_entry = self._entry(key_row, show="*")
        self.key_entry.pack(side="left", fill="x", expand=True,
                            padx=(8, 0), ipady=6)
        self.key_entry.bind("<Return>", lambda e: self._save_key())
        self._button(key_row, "Save key", PANEL, CYAN,
                     command=self._save_key).pack(side="left",
                                                  padx=(8, 0), ipady=4)
        self.key_status = tk.Label(key_row, text="", font=FONT,
                                   fg=GREEN, bg=BG)
        self.key_status.pack(side="left", padx=(8, 0))
        self.voice_on = tk.BooleanVar(value=True)
        tk.Checkbutton(
            settings, text="Voice replies", font=FONT,
            variable=self.voice_on, bg=BG, fg=MUTED,
            activebackground=BG, activeforeground=TEXT,
            selectcolor=PANEL, relief="flat").pack(anchor="w", padx=36)
        self.footer = tk.Label(settings, text=self._footer_text(),
                               font=("Segoe UI", 9), fg=MUTED, bg=BG,
                               wraplength=640, justify="left")
        self.footer.pack(anchor="w", padx=36, pady=(8, 10))
        self.log = scrolledtext.ScrolledText(
            settings, font=FONT_LOG, bg=PANEL, fg=TEXT, relief="flat",
            insertbackground=CYAN, state="disabled")
        self.log.pack(fill="both", expand=True, padx=36, pady=(0, 18))

        # ----- Shortcuts: one-tap example tasks -----
        shortcuts = self._pages["Shortcuts"]
        tk.Label(shortcuts, text="Shortcuts", font=FONT_BIG, fg=TEXT,
                 bg=BG).pack(anchor="w", padx=36, pady=(24, 16))
        for label, task in (
                ("Open Notepad and type hello",
                 "open notepad and type hello"),
                ("Word page about APJ Abdul Kalam",
                 "open microsoft word and write total page about "
                 "apj abdul kalam"),
                ("WhatsApp message",
                 "open whatsapp and message to jashwanth hi"),
                ("Chrome search",
                 "open chrome and search for the weather in Hyderabad"),
                ("Calculator", "open calculator")):
            self._button(shortcuts, label, PANEL, TEXT,
                         command=lambda t=task: self._use_shortcut(t),
                         anchor="w").pack(fill="x", padx=36, pady=4,
                                          ipady=5)

        # ----- About -----
        about = self._pages["About"]
        tk.Label(about, text="About DeskPilot", font=FONT_BIG, fg=TEXT,
                 bg=BG).pack(anchor="w", padx=36, pady=(24, 16))
        tk.Label(about, text="AI that runs your Windows. It reads the "
                 "screen as text, clicks and types with your cursor, "
                 "talks and listens live, and shows a blue frame "
                 "while it is in control. Press Esc anytime to take "
                 "back control.\n\nBuilt on Windows-Use (MIT) by "
                 "Jeomon George. Brain: Gemini free tier with "
                 "automatic fallback, or local Ollama.",
                 font=FONT, fg=MUTED, bg=BG, wraplength=620,
                 justify="left").pack(anchor="w", padx=36)

        self._show_page("Home")
        self.root.after(90, self._animate_orb)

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

    # ----- widget factories (customtkinter when available) -----
    def _frame(self, parent, color, radius=12):
        if HAS_CTK:
            frame = ctk.CTkFrame(parent, fg_color=color,
                                 corner_radius=radius)
            if radius and color == PANEL:
                frame.configure(border_width=1, border_color="#16305c")
            return frame
        return tk.Frame(parent, bg=color)

    def _icon_button(self, parent, icon, bg, command):
        if HAS_CTK:
            btn = ctk.CTkButton(parent, text="", width=46, height=46,
                                corner_radius=23, fg_color=bg,
                                hover_color="#16305c", command=command)
            if HAS_PIL:
                img = ctk.CTkImage(render_icon(icon, 48), size=(24, 24))
                btn.configure(image=img)
                btn._icon_img = img
            else:
                btn.configure(text=icon)
            return btn
        return tk.Button(parent, text=icon, font=FONT, bg=bg, fg=TEXT,
                         relief="flat", command=command)

    def _button(self, parent, text, bg, fg, command=None, anchor=None):
        if HAS_CTK:
            return ctk.CTkButton(parent, text=text, font=FONT,
                                 fg_color=bg, hover_color=PANEL2,
                                 text_color=fg, corner_radius=12,
                                 anchor=anchor or "center",
                                 command=command)
        return tk.Button(parent, text=text, font=FONT, bg=bg, fg=fg,
                         relief="flat", activebackground=PANEL2,
                         activeforeground=fg, anchor=anchor or "center",
                         command=command)

    def _entry(self, parent, show=None):
        if HAS_CTK:
            entry = ctk.CTkEntry(
                parent, font=("Segoe UI", 13), fg_color=PANEL,
                border_color=PANEL, text_color=TEXT, corner_radius=16,
                placeholder_text="Type a command or speak...",
                show=show or "")
            return entry
        return tk.Entry(parent, font=("Segoe UI", 13), bg=PANEL, fg=TEXT,
                        insertbackground=CYAN, relief="flat",
                        show=show or "")

    def _btn_style(self, btn, text=None, bg=None, fg=None):
        try:
            if HAS_CTK:
                kw = {}
                if text is not None:
                    kw["text"] = text
                if bg is not None:
                    kw["fg_color"] = bg
                if fg is not None:
                    kw["text_color"] = fg
                btn.configure(**kw)
            else:
                kw = {}
                if text is not None:
                    kw["text"] = text
                if bg is not None:
                    kw["bg"] = bg
                if fg is not None:
                    kw["fg"] = fg
                btn.configure(**kw)
        except Exception:
            pass

    def _btn_state(self, btn, enabled):
        try:
            btn.configure(state="normal" if enabled else "disabled")
        except Exception:
            pass

    # ----- pages -----
    def _show_page(self, name):
        for page_name, page in self._pages.items():
            if page_name == name:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
        for nav_name, btn in self._nav.items():
            if nav_name == name:
                self._btn_style(btn, bg="#123a7a", fg=TEXT)
            else:
                self._btn_style(btn, bg=SIDEBAR, fg=MUTED)

    def _use_shortcut(self, task):
        self._show_page("Home")
        self.task.delete(0, "end")
        self.task.insert(0, task)
        if not HAS_CTK:
            self.task.configure(fg=TEXT)
        self.task.focus_set()

    # ----- orb -----
    def _draw_orb(self):
        if not HAS_PIL:
            return
        import math

        state = self._orb_state
        if state not in self._orb_frames:
            self._orb_frames[state] = [
                ImageTk.PhotoImage(render_orb(
                    300, state, phase=k * math.pi / 6, bg=(5, 10, 24)))
                for k in range(12)]
        frame = self._orb_frames[state][self._orb_tick % 12]
        self.orb.configure(image=frame)
        self.orb.image = frame

    def _animate_orb(self):
        self._orb_tick += 1
        try:
            self._draw_orb()
        except Exception:
            pass
        self.root.after(90, self._animate_orb)

    def _set_ui_state(self, state):
        self._orb_state = state
        self.ball.set_state(state)

    # ----- command bar -----
    def _placeholder_in(self, event=None):
        if self.task.get() == self._placeholder:
            self.task.delete(0, "end")
            self.task.configure(fg=TEXT)

    def _placeholder_out(self, event=None):
        if not self.task.get().strip():
            self.task.delete(0, "end")
            self.task.insert(0, self._placeholder)
            self.task.configure(fg=MUTED)

    def _task_text(self):
        text = self.task.get().strip()
        if text == getattr(self, "_placeholder", ""):
            return ""
        return text

    # ----- activity feed -----
    def _add_activity(self, text):
        if not text:
            return
        if self._activity_items and self._activity_items[-1][1] == text:
            return
        import time as _time

        stamp = _time.strftime("%H:%M")
        self._activity_items.append((stamp, text))
        self._activity_items = self._activity_items[-8:]
        for child in self._activity_box.winfo_children():
            child.destroy()
        dots = (GREEN, CYAN, "#b388ff", ACCENT)
        for i, (when, what) in enumerate(reversed(self._activity_items)):
            row = self._frame(self._activity_box, PANEL, radius=0)
            row.pack(fill="x", pady=3)
            dot = tk.Canvas(row, width=12, height=12, bg=PANEL,
                            highlightthickness=0)
            dot.pack(side="left", pady=4)
            dot.create_oval(2, 2, 10, 10, fill=dots[i % len(dots)],
                            outline="")
            tk.Label(row, text=when, font=FONT, fg=MUTED,
                     bg=PANEL).pack(side="left", padx=(6, 14))
            tk.Label(row, text=what, font=FONT, fg=TEXT, bg=PANEL,
                     anchor="w").pack(side="left", fill="x", expand=True)

    def _clear_activity(self):
        self._activity_items = []
        for child in self._activity_box.winfo_children():
            child.destroy()

    def _write(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_status(self, text, color):
        self.status.configure(text=text)
        try:
            self._status_dot_canvas.itemconfigure(self._status_dot,
                                                  fill=color)
        except Exception:
            pass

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
        task = self._task_text()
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
        self._set_ui_state("working")
        self.emergency.start()
        self._btn_state(self.stop_btn, True)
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
                self._add_activity(bubble)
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
        self._set_ui_state("listening" if self._live else "idle")
        self.glow.hide()
        self.emergency.stop()
        # Let the final bubble message linger a moment, then fade out.
        self.root.after(3000, self.bubble.hide)
        self._btn_state(self.stop_btn, False)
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
            self._set_ui_state("speaking")
        elif self._running:
            self._set_ui_state("working")
        elif self._live:
            self._set_ui_state("listening")
        else:
            self._set_ui_state("idle")

    def _toggle_live(self):
        if self._live:
            self._live = False
            self.voice.barge_in = False
            self.voice.stop_speaking()
            self._btn_style(self.live_btn, text="Live talk", bg=PANEL, fg=GREEN)
            self._set_ui_state("idle")
            self._write("Live talk off.\n")
            self.bubble.hide()
            return
        self._live = True
        self.voice.barge_in = True
        self._btn_style(self.live_btn, text="Live: ON", bg=GREEN, fg=BG)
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
            self.root.after(0, lambda: self._set_ui_state("listening"))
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
            self._btn_style(self.mic_btn, bg=RED if self.voice.recording else PANEL2)
            self.bubble.show("Listening... speak your task.")
        else:
            self._btn_style(self.mic_btn, bg=RED if self.voice.recording else PANEL2)

    def _on_voice_status(self, text):
        self.root.after(0, lambda: self._voice_status(text))

    def _voice_status(self, text):
        self._write(text + "\n")
        self.bubble.show(text)
        if not self.voice.recording:
            self._btn_style(self.mic_btn, bg=RED if self.voice.recording else PANEL2)
            if not self._running:
                self.root.after(3000, self.bubble.hide)

    def _on_voice_text(self, text):
        self._write(f"Heard: {text}\n")
        self.task.delete(0, "end")
        self.task.insert(0, text)
        if not HAS_CTK:
            self.task.configure(fg=TEXT)
        self._voice_task = True
        if self.voice_on.get():
            self.voice.speak("On it.")
        self.run_task()

    def stop_task(self):
        if not self._running or self._proc is None:
            return
        self._stopping = True
        self._set_status("Stopping...", RED)
        self._btn_state(self.stop_btn, False)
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
