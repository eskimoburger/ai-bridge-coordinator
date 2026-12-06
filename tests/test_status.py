"""Tests for the STATUS.md file the planner reads from Google Drive, and --status."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ai_bridge_coordinator as coord  # noqa: E402

PY = shlex.quote(sys.executable)
EMAIL = "someone" + "@" + "example" + ".com"


def _git_repo(tmp: Path, name: str = "project") -> Path:
    repo = tmp / name
    repo.mkdir()
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "bridge" + "@" + "example" + ".invalid"],
        ["config", "user.name", "bridge"],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
    return repo


def _finished(root: Path, name: str, status: str, project: Path | None = None, patch: str = "") -> None:
    """Leave the files a finished run leaves: done/<name>.<status>.md and outbox/<name>/."""
    (root / "done").mkdir(parents=True, exist_ok=True)
    (root / "done" / f"{name}.{status}.md").write_text("# task\n", encoding="utf-8")
    out = root / "outbox" / name
    out.mkdir(parents=True, exist_ok=True)
    result = {"task": f"{name}.md", "task_id": name, "status": status, "attempts": 1}
    if project is not None:
        result["project"] = str(project)
    (out / "result.json").write_text(json.dumps(result), encoding="utf-8")
    if patch:
        (out / "changes.patch").write_text(patch, encoding="utf-8")


PATCH = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"


def test_status_shows_project_queue_and_results(tmp_path):
    repo = _git_repo(tmp_path)
    root = tmp_path / "bridge"
    cfg = {"bridge_root": str(root), "project_repo": str(repo),
           "verify_command": "python -m pytest -q", "setup_command": "pip install -e .", "max_retries": 2}
    coord.ensure_tree(cfg)
    _finished(root, "fix-a", "done", repo, PATCH)
    _finished(root, "fix-b", "verify-failed", repo)
    (root / "inbox" / "later.md").write_text("# later\n", encoding="utf-8")
    (root / "auth-queue" / "login.md").write_text("# login\n", encoding="utf-8")

    assert coord.write_status(cfg, [])
    text = (root / "STATUS.md").read_text(encoding="utf-8")

    assert "- Project: project (current branch: main)" in text
    assert "`python -m pytest -q`" in text and "`pip install -e .`" in text
    assert "Retries after a failed verify: 2" in text
    assert "Auto-accept: off" in text
    assert "- Running: nothing" in text
    assert "- Queued in the inbox: later" in text
    assert "(auth-queue): login" in text
    assert "- fix-a: done;" in text and "- fix-b: verify-failed;" in text
    assert "app.py (+1 -1)" in text
    assert "Details: bridge/outbox/fix-a/ (changes.patch, result.json)" in text


def test_status_keeps_only_this_projects_results(tmp_path):
    repo = _git_repo(tmp_path)
    other = _git_repo(tmp_path, "other")
    root = tmp_path / "bridge"
    cfg = {"bridge_root": str(root), "project_repo": str(repo)}
    coord.ensure_tree(cfg)
    _finished(root, "mine", "done", repo)
    _finished(root, "theirs", "done", other)

    text = coord.status_text(cfg, [])
    assert "- mine: done" in text
    assert "theirs" not in text


def test_status_is_not_rewritten_when_only_the_time_changes(tmp_path):
    root = tmp_path / "bridge"
    cfg = {"bridge_root": str(root)}
    coord.ensure_tree(cfg)
    assert coord.write_status(cfg, [])
    path = root / "STATUS.md"
    old = path.read_text(encoding="utf-8")
    path.write_text(old.replace("Updated: ", "Updated: 1999-01-01 00:00 +0000 was "), encoding="utf-8")
    os.utime(path, (1, 1))

    assert not coord.write_status(cfg, [])
    assert path.stat().st_mtime == 1

    (root / "inbox" / "new.md").write_text("# new\n", encoding="utf-8")
    assert coord.write_status(cfg, [])
    assert "Queued in the inbox: new" in path.read_text(encoding="utf-8")


def test_status_never_shows_the_home_path_or_an_email(tmp_path):
    # Google Drive for Desktop folders carry the account email in their name
    root = tmp_path / "Library" / "CloudStorage" / f"GoogleDrive-{EMAIL}" / "My Drive" / "AI-Bridge"
    cfg = {"bridge_root": str(root), "verify_command": f"{Path.home()}/bin/check --to {EMAIL}"}
    coord.ensure_tree(cfg)
    _finished(root, "fix-a", "done", patch=PATCH)

    text = coord.status_text(cfg, [])
    assert EMAIL not in text
    assert str(Path.home()) not in text
    assert "Details: My Drive/AI-Bridge/outbox/fix-a/" in text


def test_status_tells_running_lanes_from_crashed_ones(tmp_path):
    root = tmp_path / "bridge"
    cfg = {"bridge_root": str(root)}
    coord.ensure_tree(cfg)
    for name in ("live", "crashed"):
        lane = root / "working" / name
        lane.mkdir(parents=True)
        (lane / "task.md").write_text("# t\n", encoding="utf-8")

    known = coord.status_text(cfg, [{"run_id": "live", "started": time.time()}])
    assert "- Running: live (started " in known
    assert "Left unfinished by an earlier crash (not retried): crashed" in known

    unknown = coord.status_text(cfg)  # the CLI cannot tell the two apart
    assert "- Running, or left by a crash: crashed (started" in unknown
    assert "live (started" in unknown


def test_running_lane_is_not_listed_as_waiting_for_review(tmp_path):
    repo = _git_repo(tmp_path)
    root = tmp_path / "bridge"
    cfg = {"bridge_root": str(root), "project_repo": str(repo)}
    coord.ensure_tree(cfg)
    work = root / "working"
    for name in ("busy", "finished"):
        lane = work / name
        lane.mkdir(parents=True)
        (lane / "task.md").write_text("# t\n", encoding="utf-8")
        coord.create_worktree(cfg, repo, name, lane / "repo")
    (work / "finished" / "result.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")

    text = coord.status_text(cfg, [{"run_id": "busy", "started": time.time()}])
    assert "(--accept / --reject): bridge/finished (done)" in text
    assert "bridge/busy" not in text
    assert "- Running: busy (started " in text


def test_status_file_can_be_turned_off(tmp_path):
    root = tmp_path / "bridge"
    cfg = {"bridge_root": str(root), "status_file": False}
    coord.ensure_tree(cfg)
    assert not coord.write_status(cfg, [])
    assert not (root / "STATUS.md").exists()


def test_scan_writes_status_with_the_finished_task(tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text(
        "import pathlib, sys\n"
        "out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)\n"
        "(out / 'note.md').write_text('ok', encoding='utf-8')\n",
        encoding="utf-8",
    )
    root = tmp_path / "bridge"
    cfg = {"bridge_root": str(root), "worker_command": f"{PY} {shlex.quote(str(worker))} {{outbox_dir}}",
           "max_parallel": 1, "max_lanes": 1, "round_minutes": 1}
    (root / "inbox").mkdir(parents=True)
    (root / "inbox" / "write-note.md").write_text("# Write a note\n", encoding="utf-8")

    coord.scan_once(cfg, quiet=True)

    text = (root / "STATUS.md").read_text(encoding="utf-8")
    assert "- write-note: done;" in text
    assert "- Running: nothing" in text


def test_drive_sync_problem_only_for_google_drive_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(coord.sys, "platform", "darwin")
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr(coord.subprocess, "run", fake_run)
    assert coord.drive_sync_problem({"bridge_root": str(tmp_path / "AI-Bridge")}) is None
    assert calls == []

    drive = tmp_path / "Library" / "CloudStorage" / "GoogleDrive-x" / "My Drive" / "AI-Bridge"
    assert "Google Drive app is not running" in coord.drive_sync_problem({"bridge_root": str(drive)})
    assert calls == [["pgrep", "-x", "Google Drive"]]


def _fake_drive(monkeypatch, running_after_open: bool):
    """Drive app is down; ``open`` brings it back only when running_after_open."""
    state = {"up": False, "opens": [], "sent": []}
    monkeypatch.setattr(coord, "drive_sync_problem",
                        lambda cfg: None if state["up"] else "the Google Drive app is not running")

    def fake_run(args, **kwargs):
        state["opens"].append(args)
        state["up"] = running_after_open
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(coord.subprocess, "run", fake_run)
    monkeypatch.setattr(coord.time, "sleep", lambda s: None)
    monkeypatch.setattr(coord, "DRIVE_START_SECONDS", 0.05)
    monkeypatch.setattr(coord, "_send_all", lambda cfg, ch, title, msg: state["sent"].append(msg) or 1)
    return state


def test_watch_drive_reopens_a_stopped_app_quietly(monkeypatch, capsys):
    fake = _fake_drive(monkeypatch, running_after_open=True)
    drive: dict = {}
    coord.watch_drive({}, drive, now=1000)
    assert fake["opens"] == [["open", "-g", "-a", "Google Drive"]]
    assert fake["sent"] == [] and drive.get("problem") is None
    assert "reopened it" in capsys.readouterr().err

    fake["up"] = False  # stops again later: it is reopened again, no cooldown after a success
    coord.watch_drive({}, drive, now=1030)
    assert len(fake["opens"]) == 2 and fake["sent"] == []


def test_watch_drive_tells_the_user_once_when_it_cannot_reopen(monkeypatch):
    fake = _fake_drive(monkeypatch, running_after_open=False)
    drive: dict = {}
    coord.watch_drive({}, drive, now=1000)
    assert len(fake["opens"]) == 1
    assert len(fake["sent"]) == 1 and "ลองเปิดให้แล้วแต่ไม่ขึ้น" in fake["sent"][0]

    coord.watch_drive({}, drive, now=1010)  # throttled: not even checked
    coord.watch_drive({}, drive, now=1100)  # checked, but too soon to try again, and no repeat notice
    assert len(fake["opens"]) == 1 and len(fake["sent"]) == 1
    coord.watch_drive({}, drive, now=1000 + coord.DRIVE_REOPEN_SECONDS)
    assert len(fake["opens"]) == 2 and len(fake["sent"]) == 1

    fake["up"] = True  # the user opened it
    coord.watch_drive({}, drive, now=5000)
    assert drive["problem"] is None


def test_watch_drive_can_leave_the_app_alone(monkeypatch):
    fake = _fake_drive(monkeypatch, running_after_open=True)
    coord.watch_drive({"drive_auto_open": "false"}, {}, now=1000)
    assert fake["opens"] == []
    assert len(fake["sent"]) == 1 and "ลองเปิด" not in fake["sent"][0]


def test_a_cloud_placeholder_the_bridge_cannot_read_is_reported_once(tmp_path, monkeypatch, capsys):
    cfg = {"bridge_root": str(tmp_path / "bridge")}
    coord.ensure_tree(cfg)
    task = Path(cfg["bridge_root"]) / "inbox" / "fix-it.md"
    task.write_text("# Fix it\n\n## Relevant files\n- app.py\n", encoding="utf-8")
    real_read = Path.read_text

    def read_text(self, *args, **kwargs):
        if self.name == "fix-it.md":
            raise PermissionError(1, "Operation not permitted")
        return real_read(self, *args, **kwargs)

    sent = []
    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(coord, "_dataless", lambda path: path.name == "fix-it.md")
    monkeypatch.setattr(coord, "_send_all", lambda cfg, ch, title, msg: sent.append(msg) or 1)
    monkeypatch.setattr(coord, "_UNREADABLE", set())

    assert coord.intake(cfg, [], []) == []
    assert coord.intake(cfg, [], []) == []
    assert task.exists()  # left in the inbox for when it can be read
    assert len(sent) == 1 and "Available offline" in sent[0]
    assert capsys.readouterr().err.count("Available offline") == 1
    assert "- Queued in the inbox: fix-it (stuck: Google Drive could not download it" in coord.status_text(cfg, [])

    monkeypatch.setattr(Path, "read_text", real_read)  # downloaded now
    monkeypatch.setattr(coord, "_dataless", lambda path: False)
    assert coord.intake(cfg, [], []) == [task]
    assert "fix-it.md" not in coord._UNREADABLE


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_the_bridge_asks_macos_to_download_cloud_placeholders():
    # launchd jobs start with dataless-file materialization off (reads fail with EDEADLK)
    code = ("import ctypes, sys; sys.path.insert(0, 'scripts'); import ai_bridge_coordinator as c; "
            "libc = ctypes.CDLL(None); assert c.allow_cloud_downloads(); print(libc.getiopolicy_np(3, 0))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=Path(__file__).resolve().parents[1], timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "2"  # IOPOL_MATERIALIZE_DATALESS_FILES_ON


def test_agy_skills_that_link_into_protected_folders_are_found(tmp_path):
    home = tmp_path / "home"
    skills = home / ".gemini" / "config" / "skills"
    skills.mkdir(parents=True)
    for d in ("Desktop/proj/svg", ".agents/skills/ok", "Library/CloudStorage/drive/x"):
        (home / d).mkdir(parents=True)
    (skills / "svg").symlink_to(home / "Desktop/proj/svg")
    (skills / "ok").symlink_to("../../../.agents/skills/ok")
    (skills / "drive").symlink_to(home / "Library/CloudStorage/drive/x")
    (skills / "plain").mkdir()
    found = coord.protected_skill_links(skills, home)
    assert [name for name, _ in found] == ["drive", "svg"]
