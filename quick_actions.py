"""DeskPilot fast path: do simple tasks directly, no model wait.

The AI agent is powerful but slow: every step waits for the model to
answer. For a simple task like "open Notepad and type hi" that wait is
pointless, so this module does those tasks directly with Windows
itself, in seconds.

Only handles tasks it understands. Anything else returns
(handled=False) and the caller falls back to the AI agent.

Windows only. On any other system every call returns not-handled.
"""
import os
import re
import subprocess
import time

# App name (as the user says it) -> how Windows launches it.
APPS = {
    "notepad": "notepad.exe",
    "note pad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "word": "winword.exe",
    "excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "file explorer": "explorer.exe",
    "explorer": "explorer.exe",
    "settings": "ms-settings:",
    "spotify": "spotify.exe",
    "whatsapp": "whatsapp.exe",
    "vscode": "code.exe",
    "visual studio code": "code.exe",
    "task manager": "taskmgr.exe",
    "control panel": "control.exe",
}

# App name -> words in its window title, used to bring it to the front
# before typing. Best-effort only; typing still goes ahead if the
# window cannot be found, since a just-opened app is usually focused.
TITLES = {
    "notepad": "Notepad",
    "calculator": "Calculator",
    "paint": "Paint",
    "chrome": "Chrome",
    "edge": "Edge",
    "word": "Word",
    "excel": "Excel",
    "powerpoint": "PowerPoint",
}


def try_quick(task):
    """Try to do the task directly.

    Returns (handled, message). handled True means the task is done
    (or failed with a clear message) and the agent must not run.
    """
    if os.name != "nt":
        return (False, "")
    text = task.strip()
    m = re.match(r"open\s+(.+?)\s+and\s+type\s+(.+)$", text, re.IGNORECASE)
    if m:
        return _open_and_type(m.group(1).strip(), _clean_type_text(m.group(2)))
    m = re.match(r"open\s+(.+)$", text, re.IGNORECASE)
    if m:
        return _open(m.group(1).strip())
    m = re.match(r"type\s+(.+)$", text, re.IGNORECASE)
    if m:
        return _type_text(_clean_type_text(m.group(1)))
    return (False, "")


def _clean_type_text(text):
    """What the user meant to type: drop wrapping quotes and stray spaces.

    `type " hello "` means type hello, not the quote marks around it.
    """
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("\"", "'"):
        text = text[1:-1].strip()
    return text


def _open(name):
    cmd = APPS.get(name.lower())
    if not cmd:
        return (False, "")
    try:
        subprocess.Popen(cmd, shell=True)
    except Exception as exc:  # noqa: BLE001 - report it, don't crash
        return (True, f"Could not open {name}: {exc}")
    return (True, f"Opened {name}.")


def _open_and_type(name, text):
    handled, msg = _open(name)
    if not handled:
        return (False, "")
    if msg.startswith("Could not"):
        return (True, msg)
    time.sleep(1.5)  # let the window come up and take focus
    _bring_to_front(name)
    ok, typed = _type_text(text)
    if not ok:
        return (True, msg)
    return (True, f"{msg} {typed}")


def _type_text(text, prefix=""):
    try:
        import pyautogui
    except Exception:
        return (
            True,
            prefix
            + "Typing needs pyautogui, which is not installed. "
            + "Run start-deskpilot.bat once to install it.",
        )
    try:
        pyautogui.typewrite(text, interval=0.02)
    except Exception as exc:  # noqa: BLE001 - report it, don't crash
        return (True, f"{prefix}Could not type: {exc}")
    return (True, f"{prefix}Typed: {text}")


def _bring_to_front(name):
    """Best-effort: focus the app window before typing into it."""
    title = TITLES.get(name.lower())
    if not title:
        return
    try:
        import pyautogui

        wins = pyautogui.getWindowsWithTitle(title)
        if wins:
            wins[0].activate()
            time.sleep(0.3)
    except Exception:
        pass
