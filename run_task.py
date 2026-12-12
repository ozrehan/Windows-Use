"""DeskPilot task runner (CLI).

One task at a time: type it when asked, or pass it on the command line.
Reads config.json next to this file for the model and agent settings.

Default mode is text: Windows-Use reads the screen through the
Windows accessibility tree, so each step is fast and no big model
needs to load on the graphics card.

Vision mode is for apps the text tree cannot see (games, canvas apps):
pass --vision as the first argument, tick Vision in the window, or set
"use_vision": true in config.json. It sends screenshots to the vision
model (qwen2.5vl:3b by default) instead of the chat model, and it is slower.
The model the run needs (chat or vision) downloads once, on first
use, if it is not there.
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

# The agent's log lines contain emoji. On a plain Windows console that
# can crash the run, so force UTF-8 output with safe fallbacks.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))


def load_config():
    """Settings from config.json; sane defaults if it is missing."""
    try:
        with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


CFG = load_config()
MODEL = CFG.get("model", "qwen2.5:3b")
VISION_MODEL = CFG.get("vision_model", "qwen2.5vl:3b")
OLLAMA_URL = CFG.get("ollama_url", "http://localhost:11434")
USE_VISION = bool(CFG.get("use_vision", False))
USE_ANNOTATION = bool(CFG.get("use_annotation", False))
MODE = CFG.get("mode", "flash")
if MODE not in ("flash", "normal"):
    MODE = "flash"
try:
    MAX_STEPS = int(CFG.get("max_steps", 25))
except (TypeError, ValueError):
    MAX_STEPS = 25
if CFG.get("telemetry", True) is False:
    os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")

# Which brain the agent uses. "auto" means: cloud model if an API key
# is present (api_key.txt or DESKPILOT_API_KEY), else local Ollama.
# Cloud is much smarter and faster than the small local model, but it
# needs internet and a free API key. The key never goes in config.json
# (that file is public on GitHub) - only in api_key.txt on this laptop.
PROVIDER = str(CFG.get("provider", "auto")).lower()
CLOUD_PROVIDER = str(CFG.get("cloud_provider", "google")).lower()
CLOUD_MODEL = CFG.get("cloud_model", "gemini-2.5-flash")
# Default model per cloud. Gemini's free limits fit the agent's big
# screen prompts; Groq's free tier caps at 8k tokens a minute, which
# a busy screen exceeds, so Groq suits simple tasks only.
CLOUD_MODELS = {"groq": "openai/gpt-oss-120b", "google": "gemini-2.5-flash"}
SMOOTH_CURSOR = CFG.get("smooth_cursor", True)

ARGS = sys.argv[1:]
if ARGS and ARGS[0] == "--vision":
    USE_VISION = True
    ARGS = ARGS[1:]
elif ARGS and ARGS[0] == "--text":
    USE_VISION = False
    ARGS = ARGS[1:]
TASK = " ".join(ARGS).strip()
if not TASK:
    TASK = input("What should DeskPilot do on your computer? ").strip()
if not TASK:
    print("No task given. Run the file again and type a task.")
    raise SystemExit(0)

# Fast path first: simple tasks run directly in seconds, no model wait.
# Anything the fast path does not understand falls to the AI agent.
if CFG.get("quick_actions", True):
    _started = time.time()
    try:
        from quick_actions import try_quick

        _handled, _message = try_quick(TASK)
    except Exception:
        _handled, _message = False, ""
    if _handled:
        print(f"Task: {TASK}")
        if _message:
            print(_message)
        print(f"Done in {time.time() - _started:.1f} seconds.")
        raise SystemExit(0)

def _load_api_keys():
    """All saved cloud keys by provider: env var, then api_key.txt.

    api_key.txt holds one key per line, so a Google key and a Groq
    key can live together: DeskPilot uses the best one first and
    falls back automatically - paste each key once, never swap again.
    """
    keys = {}
    env_key = os.environ.get("DESKPILOT_API_KEY", "").strip()
    if env_key:
        keys[_detect_provider(env_key)] = env_key
    try:
        with open(os.path.join(HERE, "api_key.txt"), encoding="utf-8") as f:
            for line in f:
                key = line.strip()
                if key:
                    keys.setdefault(_detect_provider(key), key)
    except Exception:
        pass
    return keys


def _ollama_up():
    try:
        urllib.request.urlopen(OLLAMA_URL.rstrip("/") + "/api/tags", timeout=5)
        return True
    except Exception:
        return False


def _model_present(wanted):
    """True if Ollama already has this exact model downloaded."""
    try:
        with urllib.request.urlopen(
            OLLAMA_URL.rstrip("/") + "/api/tags", timeout=5
        ) as resp:
            names = [m.get("name", "") for m in json.load(resp).get("models", [])]
    except Exception:
        return False
    return wanted in names or (wanted + ":latest") in names


def _model_supports_tools(wanted):
    """True unless Ollama says the model cannot call tools.

    Unknown answers count as True: only a definite no stops the run.
    The local vision model cannot call tools, so without this check
    vision mode fails three retries deep with a raw error.
    """
    try:
        req = urllib.request.Request(
            OLLAMA_URL.rstrip("/") + "/api/show",
            data=json.dumps({"model": wanted}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            caps = json.load(resp).get("capabilities", [])
        if not caps:
            return True
        return "tools" in caps
    except Exception:
        return True


def _ensure_model(wanted):
    """Download the model once if it is missing, or explain why not.

    Returns True when the model is ready, False when the run must stop.
    The agent used to fail with a bare 404 when the model was missing;
    now the runner fixes that itself, however it was launched.
    """
    if _model_present(wanted):
        return True
    print(f"Model {wanted} is not downloaded yet.")
    print("Downloading it now, one time only. This can take a while")
    print("on a slow connection, so please wait.")
    for attempt in (1, 2):  # one retry: a dropped download resumes
        try:
            pulled = subprocess.run(["ollama", "pull", wanted], check=False)
        except FileNotFoundError:
            print("The ollama command was not found. Run")
            print("start-deskpilot.bat once so Ollama is installed,")
            print("then try the task again.")
            return False
        if pulled.returncode == 0:
            return True
        if attempt == 1:
            print("Download did not finish. Trying once more...")
    print(f"Could not download {wanted}. Check your")
    print("internet, then try the task again.")
    return False


def _detect_provider(key):
    """Which cloud a key belongs to, from its prefix.

    Groq keys start with gsk_, Google AI Studio keys with AIza.
    Paste either one in the window; DeskPilot picks the right cloud.
    """
    if key.startswith("gsk_"):
        return "groq"
    if key.startswith("AIza"):
        return "google"
    return CLOUD_PROVIDER


API_KEYS = _load_api_keys()

# Brain candidates in order: best first, automatic fallback when a
# free limit is hit, so one saved key setup works forever. Gemini
# Flash first (smartest free brain, huge token limit, sees
# screenshots), then Flash-Lite (its own separate free quota), then
# Groq as last backup. Vision drops Groq: it cannot see screenshots
# and call tools at the same time.
CANDIDATES = []
if PROVIDER in ("groq", "google"):
    _model = CFG.get("cloud_model") or CLOUD_MODELS[PROVIDER]
    CANDIDATES = [(PROVIDER, _model, API_KEYS.get(PROVIDER, ""))]
elif PROVIDER == "auto":
    if API_KEYS.get("google"):
        CANDIDATES.append(("google", "gemini-2.5-flash", API_KEYS["google"]))
        CANDIDATES.append(
            ("google", "gemini-2.5-flash-lite", API_KEYS["google"]))
    if API_KEYS.get("groq") and not USE_VISION:
        CANDIDATES.append(
            ("groq", CLOUD_MODELS["groq"], API_KEYS["groq"]))

USE_CLOUD = bool(CANDIDATES)
ACTIVE_CLOUD = CANDIDATES[0][0] if CANDIDATES else CLOUD_PROVIDER
ACTIVE_MODEL = CANDIDATES[0][1] if CANDIDATES else MODEL
API_KEY = CANDIDATES[0][2] if CANDIDATES else ""

if USE_CLOUD:
    if not API_KEY:
        print(f"Cloud mode needs a free API key for {ACTIVE_CLOUD}.")
        print("Get one, then paste it in the Cloud key box in the")
        print("DeskPilot window and press Save key. Never put the key")
        print("in config.json - that file is public on GitHub.")
        raise SystemExit(1)
else:
    # Ollama must be answering before the agent starts, or every step
    # fails. If it is down, try to start it ourselves before giving up,
    # so this error mostly never reaches the user.
    if not _ollama_up():
        print("Ollama is not running. Starting it now...")
        _spawned = False
        try:
            subprocess.Popen(
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            _spawned = True
        except FileNotFoundError:
            pass  # not installed; the clear error below covers it
        if _spawned:
            for _ in range(15):
                if _ollama_up():
                    break
                time.sleep(1)
    if not _ollama_up():
        print("Ollama is not running. Double-click start-deskpilot.bat")
        print("again - it starts Ollama and checks the model for you.")
        raise SystemExit(1)
    ACTIVE_MODEL = VISION_MODEL if USE_VISION else MODEL
    if not _ensure_model(ACTIVE_MODEL):
        raise SystemExit(1)
    if USE_VISION and not _model_supports_tools(ACTIVE_MODEL):
        print(f"Vision mode cannot work with {ACTIVE_MODEL}: it does")
        print("not support tool calling, so it cannot click or type.")
        print("Untick Vision to use the cloud model, or paste a free")
        print("Google Gemini key (aistudio.google.com) in the window")
        print("for cloud vision that can control apps.")
        raise SystemExit(1)

print(f"Task: {TASK}")
if USE_VISION and USE_CLOUD:
    print(f"Vision mode: {ACTIVE_CLOUD} {ACTIVE_MODEL} seeing screenshots.")
    print("Big model, fast, and it can see apps the text list cannot.")
elif USE_VISION:
    print(f"Vision mode: seeing screenshots with {ACTIVE_MODEL}. Slower,")
    print("but it can see apps the text list cannot.")
elif USE_CLOUD:
    print(f"Cloud mode: {ACTIVE_CLOUD} {ACTIVE_MODEL}. Big model, fast.")
    print("Reading the screen as text; the thinking happens in the cloud.")
else:
    print("Text mode: reading the screen as text. Fast.")
print("DeskPilot will now click and type on your screen. Watch it work.")
print("Press Ctrl+C in this window to stop it at any time.")
print()
if USE_CLOUD:
    print("Starting the agent. Each step will appear below as it")
    print("happens: what the agent is thinking, and every click or keypress.")
else:
    print("Starting the agent. The first step is the slowest - the model")
    print("is loading and thinking. Each step will appear below as it")
    print("happens: what the agent is thinking, and every click or keypress.")
print()

_CLOUD_CLASSES = {}
try:
    from windows_use import Agent

    if USE_CLOUD:
        try:
            from windows_use.providers.google import ChatGoogle

            _CLOUD_CLASSES["google"] = ChatGoogle
        except Exception:
            pass
        try:
            from windows_use.providers.groq import ChatGroq

            _CLOUD_CLASSES["groq"] = ChatGroq
        except Exception:
            pass
        if ACTIVE_CLOUD not in _CLOUD_CLASSES:
            raise ImportError(f"no provider class for {ACTIVE_CLOUD}")
    else:
        from windows_use.providers.ollama import ChatOllama
except Exception as exc:  # noqa: BLE001 - plain message, not a traceback
    print("The agent package could not load, so the task cannot run.")
    print(f"Detail: {exc}")
    print("Run start-deskpilot.bat once so everything is installed,")
    print("then try the task again.")
    raise SystemExit(1)


def _install_smooth_cursor():
    """Make the cursor glide to each click like a human hand.

    The agent normally teleports the cursor with SetCursorPos. Wrap
    it so the cursor travels in small eased steps and lands exactly
    on target - you see it move, open, click and type like a person.
    Guarded so it can never break a run.
    """
    if sys.platform != "win32" or not SMOOTH_CURSOR:
        return
    try:
        import ctypes

        import windows_use.uia as uia_pkg
        import windows_use.uia.controls as controls
        import windows_use.uia.core as core
    except Exception:
        return
    original = core.SetCursorPos
    user32 = ctypes.windll.user32

    class _Point(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    def smooth(x, y):
        try:
            pt = _Point()
            user32.GetCursorPos(ctypes.byref(pt))
            x0, y0 = pt.x, pt.y
            dist = ((x - x0) ** 2 + (y - y0) ** 2) ** 0.5
            if dist >= 8:
                steps = max(12, min(45, int(dist / 28)))
                for i in range(1, steps + 1):
                    t = i / steps
                    ease = t * t * (3 - 2 * t)  # smoothstep
                    original(int(x0 + (x - x0) * ease),
                             int(y0 + (y - y0) * ease))
                    time.sleep(0.016)
        except Exception:
            pass
        return original(x, y)

    core.SetCursorPos = smooth
    controls.SetCursorPos = smooth
    uia_pkg.SetCursorPos = smooth


_install_smooth_cursor()

# Make sure the agent's step-by-step log is actually shown (INFO level).
# Without this, a changed log setting could leave the log silent.
try:
    from windows_use.cli.config import apply_logging_config

    apply_logging_config("INFO")
except Exception:
    pass

INSTRUCTIONS = [
    # --- How to work: visible GUI first, like a person ---
    "You control a real Windows desktop for the user, who is "
    "watching. Work visibly with the mouse and keyboard: open apps "
    "with the App tool by name, move the cursor to buttons and "
    "click them, type in the app window in front of the user.",
    "Do NOT use the Shell tool to open apps, create documents, or "
    "send messages. No python scripts, no COM automation, no "
    "PowerShell tricks. Shell is only for checking whether a file "
    "exists. If you catch yourself writing a script, stop and use "
    "the app's own buttons instead.",
    "Never say a step is done unless you actually did it and saw "
    "the result on screen. Before finishing, verify: the document "
    "is open showing the text, the PDF file was saved, the "
    "WhatsApp message shows in the chat. If a step is blocked "
    "(for example WhatsApp asks for QR login), finish what you "
    "can and say exactly what is blocked. Never claim you sent, "
    "saved, or opened something you did not.",
    "Break big tasks into steps and keep going until the whole "
    "task is fully done. If one way fails, try another way "
    "instead of repeating the same action. Repeating an action "
    "that changed nothing is a loop - change approach.",
    "The user's task may contain spelling mistakes. Understand "
    "what they meant and do that. When asked to write about a "
    "topic, compose the content yourself and type the composed "
    "text into the app. Never type the instruction itself.",
    "Always maximize every app window you open so it fills the "
    "whole screen before working in it.",
    # --- Windows desktop knowledge ---
    "Windows layout: taskbar along the bottom with the Start "
    "button and Search box on the left, pinned apps in the "
    "middle, system tray and clock on the right. Desktop icons "
    "sit on the left of the screen. To open an app, use the App "
    "tool with its name (Word, WhatsApp, Chrome, File Explorer) "
    "and wait for its window, then maximize it.",
    "Microsoft Word: after launching, click 'Blank document'. "
    "Click in the page and type the content there, in front of "
    "the user. Save with Ctrl+S, choose Documents, give a clear "
    "file name, Save. For PDF: File menu, Save As, choose PDF as "
    "the file type (or File, Export, Create PDF), Save. Then "
    "open the saved PDF so the user sees it. Word's ribbon is at "
    "the top: File, Home, Insert, Layout tabs.",
    "WhatsApp desktop app (never WhatsApp Web in a browser "
    "unless the user asks for the browser): chat list on the "
    "left, search box at the top of the chat list ('Search or "
    "start new chat'). Click the search box, type the group or "
    "person name, click the matching chat to open it. The "
    "message box is at the bottom of the chat. To send a file: "
    "click the attach (paperclip or +) button beside the "
    "message box, choose Document, pick the file in the file "
    "picker, then click the send arrow. Wait until the file "
    "appears in the chat before finishing.",
    "File Explorer: folders on the left (Desktop, Documents, "
    "Downloads), files in the middle, address bar on top. "
    "Double-click opens. Downloads from the internet land in "
    "the Downloads folder.",
    "When a task needs a picture or file from the internet, "
    "download it to Downloads first, then use it in the app.",
]


def _is_quota_error(error):
    text = str(error or "").lower()
    return any(mark in text for mark in (
        "429", "resource_exhausted", "rate_limit", "rate limit",
        "quota", "too many requests"))


def _run_once(provider, model, key, task):
    if USE_CLOUD:
        llm = _CLOUD_CLASSES[provider](model=model, api_key=key)
    else:
        llm = ChatOllama(model=model, host=OLLAMA_URL)
    agent = Agent(
        llm=llm,
        mode=MODE,  # flash: lightweight prompts, faster steps
        use_vision=USE_VISION,  # True: screenshots go to the model
        use_annotation=USE_ANNOTATION,
        use_accessibility=True,  # read the screen as text via Windows
        max_steps=MAX_STEPS,
        instructions=INSTRUCTIONS,
    )
    return agent.invoke(task=task)


# Heartbeat: the first model call can take a minute or two, and the
# agent prints nothing until it answers. Without this the log looks
# frozen. A line every 30 seconds proves it is still alive.
_stop_heartbeat = threading.Event()


def _heartbeat():
    while not _stop_heartbeat.wait(30):
        print(
            "Still working... waiting for the model to answer.",
            flush=True,
        )


threading.Thread(target=_heartbeat, daemon=True).start()
try:
    attempts = CANDIDATES if USE_CLOUD else [("local", ACTIVE_MODEL, "")]
    result = None
    for index, (provider, model, key) in enumerate(attempts):
        if USE_CLOUD and provider not in _CLOUD_CLASSES:
            continue
        task = TASK
        if index > 0:
            # A free limit stopped the previous brain mid-task. The
            # agent sees the current screen, so it can pick up where
            # things stand instead of starting over blindly.
            task = (
                TASK + " (Note: a previous attempt was interrupted "
                "by a rate limit. Look at the current screen, keep "
                "what is already done, and finish the task.)")
        result = _run_once(provider, model, key, task)
        error = getattr(result, "error", None)
        if _is_quota_error(error) and index + 1 < len(attempts):
            nxt = attempts[index + 1]
            print(f"Free limit hit on {provider} {model}. Switching "
                  f"to {nxt[0]} {nxt[1]} automatically - no key "
                  "change needed.", flush=True)
            continue
        break
finally:
    _stop_heartbeat.set()

# Report the real outcome. A failed agent run must say so plainly and
# exit non-zero, so the window shows Error instead of a false Done.
_error = getattr(result, "error", None)
_is_done = getattr(result, "is_done", None)
_content = getattr(result, "content", None)
print()
if _error or _is_done is False:
    print("Could not finish the task.")
    if _error:
        print(f"Reason: {_error}")
    print("Try the task again with simpler words, or send this log to Lupus.")
    raise SystemExit(1)
if _content:
    print(_content)
print("Done.")
