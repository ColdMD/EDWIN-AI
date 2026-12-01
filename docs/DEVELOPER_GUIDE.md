# EDWIN Windows Assistant MK III — Developer Guide

**Build:** local Windows desktop assistant with optional AI plug-ins. **Runtime:** Python 3.11+, FastAPI, vanilla HTML/CSS/JavaScript, Windows 10/11. The single-page interface is based on the user's supplied EDWIN design. No administrator rights are requested by default.

## Architecture

```text
START_EDWIN.bat
   |
   v
server.py  --> http://127.0.0.1:<random port>/
   |             (random x-edwin-token injected into the served page)
   +-- ui/index.html: HUD, chat, animations, voice, Agent Mode, optional modules
   +-- backend/agent.py: Gemini action plan / deterministic offline shortcuts
   +-- backend/actions.py: allowlisted Windows/browser/file/backup actions
   +-- backend/archive_tools.py: recursively create, manifest, log, SHA256, AES
   +-- backend/memory_store.py: SQLite + FTS5 local note storage and retrieval
   +-- backend/task_store.py: persisted approved-task history (SQLite)
   +-- backend/biometrics.py: optional OpenCV LBPH webcam enrollment / verify
   +-- backend/speech_engine.py: optional Faster-Whisper + Piper adapter
   +-- backend/neural_lipsync.py: optional Wav2Lip batch inference adapter
   +-- edwin_cli.py: argparse CLI for archive, memory, biometric, speech, lipsync
```

Agent execution: the user types a task and explicitly clicks **Plan Windows Action** → Gemini suggests up to ten allowlisted tool calls (or a deterministic offline shortcut) → server schema-validates the plan → the user reviews it → clicking **Approve & Execute** queues the plan → a bounded worker pool executes it while `EXECUTION_LOCK` serializes desktop input. Ordinary **Send** and microphone input continue to use chat while Agent Mode is enabled. Status is polled; cancellation stops before the next tool call. A running action cannot always be interrupted in the middle. No arbitrary shell execution is permitted. Approved task outcomes are saved to a local SQLite history; API keys are not persisted by the server.

## Quick start

1. Extract the distribution to a writable folder (e.g. `Documents\EDWIN`).
2. Install **Python 3.11 or 3.12** and select **Add to PATH** in the installer.
3. Run `START_EDWIN.bat`. The first run creates `.venv` and installs the base requirements.
4. EDWIN opens in a standalone desktop window backed by the Windows Edge WebView2 runtime. Its fullscreen button and F11 shortcut use the native pywebview window API; standalone browser mode uses the browser Fullscreen API. In **Setup**, paste a working Gemini API key and click Connect. Normal chat and the existing visual HUD remain available.
5. Agent Mode starts enabled while the local companion is running. Normal Send and microphone input remain chat. Try `open notepad` with **Plan Windows Action**, review the plan, then click Approve. To type in a particular visible window, ask EDWIN to type the text in that window (for example, `type Hello in Chrome`); the reviewed action targets its window title. Without a named target, EDWIN waits three seconds for you to focus the destination.
6. For Playwright browser automation, run `INSTALL_BROWSER_AUTOMATION.bat` once. It uses a fresh browser context, **not** your existing Chrome profile.

For optional advanced libraries, run `INSTALL_ADVANCED_FEATURES.bat`. This installs AES ZIP, OpenCV-contrib and Faster-Whisper. **No large model checkpoints or voices are bundled.** Check that each optional library supports your installed Python version. The advanced installer may require internet access.

## Command line

From the project directory, use `.venv\Scripts\python.exe edwin_cli.py ...` (Windows), or `python edwin_cli.py ...` after you activate the environment.

