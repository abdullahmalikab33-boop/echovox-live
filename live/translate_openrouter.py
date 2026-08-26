#!/usr/bin/env python3
"""Translate STT text to listen language via OpenRouter chat (Listen tab)."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

LANG_NAMES = {
    "ur": "Urdu",
    "en": "English",
    "hi": "Hindi",
    "ar": "Arabic",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "zh": "Chinese",
    "pt": "Portuguese",
}


def _load_dotenv() -> None:
    root = os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live")
    env_path = os.path.join(root, ".env")
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except OSError:
        pass


def translate(text: str, target_lang: str = "ur", api_key: str | None = None, timeout_s: float = 8.0) -> dict:
    """Translate text to target_lang. Soft-fail with pass_through on error."""
    _load_dotenv()
    text = (text or "").strip()
    target = (target_lang or "ur").strip().lower()[:8]
    lang_label = LANG_NAMES.get(target, target)
    t0 = time.perf_counter()
    if not text:
        return {
            "ok": False,
            "text": "",
            "target_lang": target,
            "translate_ms": 0.0,
            "error": "empty_input",
            "pass_through": True,
        }

    # MOCK / offline
    if (os.environ.get("ECHOVOX_OFFLINE") or "").strip().lower() in ("1", "true", "yes"):
        return {
            "ok": True,
            "text": f"[{target}] {text}",
            "target_lang": target,
            "translate_ms": round((time.perf_counter() - t0) * 1000, 2),
            "error": None,
            "pass_through": False,
            "offline": True,
        }
    if (os.environ.get("ECHOVOX_LIVE_MOCK") or "").strip() in ("1", "true", "yes"):
        return {
            "ok": True,
            "text": f"[{target}] {text}",
            "target_lang": target,
            "translate_ms": round((time.perf_counter() - t0) * 1000, 2),
            "error": None,
            "pass_through": False,
            "mock": True,
        }

    key = (api_key or os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not key:
        return {
            "ok": False,
            "text": text,
            "target_lang": target,
            "translate_ms": round((time.perf_counter() - t0) * 1000, 2),
            "error": "missing_openrouter_key",
            "pass_through": True,
        }

    base = (os.environ.get("OPENROUTER_BASE") or "https://openrouter.ai/api/v1").rstrip("/")
    model = os.environ.get("OPENROUTER_CHAT_MODEL") or "meta-llama/llama-3.1-8b-instruct"
    body = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": (
                    f"You are a meeting interpreter. Translate the user's speech transcript into {lang_label} "
                    f"(lang code {target}). Output ONLY the translation, no quotes or notes."
                ),
            },
            {"role": "user", "content": text},
        ],
        "temperature": 0.2,
        "max_tokens": 256,
    }
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://echovox.local",
            "X-Title": "EchoVox Live Listen",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8")
            status = getattr(resp, "status", 200)
        data = json.loads(raw)
        out = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        if not out:
            return {
                "ok": False,
                "text": text,
                "target_lang": target,
                "translate_ms": round((time.perf_counter() - t0) * 1000, 2),
                "error": "empty_response",
                "http_status": status,
                "pass_through": True,
            }
        return {
            "ok": True,
            "text": out,
            "target_lang": target,
            "translate_ms": round((time.perf_counter() - t0) * 1000, 2),
            "error": None,
            "http_status": status,
            "pass_through": False,
            "model": model,
        }
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "text": text,
            "target_lang": target,
            "translate_ms": round((time.perf_counter() - t0) * 1000, 2),
            "error": f"http_{exc.code}",
            "http_status": exc.code,
            "pass_through": True,
            "auth_fail": exc.code == 401,
        }
    except Exception as exc:
        return {
            "ok": False,
            "text": text,
            "target_lang": target,
            "translate_ms": round((time.perf_counter() - t0) * 1000, 2),
            "error": type(exc).__name__,
            "pass_through": True,
        }
