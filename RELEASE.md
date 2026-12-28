# Voice Reference Router · 0.2.0a12

<div align="center">

**TTS 参考音频自动选择系统**<br>Automatic reference selection for TTS

<img src="https://raw.githubusercontent.com/Muqiu0918/voice-reference-router/main/docs/routing.svg" width="960" alt="句首和句中的「うーん」分别选中 initial.wav 和 medial.wav · Two positions, two matching WAVs">

[中文指南](https://github.com/Muqiu0918/voice-reference-router/blob/main/README.md)　·　[English](https://github.com/Muqiu0918/voice-reference-router/blob/main/README.en.md)　·　[接入 / Integration](https://github.com/Muqiu0918/voice-reference-router/blob/main/docs/integration.md)

</div>

## 下载 · Downloads

| 用途 · Goal | 文件 · File |
| :--- | :--- |
| **运行离线示例** · Try the demo | **[Demo ZIP](https://github.com/Muqiu0918/voice-reference-router/archive/refs/tags/v0.2.0a12.zip)** |
| **接入已有项目** · Install in Python | **[Python wheel](https://github.com/Muqiu0918/voice-reference-router/releases/download/v0.2.0a12/voice_reference_router-0.2.0a12-py3-none-any.whl)** |
| 从源码构建 · Build from source | [Source .tar.gz](https://github.com/Muqiu0918/voice-reference-router/releases/download/v0.2.0a12/voice_reference_router-0.2.0a12.tar.gz) |
| 校验两个安装包 · Verify packages | [SHA-256](https://github.com/Muqiu0918/voice-reference-router/releases/download/v0.2.0a12/SHA256SUMS.txt) |

<div align="center">

<a href="https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12"><img src="https://img.shields.io/badge/release-0.2.0a12-f9a7b6?style=flat-square&amp;labelColor=464360" alt="Alpha 0.2.0a12"></a>
<img src="https://img.shields.io/badge/Python-3.10%2B-beb2f3?style=flat-square&amp;labelColor=464360" alt="Python 3.10+">
<img src="https://img.shields.io/badge/routing-local-9fe1d6?style=flat-square&amp;labelColor=464360" alt="Local routing">
<img src="https://img.shields.io/badge/languages-ZH%20%C2%B7%20JA%20%C2%B7%20EN-a9d9f7?style=flat-square&amp;labelColor=464360" alt="Chinese, Japanese and English">
<a href="https://github.com/Muqiu0918/voice-reference-router/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-ffda91?style=flat-square&amp;labelColor=464360" alt="MIT"></a>

[Windows · macOS · Linux　✓　7/7](https://github.com/Muqiu0918/voice-reference-router/actions/runs/52249952635)

</div>

## 试一次选音 · Try it

解压 ZIP 后，按[快速开始](https://github.com/Muqiu0918/voice-reference-router/blob/main/README.md#快速开始)运行示例。同一个角色说「明天怎么办」，把「うーん」从句首移到句中，首选参考就会从 `initial.wav` 变成 `medial.wav`。

Unzip the demo and follow the [quick start](https://github.com/Muqiu0918/voice-reference-router/blob/main/README.en.md#quick-start). Move “hmm” from the start to the middle of the line and the router switches WAVs. The demo pairs synthetic test tones with transcripts.

<details>
<summary><strong>已下载 wheel？展开安装命令 · Install the downloaded wheel</strong></summary>

在下载目录打开终端，激活虚拟环境后运行以下命令。<br>
Open a terminal in the download directory and activate your virtual environment.

```sh
python -m pip install ./voice_reference_router-0.2.0a12-py3-none-any.whl
voice-ref --help
```

</details>

## 功能 · What it does

- **按台词选音**　支持中、日、英。按角色和语言筛选，再比较语气、语气词位置和文本长度，返回 WAV 路径、录音原文和理由。<br>
  **Per-line matching**　Rank local Chinese, Japanese and English recordings by delivery cues. Get the WAV path, transcript and reasons for each pick.
- **批量处理**　整段剧本一次选音，分开标出回退结果和无匹配的台词。<br>
  **Batch routing**　Process a script and distinguish fallback choices from missing matches.
- **建库检查**　标记削波、弱信号和可疑断音，排除跨角色重复音频。<br>
  **Library checks**　Flag clipping, weak signals and suspicious gaps. Exclude duplicate recordings across speakers.

> 基础选音在本地完成。示例仅用非语音测试音。合成引擎、模型、真人录音和桌面应用需自行准备。可选云端审听须主动开启，本次未做在线验证。
>
> Core routing runs locally. Bring your own recordings and TTS engine. No weights or desktop app are bundled. Optional cloud review requires opt-in and was not tested online.
