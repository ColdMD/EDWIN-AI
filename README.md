# EDWIN Windows Assistant MK III

A local-first **Windows desktop AI assistant** combining a futuristic Rajdhani hologram interface (`pywebview` + Edge WebView2) with a **security-gated FastAPI companion** for human-approved Windows desktop automation, isolated Playwright browser control, local SQLite FTS5 memory, AES-256-GCM archival, and multi-engine voice interaction.

---

## Key Features

- **Windows Automation, Screen Vision & Write Anywhere**
  - Natural-language planning via Google Gemini (`make_plan`) plus instant **offline deterministic shortcuts** (`open notepad`, `play believer in youtube`, `read my screen`, `write a prompt about AI in chatgpt`, `write Hello in notepad`, `volume up`, `minimize chrome`, `screenshot`, `system status`).
  - **Screen Vision & Visual Clicking:** `read_screen` and `/screen/analyze` capture the active screen/window for Windows `Windows.Media.Ocr`, UIAutomation inspection, and Gemini Multimodal Vision (when keyed) or local Ollama/OCR summaries; `click_text` locates buttons, links, and labels on screen by name via UIA + OCR word bounding boxes (`"click Save"`).
  - **Write Anywhere & YouTube Playback:** `write_in_app` focuses or launches apps (or opens/targets ChatGPT) via Win32 + UIAutomation to write prompts/text anywhere; `play_youtube` resolves and plays the top matching video directly.
  - Routine Windows actions run from the Command field without opening an execution panel; success is reported only after Windows confirms the application launch. Sensitive actions still require confirmation. Automation and routine-action approval settings remain under Setup.
  - **Allowlisted tools:** Every plan is schema-validated against allowlisted tools (`TOOLS`); no raw shell/PowerShell/Python eval is exposed, and file writes are confined to `outputs/`.
- **Keyless Live Internet Search, Multi-Turn Context, Ollama & Voice**
  - Current-information requests use the full question to search relevant topics through `/assistant/reply` (`backend/internet.py`), with recent-news dates checked against publisher pages when available (otherwise explicitly marked as news-index dates) and clickable publisher links. If live results are unavailable, EDWIN says so instead of inventing an answer. The same endpoint tracks multi-turn context, can use local Ollama, reads public webpages, checks live weather, solves math, syncs `MemoryStore` notes, and supports Edge Neural TTS with browser speech fallback.
- **Security-First Local Architecture**
  - Binds exclusively to `127.0.0.1` on an ephemeral port with a per-launch `x-edwin-token`, `Host` and `Origin` checks, and `Cache-Control: no-store`.
  - Loopback proxies for Gemini (`/gemini/proxy`) and VoiceStudio (`/voice/voicestudio`) prevent key leakage in URLs, block private/link-local/metadata SSRF targets, and enforce payload limits.
- **Desktop UI & Hologram HUD**
  - Standalone Windows desktop window powered by `pywebview` (`edgechromium`) with native fullscreen support (`F11` / UI toggle) and three visual modes (Orb, Animated Head, Ring).
  - Live system telemetry (CPU / RAM) and keyboard safety controls (`F4` mute, `Esc` cancel between steps, PyAutoGUI corner failsafe).
- **Speech, Memory, Biometrics & Encrypted Archives**
  - **Voice:** Browser Web Speech, Microsoft Edge Neural TTS (`edge-tts`), optional local `Faster-Whisper` ASR + `Piper` neural TTS, VoiceStudio, and ElevenLabs support.
  - **Local Memory & Task History:** Opt-in SQLite + FTS5 note retrieval (`MemoryStore`) and persisted approved-job logs (`TaskStore`).
  - **Encrypted Archiver (`edwin_cli.py`):** Recursive ZIP, custom AES-256-GCM `.edw` format (scrypt KDF + streaming authenticated decryption), optional WinZip AES (`pyzipper`), 7-Zip/SFX, SHA-256 sidecars, and JSONL audit logs.
  - **Opt-in Extras:** OpenCV LBPH webcam verification gate (`EDWIN_REQUIRE_FACE=1`) and optional offline batch Wav2Lip video rendering.

---

## Architecture

```text
START_EDWIN.bat
   │
   ▼
server.py  ──►  http://127.0.0.1:<random_port>/  (per-launch x-edwin-token)
   │
   ├── ui/index.html              Hologram HUD, chat, voice, Agent Mode approval panel
   ├── backend/agent.py           Offline deterministic shortcuts + Gemini JSON planner
   ├── backend/actions.py         Allowlisted Windows, Win32 window, & Playwright actions
   ├── backend/archive_tools.py   Recursive ZIP, AES-256-GCM (.edw), SHA-256 & JSONL logs
   ├── backend/memory_store.py    Opt-in SQLite + FTS5 searchable local notes
   ├── backend/task_store.py      SQLite approved-task execution history
   ├── backend/speech_engine.py   Edge TTS, SpeechRecognition/SAPI, optional Whisper & Piper
   ├── backend/biometrics.py      Opt-in OpenCV LBPH webcam verification convenience check
   ├── backend/neural_lipsync.py  Optional offline Wav2Lip batch MP4 renderer
   └── edwin_cli.py               CLI for archives, memory, speech, biometrics & lipsync
```

