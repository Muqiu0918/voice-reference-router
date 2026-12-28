# 接入自己的录音库 · Integrate your WAV library

[中文首页](../README.md) · [English home](../README.en.md) · [Release notes](../RELEASE.md)

## 1　准备音频和转写 · Recordings and transcripts

每个角色用唯一的 `id` 和一个语言代码。一个说话人有多种语言时，分别建库并使用不同的 ID。请使用有权处理的 PCM16 WAV，单声道或双声道，采样率 8–96 kHz，单条最多 90 秒。少于 0.35 秒和有效信号过少的片段将被排除。下游引擎可能另有限制。

Use a unique role ID per speaker and language. Store each role in a separate directory. Use authorized PCM16 WAVs, mono or stereo, 8–96 kHz, up to 90 seconds each. Clips shorter than 0.35 seconds or with too little audible signal are rejected. Your synthesis engine may impose tighter limits.

```text
library/
├── roles.json
└── audio/
    └── narrator/
        ├── comfort.wav
        └── greeting.wav
```

`library/roles.json` 中的 `directory` 相对音频根目录，`samples` 的键相对角色目录。录音原文应与实际录音一致。

The directory is relative to the audio root. Sample keys are relative to the role directory. Supply the actual transcript of each recording.

```json
{
  "roles": [
    {
      "id": "narrator",
      "language": "zh",
      "directory": "narrator",
      "samples": {
        "comfort.wav": {"text": "别勉强，慢慢来。", "tone": "warm"},
        "greeting.wav": {"text": "我们明天见。", "tone": "neutral"}
      }
    }
  ]
}
```

```sh
voice-ref index --root library/audio --roles library/roles.json --out library/index.json
voice-ref select --root library/audio --index library/index.json --role narrator --language zh --text "不用着急，我陪你。" --top 1
```

`tone` 可省略。支持的标签为 `neutral`、`warm`、`playful`、`hesitant`、`firm`、`question`、`unknown`。缺少转写的音频无法参与常规选择。替换音频或修改标注后请重建索引。

Tone is optional. The router uses text cues when the label is absent. A missing transcript prevents normal selection. Rebuild the index after editing a recording or its metadata.

## 2　传给 TTS · Pass the selection to your engine

下面采用严格策略，只接收 `selected`。分别保留录音原文和要合成的新台词。

This example accepts only an exact routing result. Keep the reference transcript separate from the line you want the engine to speak.

```python
from pathlib import Path
import json
from voice_reference_router import choose

root = Path("library/audio").resolve()
index = json.loads(Path("library/index.json").read_text(encoding="utf-8"))
line = "不用着急，我陪你。"
result = choose(index, "narrator", "zh", line, root=root, top=1)

if result["status"] == "selected":
    ref = result["candidates"][0]
    print(root / ref["path"], ref["reference_text"], line, sep="\n")
else:
    print(result["status"], result["filtered"])
```

| 字段 · Field | 用途 | Use |
| --- | --- | --- |
| `path` | 在音频根目录下定位参考 WAV | Locate the reference WAV under the audio root |
| `reference_text` | 录音里实际说出的内容 | Transcript of that recording |
| `why` | 角色、语言、语气与语气词匹配依据 | Reasons for the choice |
| `filtered` | 同角色、同语言候选被排除的原因统计 | Counts of filtered candidates within the requested role and language |

`select` 的退出码为 0 时仍需检查是否使用了回退。退出码 3 表示未选中或需要暂停，2 表示输入或运行错误。批量接口还会逐行报告 `invalid_request`。

For `select`, exit code 0 can include fallback. Code 3 means no match or a hold, and 2 signals an input or execution error. Check every item from `batch-select`, including `invalid_request`.

## 3　按需启用 · Optional tools

| 目的 · Task | 入口 · Command | 要求 · Requirements |
| --- | --- | --- |
| 只使用已复核素材 · Require reviewed clips | `review-packet` → `review` → `select --require-review` | 使用匹配的角色、语言和 PCM 摘要提交复核记录 · Supply matching review decisions |
| 频谱检查 · Spectral hints | `index --spectral` | `python -m pip install ".[spectral]"` |
| 缺稿时本地转写 · Local transcription | `index --asr-model DIR` | `python -m pip install ".[asr]"`，另备本地模型 · Provide a local model directory |
| 预览引擎参数 · Preview an engine plan | `dictionary` → `engine-plan` | 只生成计划 · Plan only |
| 本地合成衔接 · Local rendering adapter | `render-local --help` | 另行运行 GPT-SoVITS 并加载正确权重 · Run your own loopback server with the right voice |
| 核验导出 · Check an export | `audit-export` / `release-gate` | 成片解码需要 FFmpeg，后者还需要独立复听记录 · Media decoding needs FFmpeg and the gate needs independent listening evidence |

`voice-guard inspect` 只提供整句复核信息。缺少证据会暂停。示例和测试使用的模拟评审数据不能作为真实发布依据。

`voice-guard inspect` checks whole-utterance evidence. Missing evidence can put a line on hold. Test fixtures cannot establish that someone actually listened.

`astra-review` 默认不发音频。显式启用 `--send-audio` 会尝试把音频发送到外部接口，可能产生费用。仅在获得授权并确认服务可用后启用。

The optional `astra-review` adapter prepares a local plan by default. Explicit `--send-audio` attempts a billable external transfer. Check permissions and service availability first.
