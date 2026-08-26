"""Simple energy VAD chunking for utterance-sized WAV segments (H1)."""
from __future__ import annotations

import wave
from pathlib import Path


def _rms(frame: bytes) -> float:
    if not frame:
        return 0.0
    import array

    samples = array.array("h")
    samples.frombytes(frame)
    if not samples:
        return 0.0
    acc = 0.0
    for s in samples:
        acc += float(s) * float(s)
    return (acc / len(samples)) ** 0.5


def chunk_wav(
    wav_path: Path,
    out_dir: Path,
    frame_ms: int = 30,
    silence_frames: int = 15,
    energy_threshold: float = 500.0,
    min_speech_ms: int = 400,
) -> list[Path]:
    """Split WAV into utterance chunks by energy; returns list of chunk paths.

    If no speech detected, returns a single copy of the full file as one chunk
    so the pipeline still runs.
    """
    wav_path = Path(wav_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    with wave.open(str(wav_path), "rb") as wf:
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        rate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    if sw != 2:
        # pass-through whole file for non-16bit
        dest = out_dir / "chunk_000.wav"
        dest.write_bytes(wav_path.read_bytes())
        return [dest]

    bytes_per_frame = int(rate * frame_ms / 1000) * nch * sw
    if bytes_per_frame <= 0:
        dest = out_dir / "chunk_000.wav"
        dest.write_bytes(wav_path.read_bytes())
        return [dest]

    chunks: list[Path] = []
    speech: list[bytes] = []
    silent = 0
    in_speech = False
    idx = 0

    def flush() -> None:
        nonlocal idx, speech
        if not speech:
            return
        speech_ms = (len(b"".join(speech)) / (nch * sw) / rate) * 1000.0
        if speech_ms < min_speech_ms:
            speech = []
            return
        dest = out_dir / f"chunk_{idx:03d}.wav"
        with wave.open(str(dest), "wb") as out:
            out.setnchannels(nch)
            out.setsampwidth(sw)
            out.setframerate(rate)
            out.writeframes(b"".join(speech))
        chunks.append(dest)
        idx += 1
        speech = []

    for i in range(0, len(raw), bytes_per_frame):
        frame = raw[i : i + bytes_per_frame]
        e = _rms(frame)
        if e >= energy_threshold:
            in_speech = True
            silent = 0
            speech.append(frame)
        elif in_speech:
            speech.append(frame)
            silent += 1
            if silent >= silence_frames:
                flush()
                in_speech = False
                silent = 0

    if in_speech:
        flush()

    if not chunks:
        dest = out_dir / "chunk_000.wav"
        with wave.open(str(dest), "wb") as out:
            out.setnchannels(nch)
            out.setsampwidth(sw)
            out.setframerate(rate)
            out.writeframes(raw)
        chunks.append(dest)
    return chunks
