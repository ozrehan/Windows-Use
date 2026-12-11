"""DeskPilot fast path: do simple tasks directly, no model wait.

The AI agent is powerful but slow: every step waits for the model to
answer. For a simple task like "open Notepad and type hi" that wait is
pointless, so this module does those tasks directly with Windows
itself, in seconds.

Only handles tasks it understands. Anything else returns
(handled=False) and the caller falls back to the AI agent.

Windows only. On any other system every call returns not-handled.
"""
import difflib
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
    "word": 'start "" winword',
    "microsoft word": 'start "" winword',
    "excel": 'start "" excel',
    "microsoft excel": 'start "" excel',
    "powerpoint": 'start "" powerpnt',
    "microsoft powerpoint": 'start "" powerpnt',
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
    "note pad": "Notepad",
    "calculator": "Calculator",
    "paint": "Paint",
    "chrome": "Chrome",
    "google chrome": "Chrome",
    "edge": "Edge",
    "microsoft edge": "Edge",
    "word": "Word",
    "microsoft word": "Word",
    "excel": "Excel",
    "microsoft excel": "Excel",
    "powerpoint": "PowerPoint",
    "microsoft powerpoint": "PowerPoint",
    "cmd": "Command Prompt",
    "command prompt": "Command Prompt",
    "terminal": "Terminal",
    "powershell": "PowerShell",
    "file explorer": "File Explorer",
    "explorer": "File Explorer",
    "settings": "Settings",
    "spotify": "Spotify",
    "whatsapp": "WhatsApp",
    "vscode": "Visual Studio Code",
    "visual studio code": "Visual Studio Code",
    "task manager": "Task Manager",
    "control panel": "Control Panel",
}


def try_quick(task):
    """Try to do the task directly.

    Returns (handled, message). handled True means the task is done
    (or failed with a clear message) and the agent must not run.
    """
    if os.name != "nt":
        return (False, "")
    text = task.strip()
    # Spelling mistakes are normal: accept close variants of the
    # keywords, and fuzzy-match the app name below.
    m = re.match(r"(?:open|opn|launch|start)\s+(.+?)\s+and\s+"
                 r"(?:type|typ|write|rite)\s+(.+)$", text, re.IGNORECASE)
    if m:
        if _is_composition(m.group(2)):
            # "write a paragraph on Abdul Kalam" means compose it,
            # not type those exact words. The agent's brain does that.
            return (False, "")
        return _open_and_type(m.group(1).strip(), _clean_type_text(m.group(2)))
    m = re.match(r"(?:open|opn|launch|start)\s+(.+)$", text, re.IGNORECASE)
    if m:
        return _open(m.group(1).strip())
    m = re.match(r"(?:type|typ|write|rite)\s+(.+)$", text, re.IGNORECASE)
    if m:
        if _is_composition(m.group(1)):
            return (False, "")
        return _type_text(_clean_type_text(m.group(1)))
    return (False, "")


def _is_composition(text):
    """True when the user wants content composed, not typed literally.

    "write a paragraph on Abdul Kalam", "an essay about my school",
    "about India" - the agent must think and write it. Plain text
    like "hello everyone" is typed exactly as given.
    """
    t = text.strip().lower().strip("\"'")
    if re.match(r"(a|an|the)?\s*(paragraph|essay|poem|story|letter|"
                r"speech|summary|description|note|article|email|message|"
                r"application)\b.*\b(on|about)\b",
                t):
        return True
    if t.startswith("about "):
        return True
    return False


def _resolve_app(name):
    """Canonical app name, tolerating spelling mistakes."""
    key = name.lower().strip()
    if key in APPS:
        return key
    close = difflib.get_close_matches(key, APPS.keys(), n=1, cutoff=0.72)
    return close[0] if close else None


def _clean_type_text(text):
    """What the user meant to type: drop wrapping quotes and stray spaces.

    `type " hello "` means type hello, not the quote marks around it.
    """
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("\"", "'"):
        text = text[1:-1].strip()
    return text


def _open(name):
    canonical = _resolve_app(name)
    if not canonical:
        return (False, "")
    cmd = APPS[canonical]
    try:
        proc = subprocess.Popen(cmd, shell=True,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE)
    except Exception as exc:  # noqa: BLE001 - report it, don't crash
        return (True, f"Could not open {name}: {exc}")
    # A missing program fails at once; a real app keeps running (or
    # its launcher exits cleanly). Only claim success when it is true.
    time.sleep(0.4)
    code = proc.poll()
    if code not in (None, 0):
        try:
            detail = proc.stderr.read().decode(errors="replace").strip()
        except Exception:
            detail = ""
        first = detail.splitlines()[0] if detail else f"exit code {code}"
        return (True, f"Could not open {name}: {first}")
    return (True, f"Opened {name}.")


def _open_and_type(name, text):
    handled, msg = _open(name)
    if not handled:
        return (False, "")
    if msg.startswith("Could not"):
        return (True, msg)
    time.sleep(1.5)  # let the window come up and take focus
    glided = _bring_to_front(name)
    ok, typed = _type_text(text, glide=not glided)
    if not ok:
        return (True, msg)
    return (True, f"{msg} {typed}")


def _glide_cursor(pyautogui, target=None):
    """Move the cursor like a human hand, not a teleport.

    Visual only: typing goes to the focused window wherever the
    cursor is. But the user should SEE the cursor travel into the
    app, the way it moves when they control it themselves.
    """
    try:
        if target is None:
            size = pyautogui.size()
            target = (size[0] // 2, size[1] // 2)
        pyautogui.moveTo(target[0], target[1], duration=0.4,
                         tween=pyautogui.easeInOutQuad)
    except Exception:
        pass


def _type_text(text, prefix="", glide=True):
    try:
        import pyautogui
    except Exception:
        return (
            True,
            prefix
            + "Typing needs pyautogui, which is not installed. "
            + "Run start-deskpilot.bat once to install it.",
        )
    if glide:
        _glide_cursor(pyautogui)
    try:
        pyautogui.typewrite(text, interval=0.02)
    except Exception as exc:  # noqa: BLE001 - report it, don't crash
        return (True, f"{prefix}Could not type: {exc}")
    return (True, f"{prefix}Typed: {text}")


def _bring_to_front(name):
    """Best-effort: focus the app window before typing into it.

    Returns True if the cursor already glided into the window.
    """
    canonical = _resolve_app(name)
    title = TITLES.get(canonical) if canonical else None
    if not title:
        return False
    try:
        import pyautogui

        wins = pyautogui.getWindowsWithTitle(title)
        if wins:
            wins[0].activate()
            try:
                wins[0].maximize()  # full screen, like the user asked
            except Exception:
                pass
            time.sleep(0.3)
            _glide_cursor(pyautogui, wins[0].center)
            return True
    except Exception:
        pass
    return False
