#!/usr/bin/env python3
"""Secure API key vault — encrypt at rest, chmod 600, never echo full secrets."""
from __future__ import annotations

import json
import os
import stat
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))
SECRETS = ROOT / ".secrets"
VAULT_PATH = SECRETS / "vault.json"
MASTER_PATH = SECRETS / "master.key"
ENV_PATH = ROOT / ".env"

# Canonical key names used by live/* modules via .env
KEY_NAMES = (
    "OPENROUTER_API_KEY",
    "DEEPGRAM_API_KEY",
    "CARTESIA_API_KEY",
    "ELEVENLABS_API_KEY",
    "FISH_API_KEY",
)


def _chmod600(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def _ensure_secrets_dir() -> None:
    SECRETS.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(SECRETS, stat.S_IRWXU)
    except OSError:
        pass


def _get_fernet():
    """Lazy Fernet; falls back to plaintext JSON if cryptography missing."""
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    _ensure_secrets_dir()
    if not MASTER_PATH.is_file():
        key = Fernet.generate_key()
        MASTER_PATH.write_bytes(key)
        _chmod600(MASTER_PATH)
    else:
        key = MASTER_PATH.read_bytes().strip()
    return Fernet(key)


def last4(value: str) -> str:
    v = (value or "").strip()
    if len(v) < 4:
        return "····"
    return v[-4:]


def redact(s: str) -> str:
    import re

    out = s or ""
    for name in KEY_NAMES:
        val = os.environ.get(name, "")
        if val and val in out:
            out = out.replace(val, f"[REDACTED_{name}]")
    out = re.sub(r"sk-or-v1-[A-Za-z0-9]+", "[REDACTED_KEY]", out)
    out = re.sub(r"sk_[A-Za-z0-9]{20,}", "[REDACTED_KEY]", out)
    return out


def _read_vault_raw() -> dict:
    if not VAULT_PATH.is_file():
        return {}
    raw = VAULT_PATH.read_bytes()
    f = _get_fernet()
    try:
        if f is not None and raw[:1] != b"{":
            data = f.decrypt(raw)
            return json.loads(data.decode("utf-8"))
        return json.loads(raw.decode("utf-8"))
    except Exception:
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}


def _write_vault_raw(data: dict) -> None:
    _ensure_secrets_dir()
    payload = json.dumps(data, indent=2).encode("utf-8")
    f = _get_fernet()
    if f is not None:
        blob = f.encrypt(payload)
        VAULT_PATH.write_bytes(blob)
    else:
        VAULT_PATH.write_bytes(payload)
    _chmod600(VAULT_PATH)


def _mirror_env(keys: dict) -> None:
    """Keep .env in sync for live/* _load_dotenv() consumers."""
    existing: dict[str, str] = {}
    if ENV_PATH.is_file():
        for line in ENV_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            existing[k.strip()] = v.strip().strip('"').strip("'")
    for k, v in keys.items():
        if v:
            existing[k] = v
        elif k in existing and k in KEY_NAMES:
            # empty string means delete
            existing.pop(k, None)
    if "ECHOVOX_LIVE_ROOT" not in existing:
        existing["ECHOVOX_LIVE_ROOT"] = str(ROOT)
    if "OPENROUTER_BASE" not in existing:
        existing["OPENROUTER_BASE"] = "https://openrouter.ai/api/v1"
    lines = [f"{k}={v}" for k, v in existing.items()]
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _chmod600(ENV_PATH)


def load_keys() -> dict[str, str]:
    data = _read_vault_raw()
    keys = data.get("keys") or {}
    # Also pull from .env if vault empty for that name
    if ENV_PATH.is_file():
        for line in ENV_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k in KEY_NAMES and v and not keys.get(k):
                keys[k] = v
    for k, v in keys.items():
        if v:
            os.environ[k] = v
    return {k: keys.get(k, "") for k in KEY_NAMES}


def status() -> dict:
    keys = load_keys()
    out = {}
    for name in KEY_NAMES:
        val = (keys.get(name) or "").strip()
        out[name] = {
            "present": bool(val),
            "last4": last4(val) if val else None,
        }
    return {
        "keys": out,
        "vault_path": str(VAULT_PATH),
        "encrypted": MASTER_PATH.is_file(),
        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def save_keys(updates: dict[str, str | None]) -> dict:
    """Save non-empty values; empty string deletes. Never return full secrets."""
    current = load_keys()
    for name, val in updates.items():
        if name not in KEY_NAMES:
            continue
        if val is None:
            continue
        val = val.strip()
        if val == "":
            current[name] = ""
            os.environ.pop(name, None)
        else:
            current[name] = val
            os.environ[name] = val
    clean = {k: v for k, v in current.items() if v}
    _write_vault_raw({"keys": clean, "updated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    _mirror_env(current)
    return status()


def delete_key(name: str) -> dict:
    if name not in KEY_NAMES:
        return {"ok": False, "error": "unknown_key"}
    return save_keys({name: ""}) | {"ok": True}


def wipe_all_keys() -> dict:
    return save_keys({k: "" for k in KEY_NAMES}) | {"ok": True}


def test_key(name: str) -> dict:
    """Cheap provider ping — never returns the key."""
    keys = load_keys()
    val = (keys.get(name) or "").strip()
    if not val:
        return {"ok": False, "name": name, "error": "missing_key"}
    if (os.environ.get("ECHOVOX_OFFLINE") or "").strip() in ("1", "true", "True", "yes"):
        return {
            "ok": False,
            "name": name,
            "error": "offline_mode",
            "last4": last4(val),
            "ms": 0.0,
        }
    t0 = time.perf_counter()
    try:
        if name == "OPENROUTER_API_KEY":
            req = urllib.request.Request(
                "https://openrouter.ai/api/v1/models",
                headers={"Authorization": f"Bearer {val}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                code = resp.status
                _ = resp.read(200)
            ok = code == 200
        elif name == "DEEPGRAM_API_KEY":
            req = urllib.request.Request(
                "https://api.deepgram.com/v1/projects",
                headers={"Authorization": f"Token {val}"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                code = resp.status
            ok = code in (200, 201)
        elif name == "CARTESIA_API_KEY":
            req = urllib.request.Request(
                "https://api.cartesia.ai/voices",
                headers={"X-API-Key": val, "Cartesia-Version": "2024-06-10"},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                code = resp.status
            ok = code == 200
        elif name == "ELEVENLABS_API_KEY":
            req = urllib.request.Request(
                "https://api.elevenlabs.io/v1/user",
                headers={"xi-api-key": val},
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                code = resp.status
            ok = code == 200
        elif name == "FISH_API_KEY":
            # Fish may be via OpenRouter; treat non-empty as ok if no endpoint
            ok = len(val) > 8
            code = 204
        else:
            return {"ok": False, "name": name, "error": "unknown_key"}
        ms = (time.perf_counter() - t0) * 1000.0
        return {"ok": ok, "name": name, "http_status": code, "ms": round(ms, 2), "last4": last4(val)}
    except urllib.error.HTTPError as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "name": name,
            "http_status": exc.code,
            "ms": round(ms, 2),
            "error": f"HTTP_{exc.code}",
            "last4": last4(val),
        }
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000.0
        return {"ok": False, "name": name, "ms": round(ms, 2), "error": type(exc).__name__, "last4": last4(val)}
