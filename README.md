![Voice Reference Router · TTS 参考音频自动选择系统](docs/routing.svg)

<div align="center">

**简体中文** · [English](README.en.md)　｜　[快速开始](#快速开始) · [接入指南](docs/integration.md) · [下载与发布说明](https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12)

</div>

# TTS 参考音频自动选择系统

**给它一句台词，从自己的录音库里选出适合这句话的参考 WAV。** Voice Reference Router 会返回候选路径、录音原文和选择理由。语音合成由你接入的 TTS 引擎完成。

同一个角色说「明天怎么办」，犹豫的「嗯」放在哪里，会影响参考音频的选择。用下面的离线示例可以复现这两次选择。

| 目标台词 | 语气词位置 | 首选录音 |
| --- | --- | --- |
| **うーん**、明日はどうしよう。 | 句首 | `role_a/initial.wav` |
| 明日は、**うーん**、どうしよう。 | 句中 | `role_a/medial.wav` |

示例音频是本地生成的测试音，语气和位置来自配套文本。它能演示选音逻辑，实际听感需要用自己的录音验证。

## 快速开始

需要 **Python 3.10 或更高版本**。基础选音只依赖 Python 标准库，无需 API 密钥、模型权重或联网推理。

下载 [源码 ZIP](https://github.com/Muqiu0918/voice-reference-router/archive/refs/tags/v0.2.0a12.zip) 并解压，在含 `pyproject.toml` 的目录中使用虚拟环境运行。以下示例使用 UTF-8 终端。

```sh
python -m pip install .
python examples/make_demo.py demo
voice-ref index --root demo/audio --roles demo/roles.json --out demo/index.json
voice-ref select --root demo/audio --index demo/index.json --role role_a --language ja --text "うーん、明日はどうしよう。" --top 1
```

最后一行会打印 JSON。把台词改为 `明日は、うーん、どうしよう。`，对比 `candidates[0].path` 和 `why`。已有自己的录音库，可直接看[目录、转写和 Python 调用示例](docs/integration.md)。

## 它怎样选音

| 环节 | 做什么 | 可查看的结果 |
| --- | --- | --- |
| 建库 | 按角色和语言读取 WAV 与转写，检查持续削波、有效信号和可疑断音 | 每条录音的 `quality` |
| 过滤 | 检查文件是否被替换，排除跨角色重复 PCM、缺少转写和被否决的候选 | `filtered` 中的排除原因 |
| 排序 | 比较语气、语气词和所在位置、文本长度，结合已有复核结果排名 | 候选的 `why`、`score` 和 `fallback` |
| 交给引擎 | 提供相对路径及录音原文。由调用方决定是否接受退选结果 | `path` 与 `reference_text` |

支持中文 `zh`、日语 `ja`、英语 `en`。默认根据转写和文本规则判断语气，也可以明确指定 `--tone`。分数用于同一次请求内的候选排序，不能当作音质概率。

## 接入前看这三个状态

- **`selected`**　首选符合语气与目标语气词要求，仍需按场景试听。
- **`selected_with_fallback`**　首选使用中性语气或语气词位置等条件未完全匹配。可以先试听，或由程序暂停。
- **`no_reference`**　没有合适的候选，返回空列表。检查角色、语言、录音和转写后再试。

整段剧本可用一条命令批量处理。每行都有独立的状态，便于找出需要补录的台词。

```sh
voice-ref batch-select --root demo/audio --index demo/index.json --requests demo/requests.json --out demo/results.json
```

[查看 6 条示例结果](examples/expected-summary.json) · [Python 与引擎接入](docs/integration.md) · [版本说明](RELEASE.md)

## 可选功能与数据边界

- 本地转写、频谱检查和 GPT-SoVITS 接入需要另行准备对应依赖或服务。基础选音可以单独使用。
- `voice-guard` 与 `release-gate` 可辅助核对试听记录和导出片段。程序无法替代对发音、情绪、气息和电音的实际听辨。
- 基础命令在本机处理音频。`astra-review` 默认只生成计划。显式使用 `--send-audio` 并配置密钥后，会尝试向 OpenAI 发送所选 WAV，可能产生费用。该可选接口未经本次在线验证。
- 请仅使用有权处理的录音。索引和复核文件可能含转写、文件路径与音频摘要，请留在本机。

## 开发与许可

安装后运行 `python -m unittest discover -s tests`。可选依赖缺失时，部分测试会跳过。

[MIT License](LICENSE) · [反馈问题](https://github.com/Muqiu0918/voice-reference-router/issues) · [English documentation](README.en.md)