```powershell
# Standard recursive ZIP, concurrent SHA256 preflight, creation timestamp and log
python edwin_cli.py archive create "C:\Users\Me\Documents\Project" "C:\Users\Me\Desktop\project.zip" --format zip --threads 8 --level 7

# Authenticated AES-256-GCM wrapper around a ZIP; prompts for password (safe from process listing)
python edwin_cli.py archive create "C:\Users\Me\Documents\Project" "C:\Users\Me\Desktop\project.edw" --format edw --ask-password

# Verify the sidecar SHA-256 and decrypt
python edwin_cli.py archive verify "C:\Users\Me\Desktop\project.edw"
python edwin_cli.py archive decrypt "C:\Users\Me\Desktop\project.edw" "C:\Users\Me\Desktop\restored.zip" --ask-password

# Standard AES-256 ZIP, install optional pyzipper first
python edwin_cli.py archive create "C:\Users\Me\Documents\Project" "C:\Users\Me\Desktop\project.zip" --format aeszip --ask-password

# Native multithreaded LZMA2 archive using installed 7-Zip
python edwin_cli.py archive create "C:\Users\Me\Documents\Project" "C:\Users\Me\Desktop\project.7z" --format 7z --threads 8

# Native self-extracting Windows executable; requires full 7-Zip with SFX support
python edwin_cli.py archive create "C:\Users\Me\Documents\Project" "C:\Users\Me\Desktop\project.exe" --format sfx --threads 8

# Local memory
python edwin_cli.py memory add "My preferred code editor is VS Code"
python edwin_cli.py memory search "code editor"
python edwin_cli.py memory list --limit 20
python edwin_cli.py memory delete 1
```

All archives add three external sidecars: `<archive>.sha256`, `<archive>.manifest.json`, and `<archive>.log.jsonl`. The manifest records UTC creation time, original file paths, file count, byte sizes, and a SHA256 per input file. Logs contain timestamps, progress, failure information, and final checksum. A standard ZIP and AES ZIP additionally contain `EDWIN_MANIFEST.json`. A `.edw` encapsulates the standard ZIP under encryption. An archive's checksum is for accidental corruption detection; **SHA256 alone is not a digital signature** and cannot establish the sender's identity.

### AES encryption details and formats

- `edw` (works with base dependencies): streams an ordinary ZIP into an **AES-256-GCM** authenticated encrypted file. The key is derived via **scrypt N=32768, r=8, p=1**, using a random 16-byte salt and 12-byte nonce. The 16-byte GCM tag detects corruption or a wrong password. Only `edwin_cli.py archive decrypt` understands `.edw` directly. Decryption verifies the authentication tag **before promoting** the temporary output to the final path. Large `.edw` files stream rather than loading the entire archive in RAM.
- `aeszip` (optional `pyzipper`): creates a conventional WinZip-compatible **AES-256-encrypted ZIP**. Files inside it are not decryptable by Python's built-in `zipfile` or every ZIP extractor. Use 7-Zip or another AES-aware extractor.
- `7z` and `sfx`: use the **installed 7-Zip command-line executable**; 7-Zip supports real multithreaded LZMA2 creation (`-mmt=N`). Windows SFX requires a 7-Zip build with an SFX module and must be created **on Windows**. The user must explicitly execute SFX output; EDWIN does **not** auto-run it.
- Password-protected `7z`/SFX via external 7-Zip is blocked unless `--allow-password-argv` is provided, because passing the password to the external process **may expose it in the process command line**. Prefer `edw`/`aeszip`. The CLI NEVER accepts the password as a positional argument: use `--ask-password` or `--password-env NAME`.
- For ZIP creation with the standard library, Python compresses member entries sequentially; `--threads` accelerates **preflight hashing**. For true parallel compression, use installed 7-Zip in `7z` mode (and `sfx` when supported).

Recursion walks subdirectories, excludes symbolic links, and refuses to write output inside the input directory (preventing self-inclusion). Archive creation and EDW decryption refuse to overwrite an existing destination or archive sidecar. Files are read, not modified. The user must ensure backups contain no unintended secrets. Very large folders should be archived from the CLI instead of Agent Mode. The archive Agent Mode shortcut creates only **unencrypted** ZIPs under `outputs/`; do not paste encryption passwords into Gemini commands.

## Opt-in OpenCV face verification

Install optional OpenCV-contrib. Enroll only your own face with a camera in a private setting:

