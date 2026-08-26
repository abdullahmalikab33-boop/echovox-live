"""Download real human LibriSpeech/OpenSLR sample for S13 clone proof (CC BY 4.0)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tarfile
import time
import urllib.request
import wave
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))
REAL = ROOT / "samples" / "real"
OUT_CLONE = ROOT / "out" / "clone"

# Mini LibriSpeech (OpenSLR 31) — smaller than full SLR12, still CC BY 4.0 LibriSpeech
OPENSLR_URL = "https://www.openslr.org/resources/31/dev-clean-2.tar.gz"
LICENSE = "CC BY 4.0 (LibriSpeech / OpenSLR)"
FALLBACK_URL = (
    "https://www.openslr.org/resources/12/dev-clean.tar.gz"
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(1024 * 1024)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def wav_duration_s(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate() or 1)


def _pick_longest_flac(extract_dir: Path) -> tuple[Path, str]:
    """Return (flac_path, transcript_text) for longest FLAC >= 10s if possible."""
    flacs = list(extract_dir.rglob("*.flac"))
    if not flacs:
        raise FileNotFoundError("no flac in archive")
    scored: list[tuple[float, Path]] = []
    for f in flacs:
        # duration via ffprobe
        proc = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(f),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            dur = float((proc.stdout or "0").strip() or 0)
        except ValueError:
            dur = 0.0
        scored.append((dur, f))
    scored.sort(reverse=True)
    best = scored[0][1]
    # LibriSpeech transcript: same stem .trans.txt in speaker dir
    speaker_dir = best.parent
    trans_files = list(speaker_dir.glob("*.trans.txt"))
    transcript = ""
    utt_id = best.stem
    for tf in trans_files:
        for line in tf.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(utt_id + " ") or line.startswith(utt_id + "\t"):
                transcript = line.split(" ", 1)[-1].strip()
                break
        if transcript:
            break
    return best, transcript


def download_internet_human(force: bool = False) -> dict:
    REAL.mkdir(parents=True, exist_ok=True)
    OUT_CLONE.mkdir(parents=True, exist_ok=True)
    dest_wav = REAL / "internet_human_ref.wav"
    meta_path = REAL / "internet_human_ref.meta.json"
    archive = OUT_CLONE / "openslr_download.tar.gz"

    result: dict = {
        "ok": False,
        "url": OPENSLR_URL,
        "license": LICENSE,
        "download_ms": None,
        "archive_sha256": None,
        "wav_sha256": None,
        "duration_s": None,
        "transcript": None,
        "path": str(dest_wav),
    }

    if dest_wav.is_file() and not force and wav_duration_s(dest_wav) >= 8.0:
        result.update(
            {
                "ok": True,
                "download_ms": 0.0,
                "wav_sha256": sha256_file(dest_wav),
                "duration_s": round(wav_duration_s(dest_wav), 3),
                "cached": True,
            }
        )
        if meta_path.is_file():
            prev = json.loads(meta_path.read_text(encoding="utf-8"))
            result["transcript"] = prev.get("transcript")
            result["url"] = prev.get("url", OPENSLR_URL)
            result["archive_sha256"] = prev.get("archive_sha256")
        return result

    url = OPENSLR_URL
    t0 = time.perf_counter()
    try:
        urllib.request.urlretrieve(url, str(archive))
    except Exception:
        url = FALLBACK_URL
        result["url"] = url
        urllib.request.urlretrieve(url, str(archive))
    download_ms = (time.perf_counter() - t0) * 1000.0
    result["download_ms"] = round(download_ms, 2)
    result["archive_sha256"] = sha256_file(archive)
    result["url"] = url

    extract_dir = OUT_CLONE / "openslr_extract"
    if extract_dir.exists():
        import shutil

        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)

    with tarfile.open(archive, "r:gz") as tar:
        # Prefer extracting until we have enough flacs; full extract of mini is fine
        tar.extractall(extract_dir)

    flac, transcript = _pick_longest_flac(extract_dir)
    # Convert to 16k mono wav
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(flac), "-ac", "1", "-ar", "16000", str(dest_wav)],
        capture_output=True,
        check=True,
    )
    dur = wav_duration_s(dest_wav)
    if dur < 8.0:
        raise RuntimeError(f"internet human ref too short: {dur}s")

    # Concatenate more flacs if needed for >=10s target
    if dur < 10.0:
        more = list(extract_dir.rglob("*.flac"))[:5]
        concat_parts = [dest_wav]
        for i, f in enumerate(more):
            p = OUT_CLONE / f"_extra_{i}.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(f), "-ac", "1", "-ar", "16000", str(p)],
                capture_output=True,
                check=True,
            )
            concat_parts.append(p)
        lst = OUT_CLONE / "_ih_concat.txt"
        lst.write_text(
            "\n".join(f"file '{p.resolve()}'" for p in concat_parts) + "\n",
            encoding="utf-8",
        )
        tmp_out = OUT_CLONE / "_ih_merged.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(tmp_out)],
            capture_output=True,
            check=True,
        )
        dest_wav.write_bytes(tmp_out.read_bytes())
        dur = wav_duration_s(dest_wav)

    result.update(
        {
            "ok": True,
            "wav_sha256": sha256_file(dest_wav),
            "duration_s": round(dur, 3),
            "transcript": transcript,
            "source_flac": str(flac),
        }
    )
    meta_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    # Copy into out/clone for proof pack
    (OUT_CLONE / "internet_human_ref.wav").write_bytes(dest_wav.read_bytes())
    (OUT_CLONE / "internet_human_ref.meta.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in result.items() if k != "transcript" or True}, indent=2))
    return result


if __name__ == "__main__":
    download_internet_human()
