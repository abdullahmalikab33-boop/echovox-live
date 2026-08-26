# Tauri desktop (Phase W3 — deferred)

Localhost dashboard is the v1 daily driver (`http://127.0.0.1:8787`).

When ready for Win+Mac tray + virtual mic:

- Scaffold Tauri 2 under `desktop/`
- Audio: cpal + VB-CABLE (Windows) / BlackHole (macOS)
- Reuse `live/realtime_twoway.py` + vault via sidecar or HTTP to localhost API

Do not block working-mode acceptance on this folder.
