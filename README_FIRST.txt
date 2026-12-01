EDWIN WINDOWS ASSISTANT — MK III
================================

WHAT THIS IS
The supplied EDWIN Rajdhani hologram interface plus a real Python companion
running ONLY on your Windows PC. Normal EDWIN chat/Gemini/voice is preserved.
Agent Mode adds approved Windows and browser actions.

QUICK START (WINDOWS 10/11)
1. Extract the ZIP into an ordinary folder (for example Documents\EDWIN).
2. Install Python 3.11 or newer from https://www.python.org/downloads/windows/
   Check "Add python.exe to PATH" if prompted.
3. Double-click START_EDWIN.bat. The first launch creates .venv and downloads
   dependencies. Keep the black terminal window open during use.
4. EDWIN opens in its own desktop window using the Windows Edge WebView2 runtime.
5. For AI planning, open Setup and connect a working Gemini API key.
6. AGENT MODE is enabled by default while the local companion is running.
   Normal Send and microphone input remain chat; use PLAN WINDOWS ACTION to
   send a computer task to the agent.
7. READ the preview plan carefully. Click APPROVE & EXECUTE to run it.
8. F4 mutes the mic; Esc interrupts voice and requests cancellation between
   desktop actions. Moving the mouse to a screen corner also trips
   PyAutoGUI's emergency stop.

TYPE INTO ANY VISIBLE WINDOW
Ask EDWIN to type your text in an application's window (for example,
"type Hello in Chrome"). Review the target and text in the plan before approval.
Without a named target, EDWIN waits three seconds for you to focus the intended
window. Only visible windows can be targeted; arbitrary shell/admin access and
unapproved actions are intentionally unavailable.

OPTIONAL BROWSER AUTOMATION
Run INSTALL_BROWSER_AUTOMATION.bat once (large Chromium download). This
supports an isolated Playwright-controlled browser with CSS-selector actions.
It is a SEPARATE browser session: your Chrome profile/login does NOT transfer.
Manual task and site login may be needed. Chromium closes when an approved
browser task finishes. Ordinary OPEN_URL works without this installation.

EXAMPLES
  open notepad
  launch calculator
  start visual studio code
  open google chrome
  search web for latest space science articles
  open https://example.com
  screenshot
  list windows
  type: My assignment introduction
  Create a short introduction in Notepad
  Open a public website and summarize its information
  Save an outline as a Markdown file to the EDWIN outputs folder
  Open a browser page and extract readable text

CAPABILITIES
- Windows apps: Notepad, Calculator, Paint, Explorer, Task Manager, VS Code,
  Edge/Chrome if installed and launchable.
- Desktop mouse, keyboard, focus-by-window-title, text paste, hotkeys and scroll.
- Screen capture to outputs (local files); inspect results in the folder.
- Public internet page reading, browser search and URL opening.
- Playwright browser navigation, page reading, clicking, filling and screenshots.
- Read text files / list folders after explicit approval.
- Create NEW text, Markdown, HTML, JSON, Python or CSV files in outputs only.
- Live CPU and memory indicators when running through the companion.
- Gemini-based natural language plans; simple commands work without an API key.

IMPORTANT LIMITS
- This is not a magical unrestricted agent. It can perform the listed actions
  with explicit human consent. It cannot control UAC secure prompts, bypass
  logins, operate every app reliably, or guarantee arbitrary website automation.
- A plan is created from the task description BEFORE inspecting a new page.
  If it needs current page details, do inspection first, then send a follow-up.
- Browser SpeechRecognition and voice generation require compatible browser,
  microphone permission, provider settings and (for cloud voices) working keys.
  Microphone language support depends on the browser's recognition service;
  browser speech voices depend on voices installed in Windows. Choose Auto reply
  language for language detection, and use a multilingual TTS provider if the
  browser has no suitable installed voice.
- Gemini and VoiceStudio depend on your REAL keys, quotas and provider servers.
- Desktop actions run only on Windows. Windows automation was not live-tested
  in the Linux build environment; please test on your own Windows computer.
- This is not installed as a Windows service; it stops when the terminal closes.
- No tool accepts arbitrary shell commands, executable files or Python eval.
- Every computer action requires an explicit approval click. Actions are logged.
- Some approved actions can still alter data. Review every step and use
  non-sensitive test documents before real accounts or important files.
- For targeted typing, name the visible window in your request and verify it
  in the plan. Without a target name, focus the destination during the
  three-second delay.

SECURITY
- Local server binds 127.0.0.1 only, uses a random per-launch token and checks
  request origins. It does not expose a network control port.
- Your Gemini key is sent from the EDWIN UI to the local planning server and
  onward to Google's API for planning. The server does not store it on disk.
  The base EDWIN UI may optionally retain it in the browser session.
- Never post a ZIP/HTML copy of your configured browser/session online.
- Screenshots remain inside the outputs folder unless you manually share them.

HOW TO STOP
Press Esc to request cancellation; requests stop between actions, not
mid-keystroke. Moving mouse to screen corner triggers PyAutoGUI failsafe.
Close the terminal window to stop the local server.

DEVELOPER CHECKS
  python -m pip install -r requirements.txt
  python -m pytest -q tests

NOT A BINARY EXE
This package includes Python source and a Windows .BAT launcher, not a compiled
signed installer. Running it first time requires Python and internet access.


MK III ADVANCED ADDITIONS
- README: QUICKSTART_WINDOWS.md / docs/DEVELOPER_GUIDE.md
- CLI: python edwin_cli.py --help
- Archive: recursive ZIP, AES-256-GCM EDW, optional AES ZIP and Windows SFX, SHA256, JSONL logs and UTC timestamps
- Local memory with SQLite FTS5; approved tasks run in a bounded background queue
- Optional OpenCV biometric verification at approval, Whisper transcription, Piper neural voice, Wav2Lip batch video
- Tests: RUN_TESTS.bat or python -m pytest -q tests
- No pretrained models, paid keys, or copyright-restricted voices included.
