![Voice Reference Router · Local reference selection for TTS](docs/routing.svg)

<div align="center">

[简体中文](README.md) · **English**　｜　[Quick start](#quick-start) · [Integration guide](docs/integration.md) · [Downloads](https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12)

</div>

# Automatic reference selection for TTS

**Give the router a line of dialogue and a local library of recordings.** It returns a ranked list of WAV paths, their transcripts and the reasons behind each choice. Your TTS engine handles synthesis.

The same speaker can hesitate at the start or in the middle of a sentence. Here is how the offline demo handles two versions of “Hmm, what should I do tomorrow?”

| Target line | Position of “hmm” | First choice |
| --- | --- | --- |
| **うーん**、明日はどうしよう。 | Initial | `role_a/initial.wav` |
| 明日は、**うーん**、どうしよう。 | Medial | `role_a/medial.wav` |

The demo generates non-speech tones locally and pairs them with example transcripts. This makes the routing decisions reproducible. Use your own recordings to judge the sound.

## Quick start

Use **Python 3.10+**. Core selection runs locally with the Python standard library. It needs no API key, model weights or inference service.

Download the [source ZIP](https://github.com/Muqiu0918/voice-reference-router/archive/refs/tags/v0.2.0a12.zip), extract it and open a UTF-8 terminal in the directory containing `pyproject.toml`. Run these commands in a virtual environment.

```sh
python -m pip install .
python examples/make_demo.py demo
voice-ref index --root demo/audio --roles demo/roles.json --out demo/index.json
voice-ref select --root demo/audio --index demo/index.json --role role_a --language ja --text "うーん、明日はどうしよう。" --top 1
```

The last command prints JSON. Change the line to `明日は、うーん、どうしよう。` and compare `candidates[0].path` and `why`. Have your own WAV files? See [the manifest and Python example](docs/integration.md).

## How the router chooses

| Step | What it does | What to inspect |
| --- | --- | --- |
| Index | Read WAVs and transcripts by speaker and language. Flag sustained clipping, low signal and suspicious gaps. | Each recording’s `quality` |
| Filter | Check source identity and exclude changed files, cross-speaker PCM duplicates, missing transcripts and rejected clips. | Counts by reason in `filtered` |
| Rank | Compare tone, filler words, their positions and text length. Include available review decisions. | Each candidate’s `why`, `score` and `fallback` |
| Hand off | Return the relative WAV path and the words spoken in that recording for your TTS engine. | `path` and `reference_text` |

Supported languages are Chinese (`zh`), Japanese (`ja`) and English (`en`). Tone hints come from transcript rules or an explicit `--tone` label. Scores rank candidates within one request and carry no probability of audio quality.

## Handling results

- **`selected`** — The first choice matches the requested tone and required filler cues. Audition it in context.
- **`selected_with_fallback`** — A neutral substitute or an imperfect filler match ranked first. Decide whether to preview it or pause.
- **`no_reference`** — No eligible candidate remains. Check the speaker, language, recordings and transcripts before trying again.

For a script, process a JSON array and inspect each result independently.

```sh
voice-ref batch-select --root demo/audio --index demo/index.json --requests demo/requests.json --out demo/results.json
```

[Six example outcomes](examples/expected-summary.json) · [Python and engine integration](docs/integration.md) · [Release notes](RELEASE.md)

## Optional features and privacy

- Local transcription, spectral checks and the GPT-SoVITS adapter require separate dependencies or a running service.
- `voice-guard` and `release-gate` can check review records and exported cuts. Pronunciation, emotion, breath and audible artifacts still need listening.
- Indexing and selection run locally. By default, `astra-review` only prepares a plan. With an API key and an explicit `--send-audio`, it attempts to send selected WAVs to OpenAI and may incur charges. This optional online path was not tested for this release.
- Use recordings you have permission to process. Keep indexes and review records private. They can contain transcripts, paths and audio fingerprints.

## Development and license

After installation, run `python -m unittest discover -s tests`. Some tests skip when optional dependencies are unavailable.

[MIT License](LICENSE) · [Report an issue](https://github.com/Muqiu0918/voice-reference-router/issues) · [中文说明](README.md)
