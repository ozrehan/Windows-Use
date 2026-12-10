"""DeskPilot task runner (CLI).

One task at a time: type it when asked, or pass it on the command line.
Reads config.json next to this file for the model and agent settings.

Uses the local Ollama model with NO vision model: Windows-Use reads the
screen through the Windows accessibility tree (text), so each step is
fast and no big model needs to load on the graphics card.
"""
import json
import os
import sys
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
MODEL = CFG.get("model", "mistral:latest")
OLLAMA_URL = CFG.get("ollama_url", "http://localhost:11434")
USE_VISION = bool(CFG.get("use_vision", False))
MODE = CFG.get("mode", "flash")
if MODE not in ("flash", "normal"):
    MODE = "flash"
try:
    MAX_STEPS = int(CFG.get("max_steps", 25))
except (TypeError, ValueError):
    MAX_STEPS = 25
if CFG.get("telemetry", True) is False:
    os.environ.setdefault("ANONYMIZED_TELEMETRY", "false")

TASK = " ".join(sys.argv[1:]).strip()
if not TASK:
    TASK = input("What should DeskPilot do on your computer? ").strip()
if not TASK:
    print("No task given. Run the file again and type a task.")
    raise SystemExit(0)

# Ollama must be answering before the agent starts, or every step fails.
try:
    urllib.request.urlopen(OLLAMA_URL.rstrip("/") + "/api/tags", timeout=5)
except Exception:
    print("Ollama is not running. Double-click start-deskpilot.bat")
    print("again - it starts Ollama and checks the model for you.")
    raise SystemExit(1)

print(f"Task: {TASK}")
print("DeskPilot will now click and type on your screen. Watch it work.")
print("Press Ctrl+C in this window to stop it at any time.")
print()

from windows_use import Agent
from windows_use.providers.ollama import ChatOllama

llm = ChatOllama(model=MODEL, host=OLLAMA_URL)
agent = Agent(
    llm=llm,
    mode=MODE,  # flash: lightweight prompts, faster steps
    use_vision=USE_VISION,  # False: no screenshots to the model
    use_accessibility=True,  # read the screen as text via Windows
    max_steps=MAX_STEPS,
)
result = agent.invoke(task=TASK)
print()
print("Done.")
try:
    print(result.content)
except Exception:
    print(result)
