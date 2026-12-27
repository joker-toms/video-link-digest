---
name: video-link-digest
description: 给一个视频链接（B站/抖音/快手/YouTube 等），走接口取元数据、字幕、音轨与直链关键帧，多路转写交叉校验后整理成带时间码的笔记。用户说“这个链接讲了什么/帮我整理视频内容/视频转文字/做视频笔记”时用；不录屏、不播放、不抓屏幕。
---

# 视频链接 → 带时间码笔记（接口路线）

不打开浏览器播放，不抓屏幕。全部数据来自平台接口与模型接口：`yt-dlp` 拿元数据和直链，平台字幕轨优先，没有就用本地或云端 ASR，帧直接从视频流里 seek 出来。

## 一条命令链

```bash
CAP=runs/<slug>                     # 本次抓取目录，slug 用视频主题或 BV 号
python scripts/ingest.py --url "<链接>" --out $CAP --frames 12
python scripts/transcribe.py --capture $CAP --source local     # 有字幕轨时先 --source subtitle
python scripts/fuse.py     --capture $CAP
python scripts/pack.py     --capture $CAP                      # 得到 $CAP/digest_context.md
```

然后 `Read $CAP/digest_context.md`，按它写笔记。**不要跳过 fuse**：它才是把多路来源对齐、打分、标出分歧的那一步。

- 首次用本地 ASR：`python scripts/setup_asr.py`（会用旧缓存，没缓存才下 230 MB）。
- 需要平台字幕（B站 ai-zh 要登录）：`--cookies-from-browser edge` 或导出 `cookies.txt` 后 `--cookies cookies.txt`。
- 有云 ASR：`--source cloud`，读 `VLD_ASR_BASE_URL / VLD_ASR_KEY / VLD_ASR_MODEL`。
- 有视觉模型：`python scripts/vision.py --capture $CAP --task ocr --crop-bottom 0.28` 把硬字幕变成第三路；没有 key 就自己 `Read` 帧，肉眼读字幕，写进 `$CAP/sources/ocr.json`（段结构与其它 source 相同：`{"segments":[{"start","end","text"}]}`）。

## 多路径 = 准确性，按这个顺序叠加

| 路径 | 拿到什么 | 何时用 |
|---|---|---|
| 平台字幕轨（人工 > 自动） | 精确时间码，零成本 | 有就用，`ingest.py` 自动挑中文优先 |
| 本地 SenseVoice | 逐句中文，约 24× 实时 | 默认兜底，离线可用 |
| 云 ASR | 另一家模型，口径不同 | 有 key 时跑一遍做交叉 |
| 帧 OCR（VLM 或看图） | 硬字幕/PPT 上的文字 | 讲解类、字幕烧进画面时 |
| 多模型 VLM 描述 | 画面内容 | `vision.py --models a,b`，输出里记一致度 |

`fuse.py` 按时间重叠对齐，算字符级一致度：≥0.90 记 high，≥0.60 medium，其余 low；只有一路时记 single。**medium/low 的行不许写成确定事实**，要么去 `conflicts.md` 看另一路原文，要么读对应帧核对。

## 交付前必须过的四项

1. `fuse.py` 的 `verdict` 不是 `ok`（`single-source` / `review` / `sparse`）时，至少读 3 张帧核对时间码与内容，并把核对结论写进笔记的“存疑”一节。
2. 笔记里每条要点都带 `[mm:ss]`，能点回原视频。
3. 引用的数字、人名、产品名在转写里出现过原文，不要凭印象补全。
4. 纯音乐/无人声、DRM 页面、需要登录的视频，直接说明拿不到哪一部分，不要编。

细化的验收清单与阈值见 `references/acceptance.md`；平台风控、cookie 锁库、403、抖音短链等坑见 `references/pitfalls.md`。

## 产物

- `$CAP/digest_context.md` 是给模型看的素材包（元信息 + 置信分布 + 逐句转写 + 帧清单）。
- 笔记本身写到用户指定位置，默认与视频同名，Markdown，开头放链接、时长、作者与“取值可信度”一行。
- 需要证据时保留 `$CAP/transcript.json`、`conflicts.md`、`frames/`；`audio16k.wav`、`chunks/` 等中间件脚本自己清。
