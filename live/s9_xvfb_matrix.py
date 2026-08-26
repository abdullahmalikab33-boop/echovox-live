#!/usr/bin/env python3
"""S9 Contabo-native share matrix: Xvfb + Chromium + ffmpeg x11grab.

Evidence under out/meeting_capture/. Honest VISIBLE / NOT_IN_CAPTURE / N/A.
No undetectability marketing. GUARD: only /opt/echovox-live.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("ECHOVOX_LIVE_ROOT", "/opt/echovox-live"))
OUT = ROOT / "out" / "meeting_capture"
LAB = ROOT / "live" / "s9_share_lab" / "index.html"
MARKER_TEXT = "ECHOVOX_TRAY_MARKER"
# Unique high-saturation magenta for pixel detect
MARKER_RGB = (255, 0, 255)
DISPLAY = os.environ.get("S9_DISPLAY", ":99")
WIDTH = int(os.environ.get("S9_WIDTH", "1280"))
HEIGHT = int(os.environ.get("S9_HEIGHT", "720"))


def which(name: str) -> str | None:
    from shutil import which as _w

    return _w(name)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=False, **kw)


def start_xvfb() -> subprocess.Popen:
    # Kill stale display if any
    run(["pkill", "-f", f"Xvfb {DISPLAY}"])
    time.sleep(0.3)
    cmd = [
        "Xvfb",
        DISPLAY,
        "-screen",
        "0",
        f"{WIDTH}x{HEIGHT}x24",
        "-ac",
        "+extension",
        "RANDR",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.8)
    if proc.poll() is not None:
        raise RuntimeError(f"Xvfb failed to start on {DISPLAY}")
    return proc


def chromium_bin() -> str:
    for c in ("chromium-browser", "chromium", "google-chrome-stable", "google-chrome"):
        p = which(c)
        if p:
            return p
    raise RuntimeError("chromium not found")


def make_marker_png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Solid magenta + white label
    cmd = [
        "convert",
        "-size",
        "420x140",
        f"xc:#{MARKER_RGB[0]:02X}{MARKER_RGB[1]:02X}{MARKER_RGB[2]:02X}",
        "-type",
        "TrueColor",
        "-depth",
        "8",
        "-fill",
        "white",
        "-gravity",
        "center",
        "-pointsize",
        "28",
        "-annotate",
        "0",
        MARKER_TEXT,
        str(path),
    ]
    proc = run(cmd)
    if proc.returncode != 0 or not path.is_file():
        raise RuntimeError(f"convert marker failed: {proc.stderr[:200]}")
    return path


def open_chromium(url: str, extra: list[str] | None = None) -> subprocess.Popen:
    chrome = chromium_bin()
    env = os.environ.copy()
    env["DISPLAY"] = DISPLAY
    args = [
        chrome,
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--window-size=900,600",
        f"--window-position=360,60",
        "--auto-select-desktop-capture-source=Entire",
        "--use-fake-ui-for-media-stream",
        f"--user-data-dir=/tmp/echovox-s9-chrome-{os.getpid()}",
    ]
    if extra:
        args.extend(extra)
    args.append(url)
    return subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_desktop_wallpaper(path: Path, marker_png: Path) -> Path:
    """Compose Meet-like desktop: magenta tray marker LEFT, lab panel RIGHT."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Base dark panel + marker composite at (20,40)
    cmd = [
        "convert",
        "-size",
        f"{WIDTH}x{HEIGHT}",
        "xc:#1a2332",
        "-fill",
        "#243044",
        "-draw",
        f"rectangle 500,40 {WIDTH - 40},{HEIGHT - 40}",
        "-fill",
        "#e8eef7",
        "-pointsize",
        "28",
        "-draw",
        f"text 540,100 'Meet-like Share Lab'",
        "-draw",
        f"text 540,150 'EchoVox S9 Contabo Xvfb'",
        marker_png.resolve().as_posix(),
        "-geometry",
        "+20+40",
        "-composite",
        str(path),
    ]
    proc = run(cmd)
    if proc.returncode != 0 or not path.is_file():
        raise RuntimeError(f"wallpaper failed: {(proc.stderr or '')[:300]}")
    return path


