#!/usr/bin/env python3
"""Resolve a video link through platform interfaces: metadata, subtitles, audio, frames.

No screen capture, no playback: yt-dlp (and each site's own public endpoints) give us the
stream URLs, the subtitle track when the site has one, and the timing we need.

Usage:
  python ingest.py --url <link> --out runs/<slug> [--max-height 480] [--frames 12]
                   [--cookies-from-browser edge] [--audio-only]

Output in --out:
  meta.json        title / uploader / duration / urls / chosen formats
  subtitles.json   platform subtitles when available (source=platform)
  audio.m4a        audio track (for ASR)
  frames/*.jpg     N evenly spaced frames
  frames.json      frame file <-> video seconds

Exit codes: 0 ok, 2 解析失败, 3 需要登录/地区限制, 4 下载或抽帧失败.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"
LANG_PRIORITY = ["zh-Hans", "zh-CN", "zh-Hans-CN", "zh", "ai-zh", "zh-Hant", "en", "en-US"]


def ffmpeg_bin() -> str:
    from shutil import which
    p = which("ffmpeg")
    if p:
        return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        sys.exit("缺少 ffmpeg：安装系统 ffmpeg，或 pip install imageio-ffmpeg")


def normalize(url: str) -> str:
    """Follow short links (v.douyin.com, b23.tv, xhslink.com …) to the real page."""
    if not re.match(r"https?://", url):
        url = "https://" + url
    host = re.sub(r"^https?://", "", url).split("/")[0].lower()
    if not any(h in host for h in ("douyin.com", "b23.tv", "bilibili.com", "xhslink", "kuaishou", "youtu")):
        return url
    if not any(k in host for k in ("b23.tv", "v.douyin.com", "xhslink", "v.kuaishou")):
        return url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.geturl()
    except Exception:
        return url


def parse_subtitle(text: str, ext: str) -> list[dict]:
    text = text.strip()
    if text.startswith("{"):
        data = json.loads(text)
        segs = []
        if "body" in data:  # bilibili json
            for it in data["body"]:
                segs.append({"start": float(it["from"]), "end": float(it["to"]), "text": it["content"].strip()})
        elif "events" in data:  # youtube json3
            for ev in data["events"]:
                if "segs" not in ev:
                    continue
                t = "".join(s.get("utf8", "") for s in ev["segs"]).strip()
                if t:
                    s0 = ev.get("tStartMs", 0) / 1000
                    segs.append({"start": s0, "end": s0 + ev.get("dDurationMs", 0) / 1000, "text": t})
        return [s for s in segs if s["text"]]

    segs, cur = [], {}
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})", line)
        if m:
            if cur.get("text"):
                segs.append(cur)
            cur = {"start": ts(m.group(1)), "end": ts(m.group(2)), "text": ""}
            continue
        if not line or line.isdigit() or line.startswith(("WEBVTT", "NOTE", "Kind:", "Language:")):
            continue
        if "start" in cur:
            clean = re.sub(r"<[^>]+>", "", line)
            cur["text"] = (cur["text"] + " " + clean).strip()
    if cur.get("text"):
        segs.append(cur)
    return segs


def ts(v: str) -> float:
    v = v.replace(",", ".")
    parts = [float(x) for x in v.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def pick_lang(table: dict) -> tuple[str, list] | tuple[None, None]:
    if not table:
        return None, None
    for lang in LANG_PRIORITY:
        if lang in table:
            return lang, table[lang]
    lang = sorted(table)[0]
    return lang, table[lang]


def fetch_text(url: str, headers: dict) -> str:
    req = urllib.request.Request(url, headers={**{"User-Agent": UA}, **headers})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    for enc in ("utf-8", "utf-8-sig"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-height", type=int, default=480)
    ap.add_argument("--frames", type=int, default=12)
    ap.add_argument("--cookies-from-browser", default=None, choices=[None, "edge", "chrome", "firefox"])
    ap.add_argument("--cookies", default=None, help="Netscape cookies.txt（浏览器运行时无法读取其 cookie 库）")
    ap.add_argument("--audio-only", action="store_true", help="只要音频与字幕，不抽帧")
    args = ap.parse_args()

    try:
        import yt_dlp
    except ImportError:
        sys.exit("缺少 yt-dlp：pip install -U yt-dlp")

    out = Path(args.out).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    url = normalize(args.url)
    print(f"[url] {url}", flush=True)

    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "skip_download": True, "noplaylist": True}
    if args.cookies:
        opts["cookiefile"] = args.cookies
    if args.cookies_from_browser:
        opts["cookiesfrombrowser"] = (args.cookies_from_browser,)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if "cookie database" in low:
            print(json.dumps({"ok": False, "stage": "resolve",
                              "reason": "浏览器开着，cookie 库被锁：关掉浏览器重试，或导出 cookies.txt 用 --cookies"},
                             ensure_ascii=False))
            return 3
        if any(k in low for k in ("login", "sign in", "private", "members", "premium", "geo", "not available in your country", "412", "403")):
            print(json.dumps({"ok": False, "stage": "resolve", "reason": msg[:300]}, ensure_ascii=False))
            return 3
        print(json.dumps({"ok": False, "stage": "resolve", "reason": msg[:300]}, ensure_ascii=False))
        return 2

    if info.get("_type") == "playlist":
        info = (info.get("entries") or [{}])[0] or info

    duration = float(info.get("duration") or 0)
    meta = {
        "source_url": args.url, "resolved_url": url,
        "id": info.get("id"), "title": info.get("title"), "uploader": info.get("uploader"),
        "duration": duration, "webpage_url": info.get("webpage_url") or url,
        "thumbnail": info.get("thumbnail"), "extractor": info.get("extractor"),
        "view_count": info.get("view_count"), "upload_date": info.get("upload_date"),
        "subtitle_langs": sorted((info.get("subtitles") or {}).keys()),
        "auto_caption_langs": sorted((info.get("automatic_captions") or {}).keys()),
    }
    print(f"[meta] {meta['title']} | {duration:.0f}s | {meta['extractor']}", flush=True)

    # 1) platform subtitles (free, and usually better timed than ASR)
    subs_out = out / "subtitles.json"
    lang, tracks = pick_lang(info.get("subtitles") or {})
    if not lang:
        lang, tracks = pick_lang(info.get("automatic_captions") or {})
    if lang and tracks:
        ext_pref = ["json3", "vtt", "srt"]
        track = sorted(tracks, key=lambda t: ext_pref.index(t["ext"]) if t.get("ext") in ext_pref else 9)[0]
        try:
            segs = parse_subtitle(fetch_text(track["url"], track.get("http_headers") or {}), track.get("ext", ""))
            if segs:
                subs_out.write_text(json.dumps({"lang": lang, "auto": lang not in (info.get("subtitles") or {}),
                                                "segments": segs}, ensure_ascii=False, indent=2), encoding="utf-8")
                meta["subtitles"] = {"lang": lang, "segments": len(segs)}
                print(f"[subs] {lang} {len(segs)} 段", flush=True)
        except Exception as e:
            meta["subtitles_error"] = f"{type(e).__name__}: {e}"
            print(f"[subs] 取字幕失败：{e}", flush=True)
    else:
        print("[subs] 该页面没有可用的字幕轨（需自建 ASR）", flush=True)

    formats = info.get("formats") or []
    headers = next((f.get("http_headers") for f in formats if f.get("http_headers")), {}) or {}

    # 2) audio track for ASR
    audios = [f for f in formats if f.get("acodec") not in (None, "none") and f.get("vcodec") == "none"]
    if not audios:
        audios = [f for f in formats if f.get("acodec") not in (None, "none")]
    if not audios:
        print(json.dumps({"ok": False, "stage": "audio", "reason": "没有音频流"}, ensure_ascii=False))
        return 4
    audio = sorted(audios, key=lambda f: (f.get("abr") or 0))[-1]
    audio_path = out / f"audio.{audio.get('ext') or 'm4a'}"
    dl_opts = {"quiet": True, "no_warnings": True, "noprogress": True, "outtmpl": str(audio_path.with_suffix(".%(ext)s")),
               "format": audio["format_id"], "noplaylist": True}
    if args.cookies:
        dl_opts["cookiefile"] = args.cookies
    if args.cookies_from_browser:
        dl_opts["cookiesfrombrowser"] = (args.cookies_from_browser,)
    try:
        with yt_dlp.YoutubeDL(dl_opts) as ydl:
            ydl.download([url])
    except Exception as e:
        print(json.dumps({"ok": False, "stage": "audio", "reason": f"{type(e).__name__}: {e}"[:300]}, ensure_ascii=False))
        return 4
    meta["audio"] = {"format_id": audio["format_id"], "ext": audio.get("ext"),
                     "file": str(audio_path.name), "abr": audio.get("abr")}

    # 3) frames straight from the stream URL, no full download
    frames_out = out / "frames"
    frame_items = []
    if not args.audio_only:
        vids = [f for f in formats if f.get("vcodec") not in (None, "none") and (f.get("height") or 0) <= args.max_height
                and f.get("protocol") in (None, "https", "http")]
        if vids:
            vids.sort(key=lambda f: ((f.get("filesize") or f.get("filesize_approx") or 9e18), -(f.get("height") or 0)))
            video = [f for f in vids if (f.get("height") or 0) == max(x.get("height") or 0 for x in vids)][0]
            frames_out.mkdir(parents=True, exist_ok=True)
            ff = ffmpeg_bin()
            hdr = "".join(f"{k}: {v}\r\n" for k, v in headers.items() if k.lower() in ("referer", "user-agent", "origin", "cookie"))
            n = max(1, args.frames)
            for i in range(n):
                t = duration * (i + 0.5) / n if duration else 0.0
                dst = frames_out / f"{i+1:04d}.jpg"
                cmd = [ff, "-y", "-loglevel", "error"]
                if hdr:
                    cmd += ["-headers", hdr]
                cmd += ["-ss", f"{t:.3f}", "-i", video["url"], "-frames:v", "1",
                        "-vf", "scale=640:-2", "-q:v", "3", str(dst)]
                try:
                    subprocess.run(cmd, capture_output=True, timeout=60)
                except subprocess.TimeoutExpired:
                    pass
                if dst.exists() and dst.stat().st_size > 2000:
                    frame_items.append({"file": f"frames/{dst.name}", "video_sec": round(t, 1),
                                        "mmss": f"{int(t//60):02d}:{int(t%60):02d}"})
            (out / "frames.json").write_text(json.dumps(frame_items, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[frames] {len(frame_items)}/{n} 张（{video.get('height')}p 流直接 seek）", flush=True)
            meta["video_format"] = {"format_id": video["format_id"], "height": video.get("height"), "ext": video.get("ext")}
        else:
            print("[frames] 没有可用的视频流（可能只有音频）", flush=True)

    meta["frames"] = len(frame_items)
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"ok": True, "out": str(out), "title": meta["title"], "duration": duration,
                      "subtitles": meta.get("subtitles"), "frames": meta["frames"],
                      "audio": meta["audio"]["file"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
