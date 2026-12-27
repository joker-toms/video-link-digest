# video-link-digest

给一个视频链接（B 站 / 抖音 / 快手 / YouTube 等），走平台接口与模型接口拿元数据、字幕、音轨和关键帧，多路转写交叉校验后整理成带时间码的笔记。

**不录屏、不打开浏览器播放、不抓屏幕。** 所有数据来自接口：`yt-dlp` 取流地址与字幕轨，音频本地 SenseVoice 离线转写（或任意 OpenAI 兼容 ASR），帧直接从视频流里 seek 出来。

## 为什么多路径

单一路径的转写错误无法自证。这里对同一段视频尽量拿两路以上互相独立的文本，按时间重叠对齐后算字符级一致度：

| 路径 | 拿到什么 | 何时用 |
|---|---|---|
| 平台字幕轨（人工 > 自动） | 精确时间码，零成本 | 有就用，`ingest.py` 自动挑中文优先 |
| 本地 SenseVoice | 逐句中文，约 24× 实时 | 默认兜底，离线可用 |
| 云 ASR | 另一家模型，口径不同 | 配了 key 就跑一遍做交叉 |
| 帧 OCR（VLM 或人工看图） | 硬字幕 / PPT 文字 | 讲解类、字幕烧进画面 |
| 多模型 VLM 描述 | 画面内容 | `vision.py --models a,b`，输出记一致度 |

`fuse.py` 给每段打 `high ≥0.90 / medium ≥0.60 / low` 标记，分歧写入 `conflicts.md`，笔记里 medium/low 的行不许当确定事实。

## 安装

```bash
python -m pip install -U yt-dlp sherpa-onnx numpy imageio-ffmpeg pillow
python scripts/setup_asr.py        # 首次，约 230 MB 模型（有旧缓存直接复用）
```

需要 Python 3.10+；没有系统 ffmpeg 时 `imageio-ffmpeg` 会提供二进制。

## 用法

```bash
CAP=runs/demo
python scripts/ingest.py --url "https://www.bilibili.com/video/BVxxxx" --out $CAP --frames 12
python scripts/transcribe.py --capture $CAP --source local     # 有字幕轨时先 --source subtitle
python scripts/fuse.py     --capture $CAP
python scripts/pack.py     --capture $CAP                     # 产出 $CAP/digest_context.md
```

然后读 `digest_context.md` 写笔记。**不要跳过 fuse**：对齐、打分、标分歧都在这一步。

可选：

- 平台字幕要登录态：`--cookies-from-browser edge`，或导出 Netscape `cookies.txt` 后 `--cookies cookies.txt`（浏览器开着时 cookie 库被锁，会返回 exit 3）。
- 云 ASR：`--source cloud`，读 `VLD_ASR_BASE_URL / VLD_ASR_KEY / VLD_ASR_MODEL`。
- 视觉模型：`python scripts/vision.py --capture $CAP --task ocr --crop-bottom 0.28`，读 `VLD_VLM_BASE_URL / VLD_VLM_KEY / VLD_VLM_MODEL`；没 key 就自己看 `frames/*.jpg`，把字幕写进 `$CAP/sources/ocr.json`。

## 目录

```
SKILL.md                 在 Agent 里触发本技能时的操作说明
references/acceptance.md 验收清单（★ 必过项）与 2026-12 实测基线
references/pitfalls.md   平台风控、cookie 锁库、403、seek 等已知坑
scripts/ingest.py        元数据 / 字幕轨 / 音轨 / 直链抽帧
scripts/transcribe.py    本地 SenseVoice · 云 ASR · 字幕复用
scripts/fuse.py          多路对齐、一致度打分、conflicts.md
scripts/pack.py          汇总为 digest_context.md
scripts/vision.py        帧 OCR / 画面描述，多模型投票
scripts/setup_asr.py     离线模型获取（复用旧缓存）
```

## 退出码

`0` 成功 · `2` 解析或输入缺失 · `3` 需要登录 / 风控 / 未配置 key · `4` 下载或转写失败（含纯音乐无人声）。

## 边界

- 只处理用户提供的公开链接；登录 cookie 仅在本机使用，不写入任何交付物与日志。
- 下载的音轨与帧是临时中间物，交付后清理，不二次分发原片。
- DRM 站点（爱奇艺 / Netflix 等）取不到流，直接说明不支持；YouTube 在部分网络需代理。
- 实测基线见 `references/acceptance.md`：B 站 34 分钟视频，未登录无字幕轨，本地 ASR 288 段 / 覆盖 90.8% / 约 24× 实时，双源一致度均值 0.924。

## License

个人自用工具，未指定开源许可；如需复用请先联系作者。
