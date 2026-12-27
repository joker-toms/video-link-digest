# 已知坑与处置（实测优先）

## 1. 平台
- **B站未登录没有字幕轨**：`subtitles` 与 `automatic_captions` 都是空（27 类页面验证过）。要 ai-zh 必须带登录态，走 `--cookies-from-browser edge` 或 `cookies.txt`。
- **浏览器开着时读不到 cookie 库**：`Could not copy Chrome cookie database`（Edge/Chrome 均如此）。处置：关浏览器重试，或浏览器装扩展导出 Netscape `cookies.txt`，用 `--cookies`。
- **直链必须带 `Referer`**：B站 CDN 校验来源，缺 Referer 抽帧 403。`ingest.py` 已从 format 的 `http_headers` 自动带上。
- **短链**（v.douyin.com / b23.tv / xhslink）：先跟跳，再交给 yt-dlp；跟跳失败时原样传。
- **抖音/快手风控 412**：常表现为解析阶段 412 或签名失败；换 `--cookies` 再试一次，仍失败就明说，不要反复请求。
- **YouTube 本机直连不通**：`WinError 10054`，需要在有代理的机器上跑。

## 2. 抽帧
- 系统没装 ffmpeg 时，`imageio_ffmpeg.get_ffmpeg_exe()` 提供 9.x 二进制，够用。
- `-ss` 放在 `-i` 前（输入侧 seek）才快；放后面会从头解码到该点，34 分钟视频会慢到不可用。
- 只挑 `height <= --max-height(默认480)` 的流：更小的分辨率既够看清字幕，下载和 seek 也更快。
- 抽到的帧普遍 <2 KB 说明是纯色/黑帧，可能抽到了转场，重抽或换时间点。

## 3. 转写
- SenseVoice 单段太长会掉字：脚本按 15s 上限在低能量点切分，`--segment-max` 可调。
- 说话快/背景音乐大时，VAD 阈值 0.5 可能把小段落切碎：调 `min_silence_duration`（0.35 → 0.5）更稳。
- 纯音乐、掌声、无人声 → `segments=0`，exit 4；这是正常结果，不是失败。
- 云 ASR 走 OpenAI 兼容 `/audio/transcriptions`，切 600s 分片上传；返回没有 `segments` 时按整片一段落，时间码会很粗。
- 中英混说时 SenseVoice 直接出中文+英文原文，`use_itn=True` 已开数字规整。

## 4. 融合
- 对齐靠时间重叠 ≥30%，段太碎（<0.5s）会被跳过；OCR 段只有单帧时间点时按 ±1s 展开。
- 一致度是字符级 `SequenceMatcher`，标点/空格已归一；同义改写会判低，这是期望行为——低就人工看，不要放宽阈值糊过去。
- 只有一路来源（很常见）时所有段记 `single`，`verdict=single-source`，笔记里必须标注“单一来源”。

## 5. 隐私与合规
- 只处理用户给出的公开链接；登录态 cookie 只在本机使用，不要写进任何交付物或日志。
- 下载的音轨、帧属于临时中间物，交付后清理；不要二次分发原片。