```powershell
python edwin_cli.py biometric enroll
python edwin_cli.py biometric verify
python edwin_cli.py biometric status
```

Enrollment captures multiple webcam frames for OpenCV Haar face detection and local LBPH training, then saves **only a trained facial template**, not original webcam photos, under `%USERPROFILE%\.edwin-assistant\face_template.yml` (or `EDWIN_DATA_DIR`). To require a successful local verification **in addition to** the existing approval button for every agent execution, set `EDWIN_REQUIRE_FACE=1` in the environment before starting the server. This is a convenience check only: OpenCV LBPH is vulnerable to photo/video spoofing and cannot replace a strong Windows login, account password, Windows Hello, or a hardware factor. Leave it disabled if no camera is present. Templates stay local; deletion of the template disables enrollment.

## Multilingual transcription — Faster-Whisper

Use **Setup → RECORD & TRANSCRIBE WITH WHISPER**, grant microphone permission, speak for up to 20 seconds, click again to stop. EDWIN uploads that audio to the local loopback server. The configured Faster-Whisper model transcribes and inserts editable text into the Command box; it does not auto-submit it to Gemini. The `tiny`, `base`, and `small` multilingual models are supported from the GUI; CLI can also choose `medium`. Model weights are downloaded on first use by Faster-Whisper. Default CPU inference uses int8; performance and multilingual accuracy vary by model and hardware. Audio is temporarily saved for inference and deleted afterward.

```powershell
python edwin_cli.py speech transcribe "C:\recording.wav" --model tiny --language en
```

## Neural speech — Piper, ElevenLabs and VoiceStudio

The supplied interface already offers browser voices, VoiceStudio's OpenAI-compatible endpoint, and ElevenLabs cloud voices. Browser speech recognition language coverage depends on the browser's recognition service; browser TTS can use only voices installed by the OS/browser. Replies carry a language hint into speech selection, and the browser will use a matching installed voice or ask its speech engine to select by language instead of assigning an unrelated first voice. For languages without a local voice, configure a multilingual VoiceStudio or ElevenLabs model. The added **Piper · local neural TTS** option requires the separate Piper executable and compatible ONNX voice model files. Set `EDWIN_PIPER_BINARY` to the executable (or add it to PATH), and `EDWIN_PIPER_MODEL` to an existing `.onnx` model path **before** starting `START_EDWIN.bat`.

```powershell
python edwin_cli.py speech synthesize "Hello, I am EDWIN" "C:\Temp\greeting.wav"
```

Piper returns generated WAV audio through `/speech/synthesize`, which the EDWIN avatar can animate using its existing audio-envelope lip-sync. In desktop mode, VoiceStudio synthesis is sent through the authenticated loopback `/voice/voicestudio` proxy, avoiding browser CORS requirements. The proxy permits localhost HTTP or public HTTPS hosts, rejects private-network destinations, and caps returned audio at 25 MB. Gemini chat and model verification likewise use the authenticated loopback `/gemini/proxy`; its paths are restricted to model listing and text generation. Keys are forwarded in memory and are not written to server storage. Static-HTML mode continues to call providers directly and therefore still depends on browser CORS. ElevenLabs and VoiceStudio keys and accounts are **not included**, and live providers may require a paid account/quota. No copyrighted movie voice samples are bundled.

## Wav2Lip / Audio2Face-style neural animation

**The integration in this build is an optional offline Wav2Lip adapter, not NVIDIA Audio2Face streaming.** The existing EDWIN faceted hologram retains immediate audio-driven lip motion. Wav2Lip can generate a more natural talking-face **MP4 video after inference** if a compatible face source, checkpoint, repository, PyTorch environment, and `ffmpeg` are installed. It cannot render the original triangular 3D polygon mesh with arbitrary bone deformation, and it cannot promise truly real-time neural lip sync without additional GPU engineering.

