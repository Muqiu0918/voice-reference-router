<div align="center">

# Voice Reference Router

**Automatic reference selection for TTS**

<a href="https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12"><img src="https://img.shields.io/badge/release-0.2.0a12-f9a7b6?style=flat-square&amp;labelColor=464360" alt="Alpha 0.2.0a12"></a>
<img src="https://img.shields.io/badge/Python-3.10%2B-beb2f3?style=flat-square&amp;labelColor=464360" alt="Python 3.10+">
<img src="https://img.shields.io/badge/routing-local-9fe1d6?style=flat-square&amp;labelColor=464360" alt="Local routing">
<img src="https://img.shields.io/badge/languages-ZH%20%C2%B7%20JA%20%C2%B7%20EN-a9d9f7?style=flat-square&amp;labelColor=464360" alt="Chinese, Japanese and English">
<a href="https://github.com/Muqiu0918/voice-reference-router/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-ffda91?style=flat-square&amp;labelColor=464360" alt="MIT"></a>

[中文](README.md) · [Quick start](#quick-start) · [Integration](docs/integration.md) · **[Downloads](https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12)**

<img src="docs/routing.svg" alt="An initial うーん selects initial.wav. A medial うーん selects medial.wav." width="960">

Give it a line of dialogue. Get a matching WAV and its transcript for your TTS engine.

</div>

## Does it matter where “hmm” falls?

The speaker and the question stay the same. Move the hesitation in “What should I do tomorrow?” and the first choice changes.

| Target line | Selected WAV | Reference transcript |
| :--- | :--- | :--- |
| **うーん**、明日はどうしよう。 | `initial.wav` | **うーん**、どうしよう。 |
| 明日は、**うーん**、どうしよう。 | `medial.wav` | そうだね、**うーん**、どうしよう。 |

The library can match a line it has never seen. The router filters by speaker and language, then compares tone, filler position and text length. Each choice comes with a reason.

## Quick start

**[Download the demo ZIP](https://github.com/Muqiu0918/voice-reference-router/archive/refs/tags/v0.2.0a12.zip)**　·　[Use your own WAVs](docs/integration.md)　·　[Install the wheel](https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12)

Use Python 3.10 or later. Extract the ZIP, open a UTF-8 terminal in the directory containing `pyproject.toml` and activate a virtual environment. Core routing uses the standard library and needs no API key or model.

```sh
python -m pip install .
python examples/make_demo.py demo
voice-ref index --root demo/audio --roles demo/roles.json --out demo/index.json
voice-ref select --root demo/audio --index demo/index.json --role role_a --language ja --text "うーん、明日はどうしよう。" --top 1
```

Inspect `candidates[0].path` and `why` in the JSON output. Change the line to `明日は、うーん、どうしよう。` and rerun the last command to reproduce the second choice.

> The demo generates non-speech tones locally and uses annotated text for the cues. The waveforms above are illustrative. Use your own recordings to judge the sound.

## Route a whole script

```sh
voice-ref batch-select --root demo/audio --index demo/index.json --requests demo/requests.json --out demo/results.json
```

Open `demo/results.json` to find lines that need a listen or a new recording. [Compare all six example results](examples/expected-summary.json)

- **`selected`** — The first choice matches the requested tone and required filler cues. Audition it in context.
- **`selected_with_fallback`** — A neutral substitute or an imperfect filler match ranked first. Decide whether to preview it or pause.
- **`no_reference`** — No eligible candidate remains. Check the speaker, language, recordings and transcripts before trying again.

<details>
<summary><strong>How ranking works and which JSON fields to inspect</strong></summary>

| Step | What it does | What to inspect |
| --- | --- | --- |
| Index | Read WAVs and transcripts by speaker and language. Flag sustained clipping, low signal and suspicious gaps. | Each recording’s `quality` |
| Filter | Check source identity and exclude changed files, cross-speaker PCM duplicates, missing transcripts and rejected clips. | Counts by reason in `filtered` |
| Rank | Compare tone, filler words, their positions and text length. Include available review decisions. | Each candidate’s `why`, `score` and `fallback` |
| Hand off | Return the relative WAV path and the words spoken in that recording for your TTS engine. | `path` and `reference_text` |

Supported languages are Chinese (`zh`), Japanese (`ja`) and English (`en`). Tone hints come from transcript rules or an explicit `--tone` label. Scores rank candidates within one request and carry no probability of audio quality.

</details>

[Python integration](docs/integration.md) · [Cross-platform tests](https://github.com/Muqiu0918/voice-reference-router/actions/workflows/checks.yml) · [Release notes](https://github.com/Muqiu0918/voice-reference-router/releases/tag/v0.2.0a12)

## Optional features and privacy

- Local transcription, spectral checks and the GPT-SoVITS adapter require separate dependencies or a running service.
- `voice-guard` and `release-gate` can check review records and exported cuts. Pronunciation, emotion, breath and audible artifacts still need listening.
- Indexing and selection run locally. By default, `astra-review` only prepares a plan. With an API key and an explicit `--send-audio`, it attempts to send selected WAVs to OpenAI and may incur charges. This optional online path was not tested for this release.
- Use recordings you have permission to process. Keep indexes and review records private. They can contain transcripts, paths and audio fingerprints.

## Development and license

After installation, run `python -m unittest discover -s tests`. Some tests skip when optional dependencies are unavailable.

[MIT License](LICENSE) · [Report an issue](https://github.com/Muqiu0918/voice-reference-router/issues) · [中文说明](README.md)
