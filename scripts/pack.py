#!/usr/bin/env python3
"""Assemble everything the model needs to write the note into one markdown file.

Usage: python pack.py --capture runs/<slug> [--budget-chars 60000]
Out:   digest_context.md (+ prints a summary line)

Low-confidence lines are marked inline so the writer knows where to check the frames
instead of smoothing over a possibly wrong transcript.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

MARK = {"high": "", "medium": " ⚠", "low": " ⚠⚠", "single": ""}


def mmss(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture", required=True)
    ap.add_argument("--budget-chars", type=int, default=60000)
    args = ap.parse_args()
    cap = Path(args.capture).expanduser().resolve()

    meta = json.loads((cap / "meta.json").read_text(encoding="utf-8"))
    tr = json.loads((cap / "transcript.json").read_text(encoding="utf-8"))
    frames = json.loads((cap / "frames.json").read_text(encoding="utf-8")) if (cap / "frames.json").exists() else []
    vision = sorted((cap / "vision").glob("*.json")) if (cap / "vision").exists() else []

    lines = [
        "# 视频素材", "",
        f"- 链接：{meta.get('webpage_url')}",
        f"- 标题：{meta.get('title')}",
        f"- 作者：{meta.get('uploader')}",
        f"- 时长：{mmss(meta.get('duration') or 0)}（{(meta.get('duration') or 0):.0f} 秒）",
        f"- 平台：{meta.get('extractor')}　发布时间：{meta.get('upload_date') or '未知'}",
    ]
    m = tr["metrics"]
    lines += ["", "## 取值与可信度",
              f"- 取到的时间码来源：{', '.join(f'{k} {v} 段' for k, v in m['sources'].items())}",
              f"- 主来源：{m['primary']}　覆盖时长比：{m['coverage']}　多路平均一致度：{m['mean_agreement']}",
              f"- 置信分布：高 {m['high']} / 中 {m['medium']} / 低 {m['low']} / 单源 {m['single']}"]
    if (cap / "conflicts.md").exists():
        lines.append("- 低置信与分歧明细见 conflicts.md；⚠ 标记的行不要当成确定事实")

    lines += ["", "## 逐句转写（时间码对应原视频）", ""]
    used = 0
    for s in tr["segments"]:
        row = f"[{mmss(s['start'])}]{MARK.get(s['confidence'], '')} {s['text']}"
        if used + len(row) > args.budget_chars:
            lines.append(f"…（转写过长已截断，剩余 {len(tr['segments']) - tr['segments'].index(s)} 段见 transcript.json）")
            break
        lines.append(row)
        used += len(row) + 1

    if frames:
        lines += ["", f"## 关键帧（共 {len(frames)} 张，路径相对本次 capture 目录）", ""]
        for f in frames:
            lines.append(f"- {f['mmss']} → {f['file']}")

    for vf in vision:
        data = json.loads(vf.read_text(encoding="utf-8"))
        lines += ["", f"## 画面描述（{data.get('task')}，模型 {data.get('models')}）", ""]
        for it in data.get("items", []):
            agree = it.get("agreement")
            tag = f"（一致度 {agree}）" if agree is not None else ""
            lines.append(f"- {it.get('mmss')} {it.get('text')}{tag}")

    (cap / "digest_context.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "file": str(cap / "digest_context.md"),
                      "chars": len("\n".join(lines)), "frames": len(frames),
                      "verdict": "review" if (m["mean_agreement"] or 1) < 0.5 else "ok"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
