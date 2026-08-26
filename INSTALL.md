# Install EchoVox Live (free, Chrome)

This is **open source**. There is **no Chrome Web Store listing** (Google charges $5). Anyone can install from this GitHub ZIP.

**Bring your own OpenRouter API key.** No key is bundled.

## Chrome (worldwide)

1. Download **Source code (zip)** from the latest GitHub Release, or Code → Download ZIP.
2. Unzip. You need the inner **`extension`** folder (the one that contains `manifest.json`).
3. Open Chrome → `chrome://extensions`
4. Turn **Developer mode** ON (top right).
5. **Load unpacked** → select the `extension` folder.
6. Click the EchoVox icon → paste **your** OpenRouter key → **Save key**.
7. Upload a clone WAV (≥8s of your speech).
8. Open YouTube (or any tab) → **Tab Voice ON**.

Optional: WhatsApp Web / Meet → **Call Mic ON** → pick **EchoVox Virtual Microphone**.

Get a key: https://openrouter.ai/keys

## Microsoft Edge (free store later)

Same ZIP works in Edge: `edge://extensions` → Developer mode → Load unpacked → `extension` folder.

## Limits

- Tab Voice changes what **you** hear, not other YouTube viewers.
- Delay is STT + TTS (not lip-sync).
- After some tab switches, click **Tab Voice ON** again (Chrome `tabCapture` gesture rule).
