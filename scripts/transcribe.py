#!/usr/bin/env python3
"""Turn the ingested audio into time-coded text. One source per run; run several for fusion.

Sources
  subtitle  reuse the platform track already fetched by ingest.py
  local     SenseVoice (sherpa-onnx, offline)  -> sources/asr_local.json
  cloud     OpenAI-compatible /audio/transcriptions -> sources/asr_cloud.json
            env: VLD_ASR_BASE_URL, VLD_ASR_KEY, VLD_ASR_MODEL (default whisper-1)

You normally run: --source local (and --source cloud if a key is configured), then fuse.py.

Exit codes: 0 ok, 2 缺输入, 3 缺模型/密钥, 4 转写失败.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

DEFAULT_MODEL = Path.home() / ".video-digest" / "models" / "sense-voice"


def ffmpeg_bin() -> str:
    p = shutil.which("ffmpeg")
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        sys.exit("缺少 ffmpeg")


def to_wav(src: Path, dst: Path) -> float:
    r = subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(src),
                        "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"转 wav 失败: {r.stderr[-400:]}")
    with wave.open(str(dst), "rb") as w:
        return w.getnframes() / w.getframerate()


def read_wav(path: Path):
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    return sr, data


def split_long(seg: np.ndarray, sr: int, max_sec: float) -> list[tuple[int, int]]:
    n = len(seg)
    limit = int(max_sec * sr)
    if n <= limit * 1.25:
        return [(0, n)]
    pieces, i = [], 0
    hop, frame = int(0.05 * sr), int(0.25 * sr)
    while i < n:
        if n - i <= limit * 1.25:
            pieces.append((i, n - i))
            break
        lo = i + int(limit * 0.75)
        hi = min(n - frame, i + int(limit * 1.25))
        best, best_e = lo, None
        for k in range(lo, hi, hop):
            e = float(np.abs(seg[k:k + frame]).mean())
            if best_e is None or e < best_e:
                best_e, best = e, k
        pieces.append((i, best - i))
        i = best
    return pieces


def asr_local(model_dir: Path, sr: int, samples: np.ndarray, max_sec: float) -> list[dict]:
    import sherpa_onnx
    model, tokens, vad_path = model_dir / "model.int8.onnx", model_dir / "tokens.txt", model_dir / "silero_vad.onnx"
    for p in (model, tokens, vad_path):
        if not p.exists():
            sys.exit(f"ASR 模型不完整：{p}（运行 setup_asr.py）")

    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = str(vad_path)
    cfg.silero_vad.threshold = 0.5
    cfg.silero_vad.min_silence_duration = 0.35
    cfg.silero_vad.min_speech_duration = 0.25
    cfg.sample_rate = sr
    vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
    rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model), tokens=str(tokens), num_threads=4, use_itn=True, language="zh")

    out: list[dict] = []

    def drain():
        while not vad.empty():
            seg = vad.front
            data = np.array(seg.samples, dtype=np.float32)
            base = seg.start / sr
            vad.pop()
            if len(data) < sr * 0.25:
                continue
            for off, length in split_long(data, sr, max_sec):
                piece = data[off:off + length]
                if len(piece) < sr * 0.3:
                    continue
                st = rec.create_stream()
                st.accept_waveform(sr, piece)
                rec.decode_stream(st)
                text = st.result.text.strip()
                if text:
                    out.append({"start": round(base + off / sr, 2),
                                "end": round(base + (off + length) / sr, 2), "text": text})

    step = sr // 2
    for i in range(0, len(samples), step):
        vad.accept_waveform(samples[i:i + step])
        drain()
    vad.flush()
    drain()
    return sorted(out, key=lambda x: x["start"])


def asr_cloud(wav: Path, chunks: Path) -> list[dict]:
    import os
    import urllib.request
    base = os.environ.get("VLD_ASR_BASE_URL", "").rstrip("/")
    key = os.environ.get("VLD_ASR_KEY", "")
    model = os.environ.get("VLD_ASR_MODEL", "whisper-1")
    if not base or not key:
        sys.exit("云 ASR 需要环境变量 VLD_ASR_BASE_URL / VLD_ASR_KEY / VLD_ASR_MODEL")

    chunks.mkdir(parents=True, exist_ok=True)
    seg_sec = 600
    subprocess.run([ffmpeg_bin(), "-y", "-loglevel", "error", "-i", str(wav), "-f", "segment",
                    "-segment_time", str(seg_sec), "-c:a", "pcm_s16le", "-ar", "16000", "-ac", "1",
                    str(chunks / "chunk_%03d.wav")], check=True)
    files = sorted(chunks.glob("chunk_*.wav"))
    out: list[dict] = []
    for idx, fp in enumerate(files):
        boundary = "----vld" + str(idx)
        with open(fp, "rb") as fh:
            payload = fh.read()
        body = b"".join([
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{model}\r\n".encode(),
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"response_format\"\r\n\r\nverbose_json\r\n".encode(),
            (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fp.name}\"\r\n"
             "Content-Type: audio/wav\r\n\r\n").encode() + payload + b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ])
        req = urllib.request.Request(f"{base}/audio/transcriptions", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {key}",
                                              "Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req, timeout=300) as r:
            data = json.loads(r.read().decode())
        offset = idx * seg_sec
        for s in data.get("segments") or []:
            out.append({"start": round(offset + float(s["start"]), 2),
                        "end": round(offset + float(s["end"]), 2),
                        "text": (s.get("text") or "").strip()})
        if not data.get("segments") and data.get("text"):
            out.append({"start": offset, "end": offset + seg_sec,
                        "text": data["text"].strip()})
    return [s for s in out if s["text"]]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture", required=True)
    ap.add_argument("--source", default="local", choices=["local", "cloud", "subtitle", "auto"])
    ap.add_argument("--asr-model", default=str(DEFAULT_MODEL))
    ap.add_argument("--segment-max", type=float, default=10.0)
    args = ap.parse_args()

    cap = Path(args.capture).expanduser().resolve()
    src_dir = cap / "sources"
    src_dir.mkdir(exist_ok=True)
    meta = json.loads((cap / "meta.json").read_text(encoding="utf-8")) if (cap / "meta.json").exists() else {}

    source = args.source
    if source == "auto":
        source = "subtitle" if (cap / "subtitles.json").exists() else "local"

    if source == "subtitle":
        subs = cap / "subtitles.json"
        if not subs.exists():
            print(json.dumps({"ok": False, "reason": "没有平台字幕轨"}, ensure_ascii=False))
            return 2
        data = json.loads(subs.read_text(encoding="utf-8"))
        segs = [{"start": s["start"], "end": s["end"], "text": s["text"]} for s in data["segments"]]
        (src_dir / "asr_subtitle.json").write_text(json.dumps(
            {"source": "subtitle", "lang": data.get("lang"), "auto": data.get("auto"), "segments": segs},
            ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": True, "source": "subtitle", "segments": len(segs)}, ensure_ascii=False))
        return 0

    audio = next((p for p in cap.glob("audio.*") if p.suffix in (".m4a", ".mp3", ".webm", ".aac", ".opus", ".wav")), None)
    if not audio:
        print(json.dumps({"ok": False, "reason": "先跑 ingest.py 拿音轨"}, ensure_ascii=False))
        return 2

    wav = cap / "audio16k.wav"
    audio_sec = to_wav(audio, wav)
    print(f"[audio] {audio_sec:.1f}s", flush=True)

    if source == "local":
        sr, samples = read_wav(wav)
        segs = asr_local(Path(args.asr_model).expanduser(), sr, samples, args.segment_max)
        name = "asr_local.json"
    else:
        segs = asr_cloud(wav, cap / "chunks")
        name = "asr_cloud.json"

    if not segs:
        print(json.dumps({"ok": False, "reason": "没有识别到人声（纯音乐/无声）"}, ensure_ascii=False))
        return 4
    (src_dir / name).write_text(json.dumps({"source": source, "audio_seconds": round(audio_sec, 1),
                                           "segments": segs}, ensure_ascii=False, indent=2), encoding="utf-8")
    wav.unlink(missing_ok=True)
    print(json.dumps({"ok": True, "source": source, "segments": len(segs),
                      "file": str(src_dir / name), "duration": round(meta.get("duration") or audio_sec, 1)},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
