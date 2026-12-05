"""Scan a folder for leaked secrets before publishing it publicly.

Detects private keys, Google Drive folder IDs, GitHub/OpenAI/AWS tokens,
password-style assignments, email addresses, private IP addresses and personal
Windows user paths. Exit code 1 when anything is found so it can gate a
``git push``. The rules live in ``secret_rules.py`` and are shared with
``ai_bridge_coordinator.py`` so the scanner and the runtime never drift apart.

CLI:
    python scan_secrets.py [PATH]
    python scan_secrets.py --selftest
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from secret_rules import find_secrets as scan_text

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv"}
TEXT_EXTS = {
    ".md", ".txt", ".py", ".yaml", ".yml", ".json", ".toml", ".ini",
    ".cfg", ".sh", ".ps1", ".bat", ".js", ".ts", ".html", ".css", "",
}


def _publishable(root: Path):
    """Files git would publish (tracked + untracked-but-not-ignored).

    Ignored files such as a local ``config.yaml`` (whose Google Drive path
    contains the account email on macOS) are never pushed, so they are skipped.
    Falls back to every file when ``root`` is not inside a git work tree.
    """
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=str(root), capture_output=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return sorted(root.rglob("*"))
    return sorted(root / name for name in out.decode("utf-8").split("\0") if name)


def scan_dir(root: Path):
    findings = []
    for path in _publishable(root):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in TEXT_EXTS:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for label, value in scan_text(line):
                findings.append((path, lineno, label, value))
    return findings


def selftest() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        leak_address = "secret" + "@" + "example" + ".org"
        (root / "leak.md").write_text(f"contact: {leak_address}\n", encoding="utf-8")
        (root / "clean.md").write_text("no secrets here, just Thai text\n", encoding="utf-8")
        found = scan_dir(root)
        assert any(f[2] == "email" for f in found), found
        assert all(f[0].name == "leak.md" for f in found), found
    print("SCAN SELFTEST OK")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?", default=".")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest:
        selftest()
        return 0

    root = Path(args.path).resolve()
    findings = scan_dir(root)
    if not findings:
        print(f"OK: no secrets found in {root}")
        return 0
    for path, lineno, label, value in findings:
        print(f"{path}:{lineno}: {label}: {value}")
    print(f"FAIL: {len(findings)} potential secret(s) found")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
