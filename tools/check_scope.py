"""Check staged source and distributions for accidental private or binary material.

The allowlist is intentional. A new file class requires reviewing and editing it.
This is a packaging aid, not a substitute for source/rights review.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SMALL = 512 * 1024
FILES = {
    ".gitignore", "README.md", "README.en.md", "RELEASE.md", "docs/integration.md", "docs/routing.svg",
    "pyproject.toml", "LICENSE", "NOTICE", "MANIFEST.in",
    ".github/workflows/checks.yml", "tools/check_cli.py", "tools/check_scope.py",
    "examples/make_demo.py", "examples/expected-summary.json",
    "examples/synthetic-audio-eval/astra-predictions.json",
    "examples/synthetic-audio-eval/scored.json",
    "examples/synthetic-audio-eval/truth.json",
}
MODULE = r"[a-z_][a-z0-9_]*\.py"
PRIVATE_MARKERS = (
    r"/Users/[\w.-]+/", r"/home/[\w.-]+/", r"/workspace/scratch/",
    r"\blibfile[_-][A-Za-z0-9_-]{12,}", r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----", r"\bgh[pousr]_[A-Za-z0-9]{20,}",
    r"(?i:\b(?:So|Lu|Riso|Ama)na\b)|(?i:\bsor[a]\b)|(?i:\baman[e]\b)",
)

def source_ok(name):
    return name in FILES or re.fullmatch(
        rf"(?:src/voice_reference_router/{MODULE}|tests/test_{MODULE})", name)

def local_ok(name):
    return source_ok(name) or name == "PKG-INFO" or name == "setup.cfg" or re.fullmatch(
        r"src/voice_reference_router\.egg-info/(?:PKG-INFO|SOURCES\.txt|dependency_links\.txt|entry_points\.txt|requires\.txt|top_level\.txt)", name)

def wheel_ok(name):
    return re.fullmatch(
        rf"(?:voice_reference_router/{MODULE}|voice_reference_router-[0-9][A-Za-z0-9.]*\.dist-info/(?:METADATA|RECORD|WHEEL|entry_points\.txt|top_level\.txt|licenses/(?:LICENSE|NOTICE)|LICENSE|NOTICE))", name)

def name_safe(name):
    p = PurePosixPath(name)
    if not name or "\\" in name or "\0" in name or p.is_absolute() or str(p) != name or ".." in p.parts:
        raise ValueError(f"Unexpected path: {name!r}")
    return p

def check(name, blob, allowed):
    name_safe(name)
    if not allowed(name) or len(blob) > SMALL:
        raise ValueError(f"Unexpected file or size: {name}")
    text = blob.decode("utf-8")
    if "\0" in text:
        raise ValueError(f"Binary data in {name}")
    # This source file is the list of literal markers, not project material.
    if name == "tools/check_scope.py":
        return
    if name in {"src/voice_reference_router/_protected.py", "voice_reference_router/_protected.py"}:
        import ast
        tree = ast.parse(text)
        names = set()
        for st in tree.body:
            if isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str):
                continue
            if (not isinstance(st, ast.AnnAssign) or not isinstance(st.target, ast.Name)
                    or not isinstance(st.value, ast.Dict) or st.value.keys):
                raise ValueError("Only empty default recording lists may ship")
            names.add(st.target.id)
        if names != {"BLOCKED", "TRIMMED"}:
            raise ValueError("Missing recording lists")
    if re.search(r"(?<![a-fA-F0-9])[0-9a-fA-F]{64}(?![a-fA-F0-9])", text):
        raise ValueError(f"Check literal digest before shipping {name}")
    if any(re.search(rule, text) for rule in PRIVATE_MARKERS):
        raise ValueError(f"Private marker in {name}; do not include it in packaging")

def source(tracked):
    if tracked:
        raw = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
        names = [x.decode("utf-8") for x in raw.split(b"\0") if x]
    else:
        names = [p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*") if not p.is_dir()]
    if not names:
        raise ValueError("No files to check")
    for name in names:
        p = ROOT / name_safe(name)
        if p.is_symlink():
            raise ValueError(f"Symlink not allowed: {name}")
        check(name, p.read_bytes(), source_ok)
    return len(names)

def distributions(directory):
    results = {}
    for p in sorted(directory.glob("*")):
        if p.suffix == ".whl":
            with zipfile.ZipFile(p) as arc:
                for i in arc.infolist():
                    if i.is_dir():
                        continue
                    if i.file_size > SMALL or stat.S_ISLNK(i.external_attr >> 16):
                        raise ValueError(f"Unexpected wheel member: {i.filename}")
                    check(i.filename, arc.read(i), wheel_ok)
        elif p.name.endswith(".tar.gz"):
            with tarfile.open(p, "r:gz") as arc:
                for i in arc:
                    file = name_safe(i.name)
                    if i.isdir():
                        continue
                    if not i.isfile() or i.size > SMALL or len(file.parts) < 2:
                        raise ValueError(f"Unexpected sdist member: {i.name}")
                    with arc.extractfile(i) as f:
                        check("/".join(file.parts[1:]), f.read(), local_ok)
        elif p.name == "SHA256SUMS.txt":
            continue
        else:
            raise ValueError(f"Unexpected distribution: {p.name}")
        results[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
    if len(results) != 2 or sum(n.endswith(".whl") for n in results) != 1:
        raise ValueError("Require both wheel and sdist")
    sums = "".join(f"{digest}  {name}\n" for name, digest in sorted(results.items()))
    dest = directory / "SHA256SUMS.txt"
    if dest.exists() and dest.read_text(encoding="ascii") != sums:
        raise ValueError("Previously saved distribution digests differ")
    if not dest.exists():
        with dest.open("x", encoding="ascii", newline="\n") as f:
            f.write(sums)
    print(sums, end="")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--tracked", action="store_true")
    group.add_argument("--distributions", type=Path)
    args = parser.parse_args()
    if args.distributions is None:
        print(f"{source(args.tracked)} source files checked")
    else:
        distributions(args.distributions)