---

## Quick Start (Windows 10 / 11)

1. **Install Python 3.11 or 3.12** from [python.org](https://www.python.org/downloads/windows/) (check **Add Python to PATH**).
2. **Clone this repository** and double-click `START_EDWIN.bat`.
   - On first run, it creates `.venv\`, installs `requirements.txt`, and opens the EDWIN desktop window via Edge WebView2.
   - Keep the terminal window open while using EDWIN.
3. **Connect Gemini (optional for chat & multi-step planning):**
   - Open **Setup** inside EDWIN and enter your Gemini API key.
   - Offline shortcuts (e.g. `open notepad`, `screenshot`, `system status`, `volume up`, `type: Hello`) work immediately without an API key.
4. **Optional Modules:**
   - Run `INSTALL_BROWSER_AUTOMATION.bat` to download Playwright's isolated Chromium browser for `browser_*` tools.
   - Run `INSTALL_ADVANCED_FEATURES.bat` to install `pyzipper`, `opencv-contrib-python`, and `faster-whisper`.

---

## CLI Usage

```powershell
# Create a recursive ZIP with SHA-256 sidecar, manifest, and JSONL audit log
.venv\Scripts\python.exe edwin_cli.py archive create "C:\Path\To\Folder" "C:\Backups\project.zip" --format zip --threads 4

# Create an AES-256-GCM encrypted .edw archive (prompts securely for password)
.venv\Scripts\python.exe edwin_cli.py archive create "C:\Path\To\Folder" "C:\Backups\project.edw" --format edw --ask-password

# Verify checksum and decrypt an .edw archive
.venv\Scripts\python.exe edwin_cli.py archive verify "C:\Backups\project.edw"
.venv\Scripts\python.exe edwin_cli.py archive decrypt "C:\Backups\project.edw" "C:\Backups\restored.zip" --ask-password

# Local SQLite FTS5 memory
.venv\Scripts\python.exe edwin_cli.py memory add "My favorite editor is VS Code"
.venv\Scripts\python.exe edwin_cli.py memory search "editor"
```

---

## Running Tests

Run the automated backend/API suite and mocked UI smoke test:

```powershell
# Backend & advanced feature tests (28 tests)
.venv\Scripts\python.exe -m pytest -v tests/test_backend.py tests/test_advanced.py

# Headless UI & approval-flow smoke test (uses Edge + mocked companion)
.venv\Scripts\python.exe tests/browser_smoke.py
```

Or double-click `RUN_TESTS.bat` on Windows.

---

## Project Structure

| Path | Purpose |
| :--- | :--- |
| `server.py` | FastAPI local companion, token/Origin auth, proxies, and `pywebview` desktop launcher |
| `backend/agent.py` | Offline shortcut parser, Gemini planning client, and strict plan validator |
| `backend/actions.py` | 30 allowlisted Windows, Win32, filesystem, web, and Playwright actions |
| `backend/archive_tools.py` | Multithreaded SHA-256 manifest archiver + AES-256-GCM `.edw` encryption |
| `backend/memory_store.py` | SQLite FTS5 local memory store |
| `backend/task_store.py` | SQLite task outcome persistence |
| `backend/speech_engine.py` | Edge TTS, Whisper, Piper, and SpeechRecognition/Windows SAPI integration |
| `backend/biometrics.py` | Opt-in OpenCV LBPH face template enrollment & verification |
| `backend/neural_lipsync.py` | Optional offline Wav2Lip batch video renderer |
| `ui/index.html` | Single-file Rajdhani hologram HUD and Agent Mode bridge |
| `edwin_cli.py` | Command-line utility entrypoint |
| `tests/` | `pytest` unit/API tests and Playwright UI smoke test |
| `docs/DEVELOPER_GUIDE.md` | Detailed technical reference, crypto spec, and environment variables |

---

## Honest Limitations

- Desktop control (`pyautogui`, Win32 `user32`, `os.startfile`) is Windows-specific and cannot bypass UAC secure prompts.
- Playwright browser automation uses an isolated browser context and does not reuse your personal Chrome profile or logins.
- OpenCV LBPH face verification (`EDWIN_REQUIRE_FACE=1`) is a convenience gate only and is not spoof-proof; never rely on it instead of OS authentication.
- Wav2Lip integration is offline batch rendering (generating an MP4 after inference), not real-time 3D phoneme rigging.
- See [SAFETY_AND_FEATURES.md](SAFETY_AND_FEATURES.md) and [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md) for full details.

---

## License

Licensed under the [MIT License](LICENSE).
