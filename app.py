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


class DeskPilotApp:
    def __init__(self, root):
        self.root = root
        self.root.title("DeskPilot - AI that runs your Windows")
        self.root.configure(bg=BG)
        self.root.minsize(760, 520)
        self._proc = None
        self._lines = queue.Queue()
        self._running = False
        self._stopping = False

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

        self.log = scrolledtext.ScrolledText(
            root, font=FONT, bg=PANEL, fg=TEXT, relief="flat",
            insertbackground=CYAN, state="disabled")
        self.log.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        tk.Label(root, text="Runs fully locally with Ollama mistral. "
                 "No account, no API key. Start with a harmless task, "
                 "like opening Notepad. Tick Vision for apps the text "
                 "list cannot see - it is slower and downloads the "
                 "vision model once.",
                 font=("Consolas", 9), fg=MUTED, bg=BG,
                 wraplength=720, justify="left").pack(
                     anchor="w", padx=16, pady=(0, 12))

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
        self.run_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._set_status("Working...", CYAN)
        self._write(f"\n>>> {task}\n")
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
