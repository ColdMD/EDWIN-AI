# EDWIN Assistant MK III — Start here

**Your original EDWIN Rajdhani hologram interface is preserved.** The ZIP is a source-based Windows app, not a signed `.exe` installer.

1. Extract everything to a folder such as `Documents\EDWIN`.
2. Install Python 3.11 or 3.12 and tick **Add Python to PATH**.
3. Double-click `START_EDWIN.bat`. Keep its command window open.
4. EDWIN opens in its own desktop window using the Windows Edge WebView2 runtime, not a browser tab. In **Setup**, connect your Gemini API key.
5. Agent Mode starts enabled while the local companion is running. Normal **Send** and microphone input remain chat. Enter `open notepad` and click **Plan Windows Action**; **review the proposed steps**, then click **Approve & Execute**. Every action still requires your approval.
6. The interface keeps F4 Mute, Esc Interrupt, the original EDWIN animated head, and the three character modes.

**Optional:** Run `INSTALL_ADVANCED_FEATURES.bat` for local Whisper, OpenCV facial verification, and standard AES ZIP compression. Run `INSTALL_BROWSER_AUTOMATION.bat` for Playwright Chromium. Models and third-party keys are not included.

**Archive tools:** Run `".venv\Scripts\python.exe" edwin_cli.py --help` in a terminal. Example protected archive:

`".venv\Scripts\python.exe" edwin_cli.py archive create "C:\YourFolder" "C:\backup.edw" --format edw --threads 4 --ask-password`

This creates a recursive, AES-256-GCM encrypted archive, a `.sha256` checksum, timestamped JSON manifest, and detailed `.log.jsonl` progress/errors. You must remember your password; there is no recovery key.

**Agent limits:** Agent actions require explicit approval and only support allowlisted tools. It cannot promise to control every app/website. Wav2Lip neural video is **optional batch inference**, not live 3D mouth tracking. Windows automation, camera, paid APIs, and heavy models need testing on your own Windows computer.

See `docs/DEVELOPER_GUIDE.md` for all options, encryption format differences, biometric warnings, CLI commands, architecture and tests.
