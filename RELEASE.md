# Voice Reference Router · 0.2.0a12

**TTS 参考音频自动选择系统**　·　**Automatic reference selection for TTS**

Python 3.10+　 /　 MIT　 /　 Alpha

[中文说明](https://github.com/Muqiu0918/voice-reference-router/blob/v0.2.0a12/README.md) · [English](https://github.com/Muqiu0918/voice-reference-router/blob/v0.2.0a12/README.en.md) · [接入示例 / Integration](https://github.com/Muqiu0918/voice-reference-router/blob/v0.2.0a12/docs/integration.md)

## 中文

从本地 WAV 库为每句台词选参考音频。支持中、日、英三种语言，按角色和语言筛选，再结合语气、语气词位置和文本长度排序。每次选择都返回录音原文和选择理由，方便传给已有的 TTS 引擎。

- 单句与整段剧本均可处理。中性回退和无可用参考分别标记，便于决定哪些台词需要试听或补录。
- 建库时检查削波、信号过弱、可疑断音和跨角色重复录音。选音时重新核对文件内容。
- 可选工具可核对整句听审记录和导出片段。音质和表演仍需实际试听。

首次体验建议下载 **Source code (zip)**，解压后按中文首页运行离线示例。已有 Python 项目可直接安装下方 wheel。

## English

Pick a local reference WAV for each line of Chinese, Japanese or English dialogue. The router filters by speaker and language, then ranks candidates by tone, filler position and text length. Each result includes the transcript and selection reasons for your TTS pipeline.

- Select one line or process an entire script. Fallbacks and missing matches have separate statuses.
- Indexing checks for clipping, weak signals, suspicious gaps and shared PCM across speakers. Selection checks the underlying files again.
- Optional tools check listening records and exported cuts. Audition the result to assess pronunciation and delivery.

For the offline demo, download **Source code (zip)** and follow the English quick start. For an existing Python environment, install the wheel below.

## 下载与安装 · Downloads

| 文件 · File | 用途 · Use |
| --- | --- |
| `voice_reference_router-0.2.0a12-py3-none-any.whl` | Python 安装包 · Install into a Python environment |
| `voice_reference_router-0.2.0a12.tar.gz` | 含示例和测试的源码包 · Source distribution with examples and tests |
| `SHA256SUMS.txt` | 校验上述两个文件 · Checksums for the two files above |

```sh
python -m pip install ./voice_reference_router-0.2.0a12-py3-none-any.whl
voice-ref --help
```

基础选音在本机运行。发行包不含真人录音、模型权重、合成引擎或桌面应用。可选云端审听需要单独启用，本次未做在线验证。

Core routing runs locally. No voice recordings, weights, synthesis engine or desktop app are bundled. Optional cloud review requires explicit opt-in and was not tested online.
