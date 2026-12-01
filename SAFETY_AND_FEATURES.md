# EDWIN Windows Companion

The EDWIN hologram, Rajdhani styling, Gemini chat, original voice integrations and head/React/Sentinel modes run in a standalone desktop window. Agent Mode starts enabled while the local companion is running; every action plan still requires explicit approval before execution.

## Security and privacy

The server listens on `127.0.0.1` and creates an ephemeral authentication token per process. No raw shell or Python code execution is available. Every action requires the operator to click **Approve & Execute**. Read actions such as file inspection or clipboard access also require approval. Screenshot outputs stay in `outputs/`.

A job is limited to 10 planned actions. Browser automation uses a separate Playwright Chromium session; it cannot inherit real Chrome's passwords. The F4 shortcut controls the original microphone. Esc requests cancellation, which is checked between steps, not while keys are being pressed. PyAutoGUI emergency-stop remains enabled.

## Honest limitations

This is a practical starter desktop agent, not an unrestricted autonomous system. Website selectors, authentication, Windows UAC prompts, changing layouts, background browser tabs, and complex multi-step flows may need additional user directions. Gemini is required for arbitrary natural-language plans. Live Windows integrations and production API keys must be verified on the target Windows machine.

Docs: [Gemini API](https://ai.google.dev/gemini-api/docs), [Playwright Python](https://playwright.dev/python/docs/intro).