def set_root_wallpaper(wallpaper: Path) -> subprocess.Popen:
    """Fullscreen feh window paints the Xvfb framebuffer (bg-scale is invisible to x11grab)."""
    env = {**os.environ, "DISPLAY": DISPLAY}
    feh = which("feh")
    if not feh:
        raise RuntimeError("feh required for S9 Xvfb paint")
    return subprocess.Popen(
        [feh, "-F", "-x", "--zoom", "fill", str(wallpaper)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def ffmpeg_grab(out_mp4: Path, crop: str | None = None, seconds: float = 2.5) -> dict:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    vf = []
    if crop:
        vf.append(f"crop={crop}")
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "x11grab",
        "-video_size",
        f"{WIDTH}x{HEIGHT}",
        "-framerate",
        "15",
        "-i",
        DISPLAY,
    ]
    if vf:
        cmd.extend(["-vf", ",".join(vf)])
    cmd.extend(["-t", str(seconds), "-pix_fmt", "yuv420p", str(out_mp4)])
    t0 = time.perf_counter()
    proc = run(cmd, env={**os.environ, "DISPLAY": DISPLAY})
    ms = (time.perf_counter() - t0) * 1000.0
    return {
        "ok": proc.returncode == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 1000,
        "ffmpeg_ms": round(ms, 2),
        "stderr_tail": (proc.stderr or "")[-400:],
        "bytes": out_mp4.stat().st_size if out_mp4.is_file() else 0,
    }


def extract_frame(mp4: Path, png: Path) -> bool:
    png.parent.mkdir(parents=True, exist_ok=True)
    proc = run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            "0.8",
            "-i",
            str(mp4),
            "-frames:v",
            "1",
            str(png),
        ]
    )
    return proc.returncode == 0 and png.is_file()


def detect_marker(png: Path, min_pixels: int = 80) -> dict:
    """Count near-magenta pixels; also OCR-ish string via identify/convert histogram."""
    if not png.is_file():
        return {"detected": False, "magenta_pixels": 0, "error": "missing_frame"}
    # Sample via convert txt:- is huge; use histogram + sparse check with python
    try:
        from PIL import Image
    except ImportError:
        # Fallback: convert to raw rgb and count
        raw = png.with_suffix(".rgb")
        proc = run(
            [
                "convert",
                str(png),
                "-depth",
                "8",
                "rgb:" + str(raw),
            ]
        )
        if proc.returncode != 0 or not raw.is_file():
            return {"detected": False, "magenta_pixels": 0, "error": "convert_rgb_fail"}
        data = raw.read_bytes()
        raw.unlink(missing_ok=True)
        count = 0
        for i in range(0, len(data) - 2, 3):
            r, g, b = data[i], data[i + 1], data[i + 2]
            if r >= 220 and g <= 40 and b >= 220:
                count += 1
        return {
            "detected": count >= min_pixels,
            "magenta_pixels": count,
            "method": "imagemagick_rgb",
            "marker_text": MARKER_TEXT,
        }

    img = Image.open(png).convert("RGB")
    pixels = img.getdata()
    count = 0
    for r, g, b in pixels:
        if r >= 220 and g <= 40 and b >= 220:
            count += 1
    return {
        "detected": count >= min_pixels,
        "magenta_pixels": count,
        "method": "pillow",
        "marker_text": MARKER_TEXT,
        "size": list(img.size),
    }


