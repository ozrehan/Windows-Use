# DeskPilot — AI that runs your Windows

**DeskPilot** is an AI agent that does tasks on your Windows computer:
you type what you want in plain English, and it opens apps, clicks
buttons, types, scrolls, and runs commands — on your real screen, like
a person would.

> Working brand. It can be renamed to **Elvyo** later.

## Why DeskPilot

- **It does the work.** Not a chatbot, not a plan — it moves the mouse
  and keyboard and finishes the task.
- **Fast.** It reads the screen as text through Windows' own
  accessibility tree, not screenshots, so no big vision model runs per
  step. Decisions come from a small local model.
- **Free and fully local.** No account, no API key, no payment, nothing
  leaves your machine. The model runs on your own computer with Ollama.
- **One double-click to set up.** No manual installs.

## Install — one double-click

1. Unzip `deskpilot.zip` anywhere, e.g. `C:\deskpilot\`.
2. Double-click `start-deskpilot.bat`.
   It does everything by itself: Python 3.12 (installs it if missing),
   the app environment, the agent package, Ollama (installs and starts
   it if missing), and the qwen2.5 model. Nothing is manual.
   Later runs are fast: finished steps are skipped.
3. The DeskPilot window opens. Type a task, press **Run**, watch it
   work. While DeskPilot is in control, a **blue glow frames the
   whole screen** with a "DESKPILOT IS CONTROLLING" label, so it is
   always obvious the AI is clicking and typing. The glow is
   click-through and disappears the moment the task ends. Press
   **Stop** any time to stop it for real.

If a setup step fails, the window says so in plain words and stops —
it never pretends the setup worked. Fix the message, then
double-click the file again to retry.

## How to use it

Type a task in the window, for example:

- `Open Notepad and type hello world`
- `Open Calculator and work out 128 times 46`
- `Open Chrome and search for the weather in Hyderabad`

Start with harmless tasks and watch it work before giving it anything
important. The agent clicks and types directly on your computer.
Spelling mistakes are fine — DeskPilot understands what you meant.

While it works, a glowing blue frame hugs the edges of your screen
and a floating bubble at the top says what it is doing ("Opening
Excel for you..."), so you always know it is in control. Apps open
full screen. Press **Esc** at any moment to take back control
instantly, or use the Stop button.

## Voice — talk to it, it talks back

Press **Talk**, say your task ("open WhatsApp and message Jashwanth
hi"), press Talk again. DeskPilot hears you with a speech model
running on your own laptop (faster-whisper, downloaded once on first
use), runs the task, and speaks the result back in a natural voice.
Untick **Voice replies** to silence it. Voice packages install
automatically on first setup; if they ever fail, text mode keeps
working and the window says so.

Prefer the terminal? The same engine runs from the command line:

```
.venv\Scripts\python.exe run_task.py "Open Notepad and type hello"
```

Settings live in `config.json`: provider (`auto` — cloud when an
`api_key.txt` is present, else local; the key prefix picks Groq or
Google), cloud model (`gemini-2.5-flash` on Google), local chat
model (`qwen2.5:3b`),
vision model (`qwen2.5vl:3b`), vision off by default, fast path on,
flash mode, max 25 steps, telemetry off. Edit it and restart — no
code changes needed. The local chat model is qwen2.5 3B on purpose:
at about 2 GB it fits fully on a 4 GB graphics card, so it answers
fast for its size, and it handles the agent's tool calls well. A
cloud model is still much smarter and faster — see above.

## How it reads the screen

Every normal Windows app tells Windows what its buttons are — their
names, types, and positions. DeskPilot reads that list (the
accessibility tree, the same thing screen readers use) as text and
sends it to the local model, which picks what to click. No screenshot
goes to a model each step, which is why it is fast.

## Fast path — simple tasks run in seconds

Simple tasks skip the model entirely and run directly, so they finish
in seconds instead of waiting on the AI:

- `Open Notepad and type hello world`
- `Open Calculator`
- `Open Chrome`
- `Type hello`

Anything more complicated goes to the AI agent as before. Turn the
fast path off with `"quick_actions": false` in `config.json`.

## Vision mode

Text reading is fast, but it can't see apps that draw their own
interface — games, some canvas-based apps. For those, turn Vision on:

- Tick **Vision** in the DeskPilot window before pressing Run, or
- run `run_task.py --vision "your task"` from the terminal, or
- set `"use_vision": true` in `config.json` to make it the default.

Vision mode sends screenshots to the cloud model instead of reading
the screen as text. It needs a **Google Gemini key** (see the cloud
section below): Gemini sees the screenshots and still clicks and
types. The local vision model cannot call tools, so it cannot
control apps — DeskPilot says so plainly instead of failing
mid-task. Vision is slower than text mode, so use it only when the
text list can't see the app. Set `"use_annotation": true` in
`config.json` if you want the buttons labelled on the screenshots —
it can help accuracy on cluttered screens.

## Better, faster model (cloud)

The local model (qwen2.5 3B) is small, so it is limited and slow on a
laptop graphics card. A cloud model is much bigger and faster.
**Google Gemini 2.5 Flash** is the recommended brain: its free
limits are big enough for the agent's screen prompts, and it can
see screenshots for Vision mode. Groq's GPT-OSS 120B also works for
simple tasks, but Groq's free tier caps at 8,000 tokens a minute
and a busy screen (WhatsApp, a big web page) exceeds that, so
multi-step tasks stop mid-way. Free tiers are not unlimited, they
need internet, and screen contents go to the cloud provider while
a task runs.

To turn it on, one step:

1. Get a free API key — Google Gemini at aistudio.google.com
   (recommended), or Groq at console.groq.com.
2. Paste the key into the **Cloud key** box in the DeskPilot window
   and press **Save key**. DeskPilot saves it to `api_key.txt`
   itself and recognises which cloud the key belongs to. That is
   all: DeskPilot picks the cloud model automatically when the key
   is saved, and falls back to the local model when there is no key.

**Never put the key in `config.json`** — that file is public on
GitHub. `api_key.txt` stays on your laptop only; never share it or
commit it. Vision mode needs the Google key: the local vision
model cannot call tools, so it cannot click or type.

## What it can do

Open, switch, and resize windows. Click, type, scroll, drag, and use
keyboard shortcuts. Run PowerShell commands and read their output.
Read and write files. Scrape web pages. Manage Windows virtual
desktops. Remember things between steps.

## Honest limits

- **Young upstream project.** DeskPilot is built on Windows-Use
  (started March 2026, a few hundred stars). It is less battle-tested
  than older tools. If a task fails, the log shows why.
- **Text-tree reading can't see everything.** Apps that draw their own
  interface (games, some canvas-based apps) don't list their buttons
  as text, so the agent can't see them that way. Use Vision mode for
  those (see above) — it sees the screen, but it is slower.
- **Vision mode is not yet proven on real Windows either.** It is
  wired to the same agent the text mode uses, with the vision model
  swapped in, but only a real Windows laptop can prove it end to end.
- **The first step is the slowest.** When a task starts, the model
  loads and thinks before it does anything, and nothing appears in
  the log until it answers — that can take a minute or two on the
  first run. The log now shows a "Still working..." line every 30
  seconds so you can tell it is alive, then every step as it happens.
  If nothing appears for more than 3 minutes, press Stop and retry.
- **Not yet tested on real Windows by us.** The wiring was verified
  against the real windows-use 0.8.1 source and all local checks pass,
  but only a real Windows laptop can prove it end to end.
- **It acts directly.** There is no approval step before each click.
  Don't give it passwords or ask it to delete things until you trust
  it. Best practice is a test machine or VM for risky tasks.
- **Local model, local limits.** Qwen2.5 3B is small and fast; it can
  misunderstand a complicated task. Short, clear tasks work best.

## Roadmap

- Voice input: speak a task, hear the result.
- Scheduled tasks: do this every morning at 9.
- Multi-agent: specialist agents for files, browser, and coding.
- Rename to Elvyo when Rehan says so.

## Attribution and licence

DeskPilot is a fork of **Windows-Use** by Jeomon George
([Jeomon/Windows-Use](https://github.com/Jeomon/Windows-Use)), MIT
licence. The library code in `windows_use/` is the original project,
unchanged; DeskPilot adds the product face on top (`app.py`,
`run_task.py`, `config.json`, `start-deskpilot.bat`, this README).
DeskPilot itself is MIT licensed — see `LICENSE`.

Original project links: [Windows-Use on
GitHub](https://github.com/Jeomon/Windows-Use) · [PyPI
windows-use](https://pypi.org/project/windows-use/)
