"""Run the installed, dependency-free CLI on synthetic WAVs; never sends audio."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import sysconfig
import tempfile

ROOT = Path(__file__).resolve().parents[1]

def wheel_in(directory: Path) -> Path:
    wheels = sorted(directory.glob("voice_reference_router-*.whl"))
    if len(wheels) != 1:
        raise SystemExit("Expected exactly one voice_reference_router wheel")
    return wheels[0].resolve()

def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))

def require(ok, why):
    if not ok:
        raise RuntimeError(why)

def run():
    entry = Path(sysconfig.get_path("scripts")) / ("voice-ref.exe" if os.name == "nt" else "voice-ref")
    require(entry.is_file(), "No installed voice-ref entry point in this environment")
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in {"OPENAI_API_KEY", "PYTHONPATH", "PYTHONHOME"}}
    env.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    help_runs = []

    with tempfile.TemporaryDirectory(prefix="voice router check ") as tmp:
        cwd = Path(tmp)
        fixture = cwd / "样本 テスト"
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            env[name] = "http://127.0.0.1:9"

        def call(*cmd, expected=0):
            p = subprocess.run([str(v) for v in cmd], cwd=cwd, env=env, check=False,
                               encoding="utf-8", capture_output=True, timeout=30)
            require(p.returncode == expected, f"{cmd[1]}: expected exit {expected}, got {p.returncode}: {p.stderr[-500:]}")
            return p

        call(sys.executable, ROOT / "examples/make_demo.py", fixture)
        engine = [entry]
        for sub in ("index", "select", "batch-select", "verify", "review-packet", "score-bench"):
            call(*engine, sub, "--help")
            help_runs.append(sub)
        audio, roles, index = (fixture / s for s in ("audio", "roles.json", "indexed.json"))
        requests = fixture / "requests.json"
        direct = fixture / "direct.json"
        second_index = fixture / "indexed-again.json"
        batch, batch_again = (fixture / s for s in ("batch.json", "batch-again.json"))
        call(*engine, "index", "--root", audio, "--roles", roles, "--out", index)
        call(*engine, "index", "--root", audio, "--roles", roles, "--out", second_index)
        args = ("batch-select", "--root", audio, "--index", index, "--requests", requests)
        call(*engine, *args, "--out", batch)
        call(*engine, *args, "--out", batch_again)
        require(batch.read_bytes() == batch_again.read_bytes(), "Non-deterministic batch selection")
        expected = read(ROOT / "examples/expected-summary.json")
        index_rows, rerun = (read(p)["assets"] for p in (index, second_index))
        require(index_rows == rerun, "Index records changed on identical input")
        observed = [{"id": r["id"], "status": r["status"],
                     "selected": r["candidates"][0]["path"] if r["candidates"] else None}
                    for r in read(batch)]
        require(observed == expected["results"], "Installed batch selection changed")
        call(*engine, "select", "--root", audio, "--index", index, "--role", "role_a",
             "--language", "ja", "--text", "うーん、どうしよう。", "--out", direct)
        require(read(direct)["candidates"][0]["path"] == "role_a/initial.wav", "Japanese text selection failed")
        waiver = fixture / "artifacts.json"
        call(*engine, "verify", audio / "role_a/clipped.wav", "--out", waiver, expected=3)
        require(read(waiver)["technical"]["state"] == "reject" and read(waiver)["gate"] == "reject", "Clipping unexpectedly passed")
        packed = fixture / "review.json"
        call(*engine, "review-packet", "--index", index, "--all", "--out", packed)
        plan = fixture / "plan.json"
        call(*engine, "astra-review", "--index", index, "--root", audio, "--out", plan)
        require(read(plan)["mode"] == "plan_only" and read(plan)["audio_sent"] == 0,
                "Astra planning must not send audio")
        require("OPENAI_API_KEY" in call(*engine, "astra-review", "--index", index, "--root", audio,
                 "--send-audio", "--out", fixture / "not-written.json", expected=2).stderr,
                "Cloud review without a key must fail before sending")
        require(not (fixture / "not-written.json").exists(), "A failed cloud review wrote a result")

    print(json.dumps({
        "version": importlib.metadata.version("voice-reference-router"),
        "platform": platform.system(), "architecture": platform.machine(),
        "python": platform.python_version(), "indexed_wavs": len(index_rows),
        "batch_requests": len(observed), "deterministic_batch": True,
        "unicode_path": True, "checks": help_runs,
        "optional_cloud_audio_sent": 0, "fixtures": "synthetic non-speech PCM",
    }, ensure_ascii=False))

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--install-wheel", type=Path)
    opts = parser.parse_args()
    if opts.install_wheel:
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
                        str(wheel_in(opts.install_wheel))], check=True)
    else:
        run()