The Wav2Lip upstream project is available at [Rudrabha/Wav2Lip](https://github.com/Rudrabha/Wav2Lip). Follow that project's model, environment, licensing and checkpoint setup instructions (personal/research/non-commercial license). No model weights, repo source, or generated face data is included in EDWIN. Use a face image/video you own or are authorized to use.

Set `EDWIN_WAV2LIP_REPO`, `EDWIN_WAV2LIP_CHECKPOINT`, and `EDWIN_WAV2LIP_FACE` to the repository folder, a model `.pth` checkpoint, and the user-provided face image/video. Then generate speech in EDWIN, click **RENDER LAST VOICE WITH WAV2LIP (BATCH)**, and after inference a preview video appears temporarily over the HUD. The browser sends the last speech audio only to the local server. The output MP4 is saved under `outputs/`.

```powershell
python edwin_cli.py lipsync render "C:\Temp\voice.wav" "C:\Temp\talking_face.mp4"
```

For genuine GPU low-latency phoneme-synced animation, an external real-time renderer (e.g. Audio2Face/ACE) and a riggable avatar would be a separate integration project. Do not describe this Wav2Lip batch adapter as true real-time neural animation.

## Local memory and background work

`backend/memory_store.py` uses SQLite with FTS5 when supported; otherwise it uses SQL `LIKE` search. Notes are **opt-in**: save or search via the settings buttons or the CLI; EDWIN does not silently record the contents of all conversations into the retrieval database. Notes are plain-text local files and should not contain passwords or other secrets. A memory search in Agent Mode is still a reviewed action.

`backend/task_store.py` records approved task outcomes in SQLite (`tasks.sqlite3`) for later review from `/agent/history`. The server has a bounded two-worker queue; a lock serializes desktop mouse/keyboard actions. Tasks keep progressing while the EDWIN browser tab is minimized **provided the server process stays open**. Closing the command window stops them; there is no persistent background Windows service, remote monitoring, unapproved scheduling, or unattended actions.

## Security boundaries

- Server listens on `127.0.0.1` only. Every privileged request checks Host, Origin, and the random per-launch `x-edwin-token`; remote clients should not have access. The served HTML receives this ephemeral token via server-side injection.
- In desktop mode, Gemini keys go from the UI through the authenticated loopback proxy to Google's API; Agent Mode uses the local planner. VoiceStudio requests also use an authenticated loopback proxy. Keys are not written to server storage. Do not share browser profiles or HTML after inserting keys.
- Agent typing can target a uniquely matching visible window by title after the user reviews and approves the plan. Without a named target, the user must focus the destination during the three-second delay. All desktop actions remain allowlisted and approval-gated; unrestricted shell, administrator, or unattended access is intentionally unavailable.
- Incoming AI plans are untrusted and validated against a fixed tool allowlist. No arbitrary PowerShell/cmd, registry modification, or privileged elevation is included. The agent cannot click UAC secure desktop prompts.
- File reads and internet fetches are constrained in `actions.py`; use per-task approval and review proposed destinations. An approved task may still cause unwanted changes; test with harmless documents first.
- `/speech/transcribe` and `/lipsync/render` accept at most 25 MB; model inference may consume CPU/GPU resources. Temporary files are removed. The Wav2Lip video remains only in `outputs/` until manually deleted.
- Executable self-extracting archives and biometric templates deserve special care. Do not execute unexpected SFX files or use webcam matching as strong authentication.

## Tests and limitations

Run `python -m pytest -q tests/test_backend.py tests/test_advanced.py` for the backend tests. Run `python tests/browser_smoke.py` when Chromium/Playwright is available. `RUN_TESTS.bat` wraps backend tests on Windows. Unit tests include recursive archives, encrypted/decrypted round trips, wrong passwords and tampering, manifest checksums, safe paths, memory search, task persistence, token and Origin checks, unauthorized plan rejection, and optional-module error reporting. Browser smoke uses **mocked local server replies**; it does not prove that a Windows desktop, remote Gemini API, voice providers, model checkpoint or webcam works on another machine.

### Future work

Potential improvements beyond this build: stronger biometric authentication through Windows Hello, actual GPU real-time 3D facial-rig animation, model-optimized on-device agents, secured encrypted local memory at rest, richer OCR and computer vision, more granular approval controls, and signed Windows installers.
