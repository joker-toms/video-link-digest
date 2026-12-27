#!/usr/bin/env python3
"""Fuse every transcript source into one time-coded script and score how much to trust it.

Sources are aligned by time overlap. Where two independent paths (platform subtitle / local
ASR / cloud ASR / OCR of burned-in subtitles) say the same thing, confidence is high; where
they disagree the line is kept but flagged, so the final note never silently follows one guess.

Usage: python fuse.py --capture runs/<slug>
Out:   transcript.json, conflicts.md, and a one-line metrics summary on stdout.
Exit:  0 ok (including "single source"), 2 没有可用转写.
"""
from __future__ import annotations

import argparse
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

PRIORITY = {"subtitle": 30, "asr_local": 22, "asr_cloud": 20, "ocr": 10}
HIGH, MID = 0.90, 0.60


def norm(t: str) -> str:
    t = t.lower()
    t = re.sub(r"[\s\u3000]+", "", t)
    return re.sub(r"[^\w\u4e00-\u9fff]", "", t)


def window_sim(a: str, b: str) -> float:
    """长短文本比对：在长文本里取与短文本长度相当的最佳窗口再算相似度，
    避免「一句 OCR 字幕 vs 20 秒 ASR 段」被长度差拉低。"""
    if len(b) > len(a):
        a, b = b, a
    sm = SequenceMatcher(None, a, b, autojunk=False)
    m = sm.find_longest_match(0, len(a), 0, len(b))
    L = min(len(a), len(b) + max(4, len(b) // 3))
    lo = max(0, min(len(a) - L, m.a - (L - m.size) // 2))
    return SequenceMatcher(None, a[lo:lo + L], b).ratio()


def sim(a: str, b: str) -> float:
    """字符级相似度；一方被另一方完整包含时按覆盖比例折算（OCR 短句落在长 ASR 段里就属这种）。"""
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        short, long_ = sorted((a, b), key=len)
        frac = len(short) / len(long_)
        return round(min(1.0, 0.55 + 0.45 * min(1.0, frac * 3)), 3)
    return round(max(SequenceMatcher(None, a, b).ratio(), window_sim(a, b)), 3)


def overlap(a: dict, b: dict) -> float:
    lo, hi = max(a["start"], b["start"]), min(a["end"], b["end"])
    span = hi - lo
    if span <= 0:
        return 0.0
    return span / max(0.5, min(a["end"] - a["start"], b["end"] - b["start"]))


def load_sources(cap: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for fp in sorted((cap / "sources").glob("*.json")):
        key = fp.stem
        if key in ("asr_local", "asr_cloud", "asr_subtitle"):
            key = "subtitle" if key == "asr_subtitle" else key
        data = json.loads(fp.read_text(encoding="utf-8"))
        segs = [{"start": float(s["start"]), "end": float(s["end"]), "text": s["text"].strip()}
                for s in data.get("segments", []) if s.get("text", "").strip()]
        segs = [s for s in segs if norm(s["text"])]
        if segs:
            out[key] = segs
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture", required=True)
    args = ap.parse_args()
    cap = Path(args.capture).expanduser().resolve()

    sources = load_sources(cap)
    if not sources:
        print(json.dumps({"ok": False, "reason": "没有可用的转写来源"}, ensure_ascii=False))
        return 2

    meta = json.loads((cap / "meta.json").read_text(encoding="utf-8")) if (cap / "meta.json").exists() else {}
    duration = float(meta.get("duration") or max(s["end"] for v in sources.values() for s in v))

    ranked = sorted(sources, key=lambda k: PRIORITY.get(k, 0), reverse=True)
    primary_key = ranked[0]
    primary = sources[primary_key]
    others = {k: v for k, v in sources.items() if k != primary_key}

    fused = []
    for seg in primary:
        alts, scores = [], []
        # 相邻段一起参与比对：句子被切在两段之间时（很常见），命中落在邻居段里也不算丢
        i = primary.index(seg)
        wide = seg["text"]
        for j, s in ((i - 1, primary[i - 1] if i > 0 else None), (i + 1, primary[i + 1] if i + 1 < len(primary) else None)):
            if s and abs(seg["start"] - s["end"]) < 8 and abs(s["start"] - seg["end"]) < 8:
                wide = (s["text"] + " " + wide) if j < i else (wide + " " + s["text"])
        for k, segs in others.items():
            hits = [s for s in segs if overlap(seg, s) >= 0.3 or (seg["start"] - 2 <= (s["start"] + s["end"]) / 2 <= seg["end"] + 2)]
            if not hits:
                continue
            text = " ".join(s["text"] for s in hits)
            r = max(sim(seg["text"], text), sim(wide, text) * 0.98)
            scores.append(r)
            alts.append({"source": k, "text": text, "similarity": round(r, 3)})
        best = max(scores) if scores else None
        if not scores:
            conf = "single"
        elif best >= HIGH:
            conf = "high"
        elif best >= MID:
            conf = "medium"
        else:
            conf = "low"
        fused.append({"start": seg["start"], "end": seg["end"], "text": seg["text"],
                      "confidence": conf, "agreement": round(best, 3) if best is not None else None,
                      "alts": [a for a in alts if a["similarity"] < 0.98]})

    covered = sum(s["end"] - s["start"] for s in primary)
    agree = [s["agreement"] for s in fused if s["agreement"] is not None]
    metrics = {
        "sources": {k: len(v) for k, v in sorted(sources.items())},
        "primary": primary_key,
        "duration": round(duration, 1),
        "coverage": round(min(1.0, covered / duration), 3) if duration else None,
        "mean_agreement": round(sum(agree) / len(agree), 3) if agree else None,
        "segments": len(fused),
        "high": sum(1 for s in fused if s["confidence"] == "high"),
        "medium": sum(1 for s in fused if s["confidence"] == "medium"),
        "low": sum(1 for s in fused if s["confidence"] == "low"),
        "single": sum(1 for s in fused if s["confidence"] == "single"),
    }

    (cap / "transcript.json").write_text(json.dumps(
        {"title": meta.get("title"), "url": meta.get("webpage_url"), "metrics": metrics,
         "segments": fused}, ensure_ascii=False, indent=2), encoding="utf-8")

    bad = [s for s in fused if s["confidence"] in ("low", "medium") or s["alts"]]
    lines = [f"# 分歧与低置信片段（{len(bad)} 条，逐条给出另一路原文）", ""]
    for s in bad[:80]:
        lines.append(f"- [{int(s['start']//60):02d}:{int(s['start']%60):02d}] {s['text']}"
                     f"  ← 置信 {s['confidence']} / 一致度 {s['agreement']}")
        for a in s["alts"]:
            lines.append(f"    - 另一路（{a['source']}，{a['similarity']}）：{a['text']}")
    (cap / "conflicts.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    verdict = "single-source" if len(sources) == 1 else "ok"
    if metrics["mean_agreement"] is not None and metrics["mean_agreement"] < MID:
        verdict = "review"      # 多路互相矛盾，必须抽样看画面/听原声
    if metrics["coverage"] is not None and metrics["coverage"] < 0.35 and duration > 120:
        verdict = "sparse"      # 大段无人声或字幕缺失

    print(json.dumps({"ok": True, "verdict": verdict, **metrics}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