def verdict_for(detected: bool, expect_visible: bool) -> str:
    if expect_visible:
        return "VISIBLE" if detected else "MISSING_UNEXPECTED"
    return "NOT_IN_CAPTURE" if not detected else "LEAKED_UNEXPECTED"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    if not LAB.is_file():
        print(json.dumps({"ok": False, "error": f"missing_lab:{LAB}"}))
        return 2
    if not which("Xvfb") or not which("ffmpeg") or not which("convert"):
        print(json.dumps({"ok": False, "error": "missing_xvfb_or_ffmpeg_or_convert"}))
        return 2

    xvfb = None
    procs: list[subprocess.Popen] = []
    matrix: dict = {}
    try:
        xvfb = start_xvfb()
        marker_png = make_marker_png(OUT / "tray_marker.png")
        wallpaper = make_desktop_wallpaper(OUT / "desktop_wallpaper.png", marker_png)
        hold = set_root_wallpaper(wallpaper)
        procs.append(hold)
        time.sleep(1.0)
        # Optional Chromium share-lab overlay (may cover part of wallpaper)
        try:
            lab_url = LAB.resolve().as_uri()
            # Keep chromium off the marker zone (left 420px)
            procs.append(
                open_chromium(
                    lab_url,
                    extra=["--window-size=700,520", "--window-position=520,100"],
                )
            )
            time.sleep(1.5)
        except Exception as exc:
            (OUT / "chromium_note.txt").write_text(
                f"chromium_optional_fail:{type(exc).__name__}\n", encoding="utf-8"
            )

        # Mode 1: entire display — marker must be VISIBLE
        mp4_full = OUT / "entire_display.mp4"
        grab1 = ffmpeg_grab(mp4_full, crop=None)
        frame1 = OUT / "entire_display.png"
        ok_frame1 = extract_frame(mp4_full, frame1) if grab1["ok"] else False
        det1 = detect_marker(frame1) if ok_frame1 else {"detected": False, "error": "no_frame"}
        v1 = verdict_for(bool(det1.get("detected")), expect_visible=True)
        matrix["entire_display"] = {
            "expect": "VISIBLE",
            "verdict": v1,
            "green": v1 == "VISIBLE",
            "grab": grab1,
            "detect": det1,
            "mp4": str(mp4_full),
            "frame": str(frame1),
        }

        # Mode 2: window/tab-only simulation — crop RIGHT half only (meet lab),
        # marker sits on LEFT → must be NOT_IN_CAPTURE
        # crop=W:H:X:Y → right region starting x=500
        crop_w = WIDTH - 500
        crop_spec = f"{crop_w}:{HEIGHT}:500:0"
        mp4_win = OUT / "window_tab_only.mp4"
        grab2 = ffmpeg_grab(mp4_win, crop=crop_spec)
        frame2 = OUT / "window_tab_only.png"
        ok_frame2 = extract_frame(mp4_win, frame2) if grab2["ok"] else False
        det2 = detect_marker(frame2) if ok_frame2 else {"detected": False, "error": "no_frame"}
        v2 = verdict_for(bool(det2.get("detected")), expect_visible=False)
        matrix["window_tab_only"] = {
            "expect": "NOT_IN_CAPTURE",
            "verdict": v2,
            "green": v2 == "NOT_IN_CAPTURE",
            "note": "Crop excludes left tray-marker region (browser/meet content only)",
            "crop": crop_spec,
            "grab": grab2,
            "detect": det2,
            "mp4": str(mp4_win),
            "frame": str(frame2),
        }

        # Mode 3: webcam-only mock — no screen share region; log N/A
        matrix["webcam_only"] = {
            "expect": "N/A",
            "verdict": "N/A",
            "green": True,
            "note": "Webcam-only path does not include desktop overlay; matrix logged only",
        }

        modes_ok = all(m.get("green") for m in matrix.values())
        result = {
            "ok": modes_ok,
            "pass": modes_ok,
            "status": "MEASURED_XVFB" if modes_ok else "RED_MATRIX",
            "display": DISPLAY,
            "resolution": f"{WIDTH}x{HEIGHT}",
            "marker_text": MARKER_TEXT,
            "matrix": matrix,
            "evidence_dir": str(OUT),
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "hostname": run(["hostname"]).stdout.strip(),
        }
        out_json = OUT / "s9_matrix.json"
        out_json.write_text(json.dumps(result, indent=2), encoding="utf-8")
        # also mirror under out/
        (ROOT / "out" / "s9_matrix.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
        return 0 if modes_ok else 1
    finally:
        for p in procs:
            try:
                p.send_signal(signal.SIGTERM)
            except Exception:
                pass
        time.sleep(0.4)
        for p in procs:
            try:
                p.kill()
            except Exception:
                pass
        if xvfb:
            try:
                xvfb.terminate()
                xvfb.wait(timeout=3)
            except Exception:
                try:
                    xvfb.kill()
                except Exception:
                    pass
        run(["pkill", "-f", f"Xvfb {DISPLAY}"])


if __name__ == "__main__":
    sys.exit(main())
