"""Urdish → clean English via Groq (H3). Skip if already mostly English (H5)."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request


def ascii_letter_ratio(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    ascii_letters = [c for c in letters if ord(c) < 128]
    return len(ascii_letters) / len(letters)


def should_skip_normalize(text: str, threshold: float = 0.80) -> bool:
    return ascii_letter_ratio(text) >= threshold


def normalize(text: str, api_key: str | None = None) -> dict:
    text = (text or "").strip()
    if not text:
        return {
            "ok": False,
            "text": "",
            "groq_ms": 0.0,
            "skipped": False,
            "error": "empty_input",
            "pass_through": True,
        }

    if should_skip_normalize(text):
        return {
            "ok": True,
            "text": text,
            "groq_ms": 0.0,
            "skipped": True,
            "error": None,
            "pass_through": False,
        }

    key = api_key or os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        return {
            "ok": False,
            "text": text,
            "groq_ms": 0.0,
            "skipped": False,
            "error": "missing_GROQ_API_KEY",
            "pass_through": True,
        }

    body = {
        "model": "llama-3.1-8b-instant",
        "temperature": 0.2,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Convert Urdu / Urdish / Hinglish interview speech into clear "
                    "natural English for a job interview. Output ONLY the English "
                    "sentence(s). No quotes, no explanation."
                ),
            },
            {"role": "user", "content": text},
        ],
    }
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        groq_ms = (time.perf_counter() - t0) * 1000.0
        out = payload["choices"][0]["message"]["content"].strip()
        return {
            "ok": True,
            "text": out,
            "groq_ms": round(groq_ms, 2),
            "skipped": False,
            "error": None,
            "pass_through": False,
        }
    except (urllib.error.URLError, urllib.error.HTTPError, KeyError, IndexError, TimeoutError) as exc:
        groq_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "text": text,
            "groq_ms": round(groq_ms, 2),
            "skipped": False,
            "error": str(exc),
            "pass_through": True,
        }
