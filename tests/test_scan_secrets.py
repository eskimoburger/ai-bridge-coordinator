import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import scan_secrets  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]


def _email():
    return "user" + "@" + "example" + ".com"


def _drive_id():
    return "1" + "A" * 32


def _github_token():
    return "ghp_" + "a" * 30


def test_detects_email():
    hits = scan_secrets.scan_text(f"mail me at {_email()}")
    assert any(label == "email" for label, _ in hits)


def test_detects_google_drive_folder_id():
    hits = scan_secrets.scan_text(_drive_id())
    assert any(label == "google_drive_folder_id" for label, _ in hits)


def test_detects_github_token():
    hits = scan_secrets.scan_text(_github_token())
    assert any(label == "github_token" for label, _ in hits)


def test_detects_windows_user_path():
    path = "C:" + "\\" + "Users" + "\\" + "somebody" + "\\" + "notes.md"
    hits = scan_secrets.scan_text(path)
    assert any(label == "windows_user_path" for label, _ in hits)


def test_clean_text_has_no_hits():
    assert scan_secrets.scan_text("สรุปงาน: เขียน README ภาษาไทย 100%") == []


def test_repository_is_clean():
    findings = scan_secrets.scan_dir(REPO_ROOT)
    assert findings == [], findings


def test_git_ignored_files_are_skipped(tmp_path):
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text("config.yaml\n", encoding="utf-8")
    leak = "user" + "@" + "example" + ".org"
    (tmp_path / "config.yaml").write_text(f"bridge_root: /Drive-{leak}/AI-Bridge\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("clean\n", encoding="utf-8")
    assert scan_secrets.scan_dir(tmp_path) == []
    (tmp_path / "notes.md").write_text(f"mail {leak}\n", encoding="utf-8")
    assert [f[0].name for f in scan_secrets.scan_dir(tmp_path)] == ["notes.md"]
