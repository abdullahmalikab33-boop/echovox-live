#!/usr/bin/env python3
"""Preflight hard gate for live Start — machine-readable codes."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", str(Path(__file__).resolve().parents[1])))
ENROLL = ROOT / "samples" / "real" / "enroll_long.wav"


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


def run_preflight(models: dict | None = None) -> dict:
    """Refuse live Start unless all checks pass (unless ECHOVOX_LIVE_MOCK)."""
    from audio_devices import doctor_audio, load_live_config, mock_mode

    codes: list[str] = []
    models = models or {}
    cfg = load_live_config()

    # Keys
    try:
        from key_vault import load_keys

        keys = load_keys()
    except Exception:
        keys = {}
    or_key = (keys.get("OPENROUTER_API_KEY") or os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not or_key and not mock_mode() and not _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        codes.append("NO_OPENROUTER_KEY")

    # Clone enroll required for live
    use_clone = bool(models.get("use_clone", cfg.get("use_clone", True)))
    if use_clone and not ENROLL.is_file():
        if not mock_mode() and not _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
            codes.append("NO_ENROLL")
    if not use_clone and not mock_mode() and not _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")):
        codes.append("CLONE_REQUIRED")

    audio = doctor_audio(cfg)
    for c in audio.get("codes") or []:
        if c not in codes:
            codes.append(c)

    # Zoom cannot be auto-verified — informational only
    warnings = list(audio.get("warnings") or [])
    if "SET_ZOOM_MIC_TO_CABLE_OUTPUT" not in warnings:
        warnings.append("SET_ZOOM_MIC_TO_CABLE_OUTPUT")
    warnings.append("MIC_ANY_LAPTOP_OR_USB")
    warnings.append("SPEAKER_ANY_LAPTOP_OR_USB")

    ok = len(codes) == 0
    return {
        "ok": ok,
        "codes": codes,
        "warnings": warnings,
        "audio": audio,
        "enroll_exists": ENROLL.is_file(),
        "use_clone": use_clone,
        "openrouter_present": bool(or_key),
        "mock": mock_mode() or _truthy(os.environ.get("ECHOVOX_LIVE_MOCK")),
        "output_mode": (cfg.get("output_mode") or "cable"),
    }
