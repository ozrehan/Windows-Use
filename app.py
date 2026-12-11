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
    SHADES = ("#001a4d", "#0033aa", "#0066ff", "#0099ff",
              "#00bbff", "#00d4ff")
    THICK = 18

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
            return
        try:
            self._build()
        except Exception:
            self.hide()  # the glow must never break a task
            return
        self._pulse()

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
            off = i * 3 + 1
            if horizontal:
                item = canvas.create_line(0, off, w, off, fill=shade, width=3)
            else:
                item = canvas.create_line(off, 0, off, h, fill=shade, width=3)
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

    def _click_through(self, win):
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

        header = tk.Frame(root, bg=BG)
        header.pack(fill="x", padx=16, pady=(14, 2))
        tk.Label(header, text="DESKPILOT", font=FONT_BIG, fg=CYAN,
                 bg=BG).pack(side="left")
        self.status = tk.Label(header, text="Ready", font=FONT,
                               fg=GREEN, bg=BG)
        self.status.pack(side="right")

        tk.Label(root, text="AI that runs your Windows - type a task, "
                 "it clicks and types for you.",
                 font=FONT, fg=MUTED, bg=BG).pack(anchor="w", padx=16)

        task_row = tk.Frame(root, bg=BG)
        task_row.pack(fill="x", padx=16, pady=(12, 8))
        self.task = tk.Entry(task_row, font=FONT, bg=PANEL, fg=TEXT,
                             insertbackground=CYAN, relief="flat")
        self.task.pack(side="left", fill="x", expand=True, ipady=8)
        self.task.bind("<Return>", lambda e: self.run_task())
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

    def _write(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.configure(state="disabled")

    def _set_status(self, text, color):
        self.status.configure(text=text, fg=color)

    def _has_key(self):
        try:
            with open(os.path.join(HERE, "api_key.txt"),
                      encoding="utf-8") as f:
                return bool(f.read().strip())
        except Exception:
            return False

    def _footer_text(self):
        if self._has_key():
            # The key prefix says which cloud it belongs to: Groq
            # keys start with gsk_, Google keys with AIza.
            provider, model = "google", "gemini-2.5-flash"
            try:
                with open(os.path.join(HERE, "api_key.txt"),
                          encoding="utf-8") as f:
                    key = f.read().strip()
                if key.startswith("gsk_"):
                    provider, model = "groq", "openai/gpt-oss-120b"
            except Exception:
                pass
            return (f"Cloud mode: {provider} {model} - big model, fast. "
                    "Needs internet; screen contents go to the cloud "
                    "while a task runs. Start with a harmless task, "
                    "like opening Notepad. Tick Vision for apps the "
                    "text list cannot see - with a Google key the "
                    "cloud model sees screenshots too.")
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
        try:
            with open(os.path.join(HERE, "api_key.txt"), "w",
                      encoding="utf-8") as f:
                f.write(key + "\n")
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
        self.glow.show()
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
        if finished and self._running:
            self._finish()
        self.root.after(150, self._drain)

    def _finish(self):
        code = self._proc.poll() if self._proc else None
        stopping = self._stopping
        self._stopping = False
        self._proc = None
        self._running = False
        self.glow.hide()
        self.emergency.stop()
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
        self.glow.hide()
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
