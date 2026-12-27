#!/usr/bin/env python3
"""Optional second opinion on the frames: describe them, or read burned-in subtitles (OCR).

Two independent paths are supported on purpose:
  - cloud VLM (any OpenAI-compatible /chat/completions endpoint that accepts image_url)
  - no key: skip, and the agent reads frames/*.jpg directly instead
With --models a,b both models answer the same frame and the output records how much they agree,
so a single model's hallucination never lands in the note as fact.

Usage:
  python vision.py --capture runs/<slug> --task describe --max-frames 8
  python vision.py --capture runs/<slug> --task ocr --crop-bottom 0.28
Env: VLD_VLM_BASE_URL, VLD_VLM_KEY, VLD_VLM_MODEL (comma separated for voting)
Out: capture/vision/<task>.json
Exit: 0 ok, 2 没有关键帧, 3 未配置视觉模型
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path

PROMPT = {
    "describe": "这是一段视频的截图。用中文客观描述画面：场景、人物数量与动作、屏幕上的文字/图表标题、可读出的关键数字。只写看得见的内容，看不清就说不确定，不要推测剧情。60 字以内。",
    "ocr": "只提取图中出现的文字（尤其是字幕、标题、角标），按出现顺序输出，每行一句，不要解释，不要翻译。没有文字就输出 NONE。",
}


def b64(path: Path, crop_bottom: float | None) -> str:
    if crop_bottom:
        try:
            from PIL import Image
            import io
            im = Image.open(path)
            w, h = im.size
            im = im.crop((0, int(h * (1 - crop_bottom)), w, h))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=88)
            return base64.b64encode(buf.getvalue()).decode()
        except ImportError:
            pass
    return base64.b64encode(path.read_bytes()).decode()


def ask(base: str, key: str, model: str, prompt: str, data_url: str) -> str:
    body = json.dumps({
        "model": model, "temperature": 0,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]}],
    }).encode()
    req = urllib.request.Request(f"{base}/chat/completions", data=body, method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.loads(r.read().decode())
    return (data["choices"][0]["message"]["content"] or "").strip()


def sim(a: str, b: str) -> float:
    a, b = "".join(a.split()), "".join(b.split())
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture", required=True)
    ap.add_argument("--task", default="describe", choices=["describe", "ocr"])
    ap.add_argument("--models", default=os.environ.get("VLD_VLM_MODEL", ""))
    ap.add_argument("--max-frames", type=int, default=8)
    ap.add_argument("--crop-bottom", type=float, default=None, help="OCR 时只裁底部比例，如 0.28")
    args = ap.parse_args()

    cap = Path(args.capture).expanduser().resolve()
    frames_file = cap / "frames.json"
    if not frames_file.exists():
        print(json.dumps({"ok": False, "reason": "没有关键帧"}, ensure_ascii=False))
        return 2
    frames = json.loads(frames_file.read_text(encoding="utf-8"))[: args.max_frames]

    base = os.environ.get("VLD_VLM_BASE_URL", "").rstrip("/")
    key = os.environ.get("VLD_VLM_KEY", "")
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if not base or not key or not models:
        print(json.dumps({"ok": False, "stage": "config",
                          "reason": "未配置视觉模型（VLD_VLM_BASE_URL / VLD_VLM_KEY / VLD_VLM_MODEL）；"
                                    "可改为让 agent 直接 Read frames/*.jpg 做画面核对"}, ensure_ascii=False))
        return 3

    crop = args.crop_bottom if args.task == "ocr" else None
    items, raw = [], []
    for f in frames:
        fp = cap / f["file"]
        if not fp.exists():
            continue
        data_url = "data:image/jpeg;base64," + b64(fp, crop)
        answers = []
        for model in models:
            try:
                answers.append({"model": model, "text": ask(base, key, model, PROMPT[args.task], data_url)})
            except Exception as e:
                answers.append({"model": model, "error": f"{type(e).__name__}: {e}"[:200]})
        ok = [a for a in answers if "text" in a]
        if not ok:
            continue
        head = ok[0]["text"]
        agree = None
        if len(ok) > 1:
            agree = round(sum(sim(head, o["text"]) for o in ok[1:]) / (len(ok) - 1), 2)
        if args.task == "ocr":
            head = head.replace("NONE", "").strip()
            if not head:
                continue
        items.append({"mmss": f["mmss"], "video_sec": f["video_sec"], "text": head,
                      "agreement": agree, "models": [a["model"] for a in ok]})
        raw.append({"frame": f["file"], "answers": answers})

    out_dir = cap / "vision"
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"{args.task}.json").write_text(json.dumps(
        {"task": args.task, "models": models, "items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / f"{args.task}_raw.json").write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")

    # OCR output doubles as a transcript source for fuse.py
    if args.task == "ocr" and items:
        (cap / "sources" / "ocr.json").write_text(json.dumps({"source": "ocr", "segments": [
            {"start": max(0, it["video_sec"] - 1.0), "end": it["video_sec"] + 1.0, "text": it["text"]}
            for it in items]}, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"ok": True, "task": args.task, "frames": len(items),
                      "low_agreement": sum(1 for i in items if (i["agreement"] or 1) < 0.5)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
