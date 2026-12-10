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
The vision model downloads once, on first use, if it is not there.
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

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

# Ollama must be answering before the agent starts, or every step fails.
try:
    urllib.request.urlopen(OLLAMA_URL.rstrip("/") + "/api/tags", timeout=5)
except Exception:
    print("Ollama is not running. Double-click start-deskpilot.bat")
    print("again - it starts Ollama and checks the model for you.")
    raise SystemExit(1)

ACTIVE_MODEL = VISION_MODEL if USE_VISION else MODEL

if USE_VISION:
    # Vision needs a model that can see images. The chat model cannot, so the
    # vision model runs instead. Download it once, on first use only.
    have_vision_model = False
    try:
        with urllib.request.urlopen(
            OLLAMA_URL.rstrip("/") + "/api/tags", timeout=5
        ) as resp:
            have_vision_model = any(
                m.get("name", "").startswith(VISION_MODEL.split(":")[0])
                for m in json.load(resp).get("models", [])
            )
    except Exception:
        pass
    if not have_vision_model:
        print(f"Vision model {VISION_MODEL} is not downloaded yet.")
        print("Downloading it now, one time only. This can take a while")
        print("on a slow connection, so please wait.")
        try:
            pulled = subprocess.run(
                ["ollama", "pull", VISION_MODEL], check=False
            )
        except FileNotFoundError:
            pulled = None
            print("The ollama command was not found. Run")
            print("start-deskpilot.bat once so Ollama is installed,")
            print("then try the vision task again.")
            raise SystemExit(1)
        if pulled is None or pulled.returncode != 0:
            print(f"Could not download {VISION_MODEL}. Check your")
            print("internet, then try the vision task again.")
            raise SystemExit(1)

print(f"Task: {TASK}")
if USE_VISION:
    print(f"Vision mode: seeing screenshots with {ACTIVE_MODEL}. Slower,")
    print("but it can see apps the text list cannot.")
else:
    print("Text mode: reading the screen as text. Fast.")
print("DeskPilot will now click and type on your screen. Watch it work.")
print("Press Ctrl+C in this window to stop it at any time.")
print()
print("Starting the agent. The first step is the slowest - the model")
print("is loading and thinking. Each step will appear below as it")
print("happens: what the agent is thinking, and every click or keypress.")
print()

from windows_use import Agent
from windows_use.providers.ollama import ChatOllama

# Make sure the agent's step-by-step log is actually shown (INFO level).
# Without this, a changed log setting could leave the log silent.
try:
    from windows_use.cli.config import apply_logging_config

    apply_logging_config("INFO")
except Exception:
    pass

llm = ChatOllama(model=ACTIVE_MODEL, host=OLLAMA_URL)
agent = Agent(
    llm=llm,
    mode=MODE,  # flash: lightweight prompts, faster steps
    use_vision=USE_VISION,  # True: screenshots go to the model
    use_annotation=USE_ANNOTATION,  # True: label buttons on screenshots
    use_accessibility=True,  # read the screen as text via Windows
    max_steps=MAX_STEPS,
)

# Heartbeat: the first model call can take a minute or two, and the
# agent prints nothing until it answers. Without this the log looks
# frozen. A line every 30 seconds proves it is still alive.
_stop_heartbeat = threading.Event()


def _heartbeat():
    while not _stop_heartbeat.wait(30):
        print(
            "Still working... waiting for the model to answer. "
            "This is normal on the first step.",
            flush=True,
        )


threading.Thread(target=_heartbeat, daemon=True).start()
try:
    result = agent.invoke(task=TASK)
finally:
    _stop_heartbeat.set()
print()
print("Done.")
try:
    print(result.content)
except Exception:
    print(result)
