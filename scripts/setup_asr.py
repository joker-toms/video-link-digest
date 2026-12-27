#!/usr/bin/env python3
"""Get the offline SenseVoice model into ~/.video-digest/models/sense-voice.

Order: reuse an existing copy (old browser-video-digest cache, or this dir) before downloading,
so the 230 MB is not fetched twice. Mirrors only — GitHub releases are not reachable here.

Usage: python setup_asr.py [--force]
"""
from __future__ import annotations

import argparse
import shutil
import sys
import urllib.request
from pathlib import Path

DEST = Path.home() / ".video-digest" / "models" / "sense-voice"
LEGACY = Path.home() / ".browser-video-digest" / "models" / "sense-voice"
FILES = {
    "model.int8.onnx": "https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/model.int8.onnx",
    "tokens.txt": "https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/tokens.txt",
    "silero_vad.onnx": "https://hf-mirror.com/csukuangfj/vad/resolve/main/silero_vad.onnx",
}


def fetch(url: str, dst: Path) -> None:
    print(f"[get] {dst.name}", flush=True)
    with urllib.request.urlopen(url, timeout=60) as r, open(dst, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done/1048576:.1f}/{total/1048576:.1f} MB", end="", flush=True)
    print(flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    DEST.mkdir(parents=True, exist_ok=True)

    for name in FILES:
        dst = DEST / name
        if dst.exists() and dst.stat().st_size > 1000 and not args.force:
            print(f"[skip] {name} 已在 {DEST}")
            continue
        legacy = LEGACY / name
        if legacy.exists() and legacy.stat().st_size > 1000 and not args.force:
            shutil.copy2(legacy, dst)
            print(f"[copy] {name} ← 旧缓存 {legacy}")
            continue
        try:
            fetch(FILES[name], dst)
        except Exception as e:
            print(f"[fail] {name}: {type(e).__name__}: {e}")
            return 4

    sizes = {p.name: p.stat().st_size for p in DEST.iterdir() if p.is_file()}
    ok = sizes.get("model.int8.onnx", 0) > 50_000_000
    print(f"[done] {DEST} {sizes} ok={ok}")
    return 0 if ok else 4


if __name__ == "__main__":
    sys.exit(main())
