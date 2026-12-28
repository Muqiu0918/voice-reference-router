<div align="center">

# Voice Reference Router

**TTS 参考音频自动选择系统**

<a href="https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12"><img src="https://img.shields.io/badge/release-0.2.0a12-f9a7b6?style=flat-square&amp;labelColor=464360" alt="Alpha 0.2.0a12"></a>
<img src="https://img.shields.io/badge/Python-3.10%2B-beb2f3?style=flat-square&amp;labelColor=464360" alt="Python 3.10+">
<img src="https://img.shields.io/badge/routing-local-9fe1d6?style=flat-square&amp;labelColor=464360" alt="Local routing">
<img src="https://img.shields.io/badge/languages-ZH%20%C2%B7%20JA%20%C2%B7%20EN-a9d9f7?style=flat-square&amp;labelColor=464360" alt="Chinese, Japanese and English">
<a href="https://github.com/Muqiu0918/voice-reference-router/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-ffda91?style=flat-square&amp;labelColor=464360" alt="MIT"></a>

[English](README.en.md)　·　[快速开始](#快速开始)　·　[接入指南](docs/integration.md)　·　**[下载](https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12)**

<img src="docs/routing.svg" alt="句首的「うーん」选中 initial.wav，句中的「うーん」选中 medial.wav" width="960">

输入一句台词，从自己的录音库挑出参考 WAV。把录音和原文一起交给你的 TTS 引擎。

</div>

## 「嗯」放在哪里，会改变选音吗？

同一个角色，想说的都是「明天怎么办」。把迟疑的「嗯」挪个位置，首选录音就变了。

| 要说的台词 | 选中的参考音频 | 录音里的原话 |
| :--- | :--- | :--- |
| **うーん**、明日はどうしよう。 | `initial.wav` | **うーん**、どうしよう。 |
| 明日は、**うーん**、どうしよう。 | `medial.wav` | そうだね、**うーん**、どうしよう。 |

录音库里不必恰好有这句台词。选音时，程序会先核对角色和语言，再比较语气、语气词位置和文本长度。每次选择都能查到理由。

## 快速开始

**[下载示例 ZIP](https://github.com/Muqiu0918/voice-reference-router/archive/refs/tags/v0.2.0a12.zip)**　·　[已有录音库，直接接入](docs/integration.md)　·　[只安装 Python 包](https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12)

需要 Python 3.10 或更高版本。解压 ZIP，在含 `pyproject.toml` 的目录打开 UTF-8 终端并激活虚拟环境。基础选音只用 Python 标准库，无需 API 密钥或模型。

```sh
python -m pip install .
python examples/make_demo.py demo
voice-ref index --root demo/audio --roles demo/roles.json --out demo/index.json
voice-ref select --root demo/audio --index demo/index.json --role role_a --language ja --text "うーん、明日はどうしよう。" --top 1
```

最后一条命令会返回 JSON。查看 `candidates[0].path` 和 `why`，然后把台词换成 `明日は、うーん、どうしよう。` 再跑一次，即可复现上图。

> 示例在本地生成测试音，语气来自配套文本。图中波形为示意。想判断实际听感，请换用自己的录音。

## 一次处理整段剧本

```sh
voice-ref batch-select --root demo/audio --index demo/index.json --requests demo/requests.json --out demo/results.json
```

打开 `demo/results.json`，先找出需要试听或补录的台词。[对照六条示例结果](examples/expected-summary.json)

- **`selected`**　首选符合语气与目标语气词要求，仍需按场景试听。
- **`selected_with_fallback`**　首选使用中性语气或语气词位置等条件未完全匹配。可以先试听，或由程序暂停。
- **`no_reference`**　没有合适的候选，返回空列表。检查角色、语言、录音和转写后再试。

<details>
<summary><strong>展开选音流程与 JSON 字段</strong></summary>

| 环节 | 做什么 | 可查看的结果 |
| --- | --- | --- |
| 建库 | 按角色和语言读取 WAV 与转写，检查持续削波、有效信号和可疑断音 | 每条录音的 `quality` |
| 过滤 | 检查文件是否被替换，排除跨角色重复 PCM、缺少转写和被否决的候选 | `filtered` 中的排除原因 |
| 排序 | 比较语气、语气词和所在位置、文本长度，结合已有复核结果排名 | 候选的 `why`、`score` 和 `fallback` |
| 交给引擎 | 提供相对路径及录音原文。由调用方决定是否接受退选结果 | `path` 与 `reference_text` |

支持中文 `zh`、日语 `ja`、英语 `en`。默认根据转写和文本规则判断语气，也可以明确指定 `--tone`。分数用于同一次请求内的候选排序，不能当作音质概率。

</details>

[查看 Python 接入代码](docs/integration.md) · [跨平台测试](https://github.com/Muqiu0918/voice-reference-router/actions/workflows/checks.yml) · [发布说明](https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12)

## 可选功能与数据边界

- 本地转写、频谱检查和 GPT-SoVITS 接入需要另行准备对应依赖或服务。基础选音可以单独使用。
- `voice-guard` 与 `release-gate` 可辅助核对试听记录和导出片段。程序无法替代对发音、情绪、气息和电音的实际听辨。
- 基础命令在本机处理音频。`astra-review` 默认只生成计划。显式使用 `--send-audio` 并配置密钥后，会尝试向 OpenAI 发送所选 WAV，可能产生费用。该可选接口未经本次在线验证。
- 请仅使用有权处理的录音。索引和复核文件可能含转写、文件路径与音频摘要，请留在本机。

## 开发与许可

安装后运行 `python -m unittest discover -s tests`。可选依赖缺失时，部分测试会跳过。

[MIT License](LICENSE) · [反馈问题](https://github.com/Muqiu0918/voice-reference-router/issues) · [English documentation](README.en.md)
