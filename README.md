# EchoVox Live

Open-source browser extension: rewrite **active-tab speech** (YouTube etc.) into **your clone voice**, plus optional virtual mic for WhatsApp Web / Meet / Zoom Web.

**MIT licensed. No bundled API key — each user adds their own OpenRouter key.**

## Install (free)

See **[INSTALL.md](INSTALL.md)** — Chrome: Download ZIP → Load unpacked. No $5 Chrome Web Store fee.

## Privacy

See **[docs/privacy.md](docs/privacy.md)**. Audio/text go to OpenRouter using *your* key. Keys stay in `chrome.storage.local`.

## Limits

Tab Voice changes what **you** hear locally. Not lip-sync. Music clones poorly.

## Dev

```powershell
.\scripts\pack_extension_store.ps1
node scripts\MOCK_browser_only.mjs
```
