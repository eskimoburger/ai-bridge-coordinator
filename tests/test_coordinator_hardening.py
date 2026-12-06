"""Tests for lane isolation, worktrees, the verify gate and timeout kills."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ai_bridge_coordinator as coord  # noqa: E402

PY = shlex.quote(sys.executable)
POSIX = os.name != "nt"


def _cfg(tmp: Path, worker_command: str, **extra) -> dict:
    cfg = {
        "bridge_root": str(tmp / "bridge"),
        "worker_command": worker_command,
        "max_parallel": 2,
        "max_lanes": 2,
        "round_minutes": 1,
        "max_wall_minutes": 2,
    }
    cfg.update(extra)
    return cfg


def _inbox(cfg: dict) -> Path:
    inbox = Path(cfg["bridge_root"]) / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    return inbox


def _script(tmp: Path, name: str, body: str) -> str:
    path = tmp / name
    path.write_text(body, encoding="utf-8")
    return f"{PY} {shlex.quote(str(path))}"


def _git_repo(tmp: Path) -> Path:
    repo = tmp / "project"
    repo.mkdir()
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "user.email", "bridge" + "@" + "example" + ".invalid"],
        ["config", "user.name", "bridge"],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (repo / "test_app.py").write_text(
        "from app import add\n\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
    return repo


# ------------------------------------------------------------------ config parsing

def test_load_config_keeps_hash_inside_values(tmp_path):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "model: provider/model#high   # inline comment\n"
        "worker_command: \"run --tag '#1' {task_file}\"  # another\n"
        "max_parallel: 3 # lanes\n",
        encoding="utf-8",
    )
    cfg = coord.load_config(cfg_file)
    assert cfg["model"] == "provider/model#high"
    assert cfg["worker_command"] == "run --tag '#1' {task_file}"
    assert cfg["max_parallel"] == 3


# ------------------------------------------------------------------ lanes

@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_macos_ram_detection_is_nonzero():
    assert coord.available_ram_mb() > 0


def test_max_lanes_caps_scaling():
    lanes, _ = coord.effective_parallel({"max_parallel": 1, "max_lanes": 1, "ram_per_lane_mb": 64})
    assert lanes == 1


# ------------------------------------------------------------------ safety

def test_filename_cannot_inject_shell(tmp_path):
    worker = _script(
        tmp_path, "w.py",
        "import pathlib, sys\n"
        "pathlib.Path(sys.argv[2], 'ok.txt').write_text('ok')\n",
    )
    cfg = _cfg(tmp_path, worker + " {task_file} {outbox_dir}")
    evil = _inbox(cfg) / "x$(touch pwned)`touch pwned2`.md"
    evil.write_text("งานธรรมดา", encoding="utf-8")

    summary = coord.scan_once(cfg)

    assert not list(tmp_path.rglob("pwned*"))
    assert [r["status"] for r in summary["runs"]] == ["done"], summary


def test_rerun_with_same_name_needs_fresh_evidence(tmp_path):
    flag = tmp_path / "write-evidence"
    worker = _script(
        tmp_path, "w.py",
        "import pathlib, sys\n"
        f"if pathlib.Path({str(flag)!r}).exists():\n"
        "    pathlib.Path(sys.argv[1], 'out.txt').write_text('fresh')\n",
    )
    cfg = _cfg(tmp_path, worker + " {outbox_dir}")
    inbox = _inbox(cfg)

    flag.write_text("1")
    (inbox / "same.md").write_text("รอบแรก", encoding="utf-8")
    first = coord.scan_once(cfg)
    assert [r["status"] for r in first["runs"]] == ["done"]

    flag.unlink()
    (inbox / "same.md").write_text("รอบสอง", encoding="utf-8")
    second = coord.scan_once(cfg)
    assert [r["status"] for r in second["runs"]] == ["no-evidence"], second
    assert second["runs"][0]["task_id"] == "same-1"


@pytest.mark.skipif(not POSIX, reason="process-group kill is POSIX here")
def test_timeout_kills_child_processes(tmp_path):
    pid_file = tmp_path / "child.pid"
    cmd = f"sleep 60 & echo $! > {shlex.quote(str(pid_file))}; wait"
    cfg = _cfg(tmp_path, cmd, round_seconds=1)
    (_inbox(cfg) / "slow.md").write_text("งานช้า", encoding="utf-8")

    summary = coord.scan_once(cfg)

    assert [r["status"] for r in summary["runs"]] == ["timeout"], summary
    child = int(pid_file.read_text().strip())
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)


def test_worker_stdin_is_closed(tmp_path):
    worker = _script(
        tmp_path, "w.py",
        "import pathlib, sys\n"
        "data = sys.stdin.read()\n"
        "pathlib.Path(sys.argv[1], 'stdin.txt').write_text(repr(data))\n",
    )
    cfg = _cfg(tmp_path, worker + " {outbox_dir}", round_seconds=10)
    (_inbox(cfg) / "t.md").write_text("งาน", encoding="utf-8")
    summary = coord.scan_once(cfg)
    assert [r["status"] for r in summary["runs"]] == ["done"], summary


def test_unsettled_file_waits(tmp_path):
    cfg = _cfg(tmp_path, "true", min_age_seconds=3600)
    (_inbox(cfg) / "syncing.md").write_text("ยังซิงก์ไม่เสร็จ", encoding="utf-8")
    summary = coord.scan_once(cfg)
    assert summary["runs"] == [] and summary["deferred"] == ["syncing.md"]


def test_marker_mode_only_parks_explicit_tasks(tmp_path):
    worker = _script(tmp_path, "w.py", "import pathlib, sys\npathlib.Path(sys.argv[1], 'a').write_text('x')\n")
    cfg = _cfg(tmp_path, worker + " {outbox_dir}", human_auth="marker")
    inbox = _inbox(cfg)
    (inbox / "feature.md").write_text("เพิ่มหน้า reset password ในระบบ login", encoding="utf-8")
    (inbox / "needs-human.md").write_text("HUMAN_AUTH_ONLY: ต้องล็อกอินเว็บธนาคาร", encoding="utf-8")
    summary = coord.scan_once(cfg)
    assert summary["accepted"] == ["feature.md"], summary
    assert [a["task"] for a in summary["auth_required"]] == ["needs-human.md"]


def test_new_tasks_are_picked_up_while_lanes_run(tmp_path):
    worker = _script(
        tmp_path, "w.py",
        "import pathlib, sys, time\n"
        "task = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
        "if 'first' in task:\n"
        "    pathlib.Path(sys.argv[3], 'late.md').write_text('late task', encoding='utf-8')\n"
        "pathlib.Path(sys.argv[2], 'out.txt').write_text('ok')\n",
    )
    cfg = _cfg(tmp_path, worker + " {task_file} {outbox_dir} " + shlex.quote(str(tmp_path / "bridge" / "inbox")))
    (_inbox(cfg) / "first.md").write_text("first", encoding="utf-8")
    summary = coord.scan_once(cfg)
    assert summary["accepted"] == ["first.md", "late.md"], summary


# ------------------------------------------------------------------ git worktree + verify

def _fixer(tmp: Path, fix: bool) -> str:
    body = "import pathlib\n"
    if fix:
        body += "pathlib.Path('app.py').write_text('def add(a, b):\\n    return a + b\\n')\n"
        body += "pathlib.Path('NOTES.md').write_text('fixed add')\n"
        body += "pathlib.Path('__pycache__').mkdir(exist_ok=True)\n"
        body += "pathlib.Path('__pycache__', 'app.cpython-39.pyc').write_bytes(b'junk')\n"
    else:
        body += "pathlib.Path('NOTES.md').write_text('looked but did not fix')\n"
    return _script(tmp, "fixer.py", body)


def test_worktree_and_verify_gate_pass(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(
        tmp_path, _fixer(tmp_path, fix=True),
        project_repo=str(repo),
        verify_command=f"{PY} -m pytest -q -p no:cacheprovider",
    )
    (_inbox(cfg) / "fix-add.md").write_text("แก้ฟังก์ชัน add ให้เทสต์ผ่าน", encoding="utf-8")

    summary = coord.scan_once(cfg)
    run = summary["runs"][0]

    assert run["status"] == "done", run
    assert run["branch"] == "bridge/fix-add"
    assert run["git"]["changed"] is True
    assert "changes.patch" in run["evidence"]
    patch = (Path(run["outbox"]) / "changes.patch").read_text(encoding="utf-8")
    assert "return a + b" in patch and "NOTES.md" in patch
    assert "__pycache__" not in patch
    # main checkout untouched, branch kept for review
    assert "a - b" in (repo / "app.py").read_text(encoding="utf-8")
    branches = subprocess.run(["git", "branch", "--list", "bridge/*"], cwd=repo,
                              capture_output=True, text=True).stdout
    assert "bridge/fix-add" in branches


def test_verify_gate_blocks_unfixed_work(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(
        tmp_path, _fixer(tmp_path, fix=False),
        project_repo=str(repo),
        verify_command=f"{PY} -m pytest -q -p no:cacheprovider",
    )
    inbox = _inbox(cfg)
    (inbox / "a.md").write_text("งาน A", encoding="utf-8")
    (inbox / "b.md").write_text("งาน B", encoding="utf-8")

    summary = coord.scan_once(cfg)

    assert sorted(r["status"] for r in summary["runs"]) == ["verify-failed", "verify-failed"]
    assert {r["branch"] for r in summary["runs"]} == {"bridge/a", "bridge/b"}
    done = Path(cfg["bridge_root"]) / "done"
    assert (done / "a.verify-failed.md").exists()


def test_no_changes_in_worktree_is_no_evidence(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, "true", project_repo=str(repo))
    (_inbox(cfg) / "noop.md").write_text("ไม่ทำอะไร", encoding="utf-8")
    summary = coord.scan_once(cfg)
    assert summary["runs"][0]["status"] == "no-evidence", summary


# ------------------------------------------------------------------ interrupt / crash recovery

@pytest.mark.skipif(not POSIX, reason="signals are POSIX here")
@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM"])
def test_signal_stops_coordinator_and_kills_lanes(tmp_path, sig):
    import signal

    pid_file = tmp_path / "child.pid"
    bridge = tmp_path / "bridge"
    (bridge / "inbox").mkdir(parents=True)
    (bridge / "inbox" / "long.md").write_text("งานยาว", encoding="utf-8")
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        f"bridge_root: {bridge}\n"
        f"worker_command: sleep 120 & echo $! > {shlex.quote(str(pid_file))}; wait\n"
        "round_minutes: 5\nmax_parallel: 1\nmax_lanes: 1\n",
        encoding="utf-8",
    )
    script = Path(coord.__file__)
    proc = subprocess.Popen([sys.executable, str(script), "--once", "--config", str(cfg_file)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.time() + 15
    while not pid_file.exists() or not pid_file.read_text().strip():
        assert time.time() < deadline, "worker never started"
        time.sleep(0.1)
    child = int(pid_file.read_text().strip())

    started = time.time()
    proc.send_signal(getattr(signal, sig))
    proc.communicate(timeout=20)

    assert time.time() - started < 15
    assert proc.returncode == 130
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)
    result = json.loads((bridge / "working" / "long" / "result.json").read_text(encoding="utf-8"))
    assert result["status"] == "interrupted"
    assert (bridge / "done" / "long.interrupted.md").exists()


def test_stale_lane_is_reported_not_rerun(tmp_path):
    cfg = _cfg(tmp_path, "true")
    lane = Path(cfg["bridge_root"]) / "working" / "crashed"
    lane.mkdir(parents=True)
    (lane / "task.md").write_text("ค้างจากเครื่องดับ", encoding="utf-8")
    summary = coord.scan_once(cfg)
    assert summary["stale"] == ["crashed"] and summary["runs"] == []


def test_absolute_working_dir_lives_outside_bridge_root(tmp_path):
    outside = tmp_path / "local-work"
    worker = _script(tmp_path, "w.py", "import pathlib, sys\npathlib.Path(sys.argv[1], 'a').write_text('x')\n")
    cfg = _cfg(tmp_path, worker + " {outbox_dir}", working_dir=str(outside))
    (_inbox(cfg) / "t.md").write_text("งาน", encoding="utf-8")
    summary = coord.scan_once(cfg)
    assert summary["runs"][0]["status"] == "done"
    assert (outside / "t" / "result.json").exists()


# ------------------------------------------------------------------ extra inbox (Gemini web exports)

def test_extra_inbox_imports_prefixed_files(tmp_path):
    root = tmp_path / "MyDrive"
    root.mkdir()
    (root / "bridge-fix-add.md").write_text("แก้ add", encoding="utf-8")
    (root / "notes.md").write_text("ไม่ใช่ใบงาน", encoding="utf-8")
    (root / "bridge-report.docx").write_text("x", encoding="utf-8")
    worker = _script(tmp_path, "w.py", "import pathlib, sys\npathlib.Path(sys.argv[1], 'a').write_text('x')\n")
    cfg = _cfg(tmp_path, worker + " {outbox_dir}", extra_inbox=str(root))

    summary = coord.scan_once(cfg)

    assert summary["accepted"] == ["fix-add.md"], summary
    assert not (root / "bridge-fix-add.md").exists()
    assert (root / "notes.md").exists() and (root / "bridge-report.docx").exists()


def test_extra_inbox_waits_for_settled_files(tmp_path):
    root = tmp_path / "MyDrive"
    root.mkdir()
    (root / "bridge-new.md").write_text("เพิ่งเซฟ", encoding="utf-8")
    cfg = _cfg(tmp_path, "true", extra_inbox=str(root), min_age_seconds=3600)
    summary = coord.scan_once(cfg)
    assert summary["runs"] == [] and (root / "bridge-new.md").exists()


def test_extra_inbox_accepts_several_folders(tmp_path):
    drive = tmp_path / "My Drive"
    downloads = tmp_path / "Downloads" / "ai-bridge"
    drive.mkdir()
    downloads.mkdir(parents=True)
    (drive / "bridge-from-drive.md").write_text("a", encoding="utf-8")
    (downloads / "bridge-from-chrome.md").write_text("b", encoding="utf-8")
    cfg = _cfg(tmp_path, "true", extra_inbox=f"{drive} | {downloads} | {tmp_path / 'missing'}")

    imported = coord.import_extra_inbox(cfg)

    assert sorted(imported) == ["from-chrome.md", "from-drive.md"], imported
    assert not any(drive.iterdir()) and not any(downloads.iterdir())


def test_bridge_json_is_not_rewritten_when_unchanged(tmp_path):
    cfg = _cfg(tmp_path, "true")
    coord.ensure_bridge_link(cfg)
    manifest = tmp_path / "bridge" / "bridge.json"
    os.utime(manifest, (1, 1))  # pretend it was written long ago
    coord.ensure_bridge_link(cfg)
    assert manifest.stat().st_mtime == 1, "unchanged bridge.json must not be rewritten (Drive re-uploads it)"


# ------------------------------------------------------------------ review: commit on done, accept / reject

def _git_out(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True).stdout


def _done_task(tmp_path, name="fix-add"):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, _fixer(tmp_path, fix=True), project_repo=str(repo),
               working_dir=str(tmp_path / "work"),
               verify_command=f"{PY} -m pytest -q -p no:cacheprovider")
    (_inbox(cfg) / f"{name}.md").write_text("# Fix add\n\nแก้ add ให้ถูก", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    return repo, cfg, run


def test_done_task_is_committed_on_its_branch(tmp_path):
    repo, _cfg_, run = _done_task(tmp_path)
    assert run["status"] == "done" and run["git"]["commit"]
    log = _git_out(repo, "log", "--format=%s", "-1", "bridge/fix-add")
    assert log.strip() == "bridge(fix-add): Fix add"
    shown = _git_out(repo, "show", "bridge/fix-add:app.py")
    assert "a + b" in shown
    assert "__pycache__" not in _git_out(repo, "show", "--stat", "bridge/fix-add")


def test_verify_failed_task_is_not_committed(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, _fixer(tmp_path, fix=False), project_repo=str(repo),
               verify_command=f"{PY} -m pytest -q -p no:cacheprovider")
    (_inbox(cfg) / "a.md").write_text("งาน A", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "verify-failed" and "commit" not in run["git"]
    assert _git_out(repo, "rev-list", "--count", "main..bridge/a").strip() == "0"


def test_accept_merges_and_cleans_up(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    assert [r["branch"] for r in coord.pending_tasks(cfg)] == ["bridge/fix-add"]

    msg = coord.accept_task(cfg, "fix-add")

    assert "merged bridge/fix-add" in msg
    assert "a + b" in (repo / "app.py").read_text(encoding="utf-8")
    assert "bridge/fix-add" not in _git_out(repo, "branch", "--list", "bridge/*")
    assert not (tmp_path / "work" / "fix-add").exists()
    assert coord.pending_tasks(cfg) == []


def test_accept_commits_legacy_uncommitted_worktree(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    # simulate a task finished before commit_on_done existed: undo the commit, keep the files
    tree = tmp_path / "work" / "fix-add" / "repo"
    subprocess.run(["git", "reset", "-q", "--soft", "HEAD~1"], cwd=tree, check=True)
    subprocess.run(["git", "reset", "-q"], cwd=tree, check=True)
    assert coord.pending_tasks(cfg)[0]["uncommitted"] is True

    coord.accept_task(cfg, "fix-add")

    assert "a + b" in (repo / "app.py").read_text(encoding="utf-8")


def test_accept_conflict_aborts_and_keeps_branch(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    (repo / "app.py").write_text("def add(a, b):\n    return b + a  # changed on main\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-qam", "main change"], cwd=repo, check=True)

    with pytest.raises(RuntimeError, match="conflicts"):
        coord.accept_task(cfg, "fix-add")

    assert "changed on main" in (repo / "app.py").read_text(encoding="utf-8")
    assert _git_out(repo, "status", "--porcelain").strip() == ""
    assert "bridge/fix-add" in _git_out(repo, "branch", "--list", "bridge/*")


def test_accept_refuses_dirty_main_checkout(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    (repo / "app.py").write_text("# local edit\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="uncommitted"):
        coord.accept_task(cfg, "fix-add")
    assert "bridge/fix-add" in _git_out(repo, "branch", "--list", "bridge/*")


def test_reject_removes_branch_and_worktree(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    coord.reject_task(cfg, "fix-add")
    assert "a - b" in (repo / "app.py").read_text(encoding="utf-8")
    assert "bridge/fix-add" not in _git_out(repo, "branch", "--list", "bridge/*")
    assert not (tmp_path / "work" / "fix-add").exists()
    with pytest.raises(RuntimeError, match="no branch"):
        coord.reject_task(cfg, "fix-add")


def test_accept_refuses_task_that_did_not_pass(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, _fixer(tmp_path, fix=False), project_repo=str(repo),
               working_dir=str(tmp_path / "work"),
               verify_command=f"{PY} -m pytest -q -p no:cacheprovider")
    (_inbox(cfg) / "broken.md").write_text("งานที่เทสต์ไม่ผ่าน", encoding="utf-8")
    assert coord.scan_once(cfg)["runs"][0]["status"] == "verify-failed"

    with pytest.raises(RuntimeError, match="verify-failed"):
        coord.accept_task(cfg, "broken")
    assert _git_out(repo, "log", "--oneline").count("\n") == 1  # main untouched

    coord.accept_task(cfg, "broken", force=True)  # explicit override still possible
    assert (repo / "NOTES.md").exists()


# ------------------------------------------------------------------ notifications

def test_notify_messages_cover_runs_rejections_and_auth():
    summary = {
        "runs": [{"task_id": "fix-add", "status": "done", "branch": "bridge/fix-add"},
                 {"task_id": "broken", "status": "verify-failed", "branch": "bridge/broken"}],
        "rejected": [{"task": "danger.md", "reasons": ["rm_force"]}],
        "auth_required": [{"task": "login.md", "reason": "human_auth_only"}],
    }
    msgs = coord.notify_messages(summary)
    assert ("AI-Bridge: fix-add", "เสร็จ เทสต์ผ่าน ✓ — ตรวจรับ: --accept fix-add") in msgs
    assert any(t == "AI-Bridge: broken" and "ไม่ผ่าน" in m for t, m in msgs)
    assert any(t == "AI-Bridge: danger" for t, _ in msgs)
    assert any(t == "AI-Bridge: login" and "auth-queue" in m for t, m in msgs)
    assert coord.notify_messages({"runs": [], "rejected": [], "auth_required": []}) == []


def test_notify_is_off_by_default_and_never_raises(monkeypatch):
    calls = []
    monkeypatch.setattr(coord, "_send_mac", lambda t, m: calls.append((t, m)))
    summary = {"runs": [{"task_id": "x", "status": "done"}]}
    assert coord.notify({}, summary) == 0 and calls == []

    def boom(t, m):
        raise OSError("no notification center")
    monkeypatch.setattr(coord, "_send_mac", boom)
    monkeypatch.setattr(coord.sys, "platform", "darwin")
    assert coord.notify({"notify_channel": "mac"}, summary) == 0  # failure swallowed


def test_notify_webhook_posts_utf8(tmp_path):
    import http.server
    import threading
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got["title"] = self.headers["Title"]
            got["body"] = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    cfg = {"notify_channel": "webhook", "notify_webhook": f"http://127.0.0.1:{srv.server_port}/t"}
    sent = coord.notify(cfg, {"runs": [{"task_id": "แก้บั๊ก", "status": "done"}]})
    srv.server_close()
    assert sent == 1
    assert got["body"].startswith("เสร็จ")
    assert got["title"].startswith("=?UTF-8?B?")  # Thai title RFC 2047 encoded


# --------------------------------------------------------------------------- inner retry loop

def _learner(tmp: Path) -> str:
    """Worker that only fixes add() once its task file carries the failing test output."""
    body = (
        "import pathlib, sys\n"
        "task = pathlib.Path(sys.argv[1]).read_text(encoding='utf-8')\n"
        "pathlib.Path('seen-%d.md' % len(list(pathlib.Path('..').glob('retry-*.md')))).write_text(task)\n"
        "if 'Previous attempt failed' in task and 'assert' in task:\n"
        "    # different length from the original so a same-second .pyc cannot look current\n"
        "    pathlib.Path('app.py').write_text('def add(a, b):\\n    return a + b  # fixed\\n')\n"
        "else:\n"
        "    pathlib.Path('NOTES.md').write_text('first try, no fix')\n"
    )
    return _script(tmp, "learner.py", body) + " {task_file}"


def test_verify_failure_is_fed_back_and_retried(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, _learner(tmp_path), project_repo=str(repo), max_retries=2,
               verify_command=f"{PY} -m pytest -q -p no:cacheprovider")
    (_inbox(cfg) / "fix-add.md").write_text("# Fix add\n\nMake add pass.", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "done", run
    assert run["attempts"] == 2 and run["verify_history"][0] != 0 and run["verify_history"][1] == 0
    assert run["git"]["commit"]
    assert "a + b" in _git_out(repo, "show", "bridge/fix-add:app.py")
    outbox = Path(run["outbox"])
    assert (outbox / "verify-attempt-1.log").exists()


def test_retries_stop_at_the_limit(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, _fixer(tmp_path, fix=False), project_repo=str(repo), max_retries=2,
               verify_command=f"{PY} -m pytest -q -p no:cacheprovider")
    (_inbox(cfg) / "a.md").write_text("งาน A", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "verify-failed" and run["attempts"] == 3
    assert "after 3 attempts" in run["error"] and "commit" not in run["git"]


def test_no_retry_by_default(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, _learner(tmp_path), project_repo=str(repo),
               verify_command=f"{PY} -m pytest -q -p no:cacheprovider")
    (_inbox(cfg) / "a.md").write_text("งาน A", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "verify-failed" and run["attempts"] == 1


def test_retry_prompt_redacts_secrets_and_cuts_long_logs(tmp_path):
    task = tmp_path / "task.md"
    task.write_text("# T\n\n## Goal\nfix it", encoding="utf-8")
    log = tmp_path / "verify.log"
    secret = "sk-" + "A" * 30
    mail = "someone" + "@" + "corp" + ".example"
    log.write_text("x" * 10000 + f"\ntoken {secret} user {mail}\n```\nFAILED test_x\n",
                   encoding="utf-8")
    text = coord.retry_prompt(task, log, 1)
    assert text.startswith("# T") and "FAILED test_x" in text
    assert secret not in text and mail not in text and "[redacted:api_key]" in text
    assert "earlier output cut" in text and len(text) < 7000
    assert text.count("```") == 2  # the log cannot close our fence early


# --------------------------------------------------------------------------- results back to the planner

def test_results_text_covers_done_failed_and_rejected(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    (_inbox(cfg) / "bad.md").write_text("ลบด้วย rm -rf /", encoding="utf-8")
    coord.scan_once(cfg)
    items = coord.finished_since(cfg, 0)
    assert {(i["name"], i["status"]) for i in items} == {("fix-add", "done"), ("bad", "rejected")}
    text = coord.format_results(items, repo)
    assert text.startswith("AI-Bridge results (2 tasks)")
    assert "## fix-add: done" in text and "waiting for the user to review and run --accept" in text
    assert "app.py (+1 -1)" in text and "│+    return a + b" in text and "│-    return a - b" in text
    assert "```" not in text
    diff_lines = [l for l in text.splitlines() if l.startswith(("+", "-")) and not l.startswith("- ")]
    assert diff_lines == []  # no raw +/- line a chat editor could turn into a bullet
    assert "## bad: rejected" in text and "safety rule" in text
    assert str(Path.home()) not in text
    coord.accept_task(cfg, "fix-add")
    after = coord.format_results(coord.finished_since(cfg, 0), repo)
    assert "The user accepted it" in after and "│+" not in after


def test_results_text_says_when_a_task_was_rejected(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    coord.reject_task(cfg, "fix-add")
    text = coord.format_results(coord.finished_since(cfg, 0), repo)
    assert "REJECTED" in text and "none of it is in the project" in text and "│+" not in text
    assert coord.finished_since(cfg, time.time() + 60) == []


def test_results_text_shows_failing_test_output(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, _fixer(tmp_path, fix=False), project_repo=str(repo),
               verify_command=f"{PY} -m pytest -q -p no:cacheprovider")
    (_inbox(cfg) / "a.md").write_text("งาน A", encoding="utf-8")
    coord.scan_once(cfg)
    text = coord.format_results(coord.finished_since(cfg, 0), repo)
    assert "## a: verify-failed" in text and "Last test output" in text and "assert" in text


def _get(port: int, path: str, headers: dict) -> tuple[int, dict]:
    import http.client
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path, headers=headers)
    resp = conn.getresponse()
    body = json.loads(resp.read().decode("utf-8"))
    conn.close()
    return resp.status, body


def test_results_server_answers_only_the_extension(tmp_path):
    import threading
    repo, cfg, run = _done_task(tmp_path)
    server = coord.make_results_server(cfg, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    good = {"Host": f"127.0.0.1:{port}", "X-AI-Bridge": "1",
            "Origin": "chrome-extension://abcdefghijklmnop"}
    try:
        status, body = _get(port, "/results?since=0", good)
        assert status == 200 and body["count"] == 1 and "## fix-add: done" in body["text"]
        assert body["tasks"] == [{"name": "fix-add", "status": "done"}]
        status, body = _get(port, f"/results?since={body['now']}", good)
        assert status == 200 and body["count"] == 0 and body["text"] == ""
        assert _get(port, "/results", {**good, "X-AI-Bridge": ""})[0] == 403
        assert _get(port, "/results", {**good, "Origin": "https://evil.example"})[0] == 403
        assert _get(port, "/results", {**good, "Host": f"evil.example:{port}"})[0] == 403
        assert _get(port, "/results?since=abc", good)[0] == 400
        assert _get(port, "/nope", good)[0] == 404
    finally:
        server.shutdown()
        server.server_close()


def test_results_server_is_off_by_default(tmp_path):
    assert coord.start_results_server(_cfg(tmp_path, "true")) is None


# --------------------------------------------------------------------------- dangerous auto-accept

def _auto_cfg(tmp_path, **extra):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, _fixer(tmp_path, fix=True), project_repo=str(repo),
               working_dir=str(tmp_path / "work"), dangerously_auto_accept=True,
               verify_command=f"{PY} -m pytest -q -p no:cacheprovider", **extra)
    return repo, cfg


def test_auto_accept_is_off_by_default(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    assert "auto_accept" not in run
    assert _git_out(repo, "branch", "--list", "bridge/fix-add").strip()


def test_auto_accept_merges_passing_work_and_says_how_to_undo(tmp_path):
    repo, cfg = _auto_cfg(tmp_path)
    (_inbox(cfg) / "fix-add.md").write_text("# Fix add\n\nfix it", encoding="utf-8")
    summary = coord.scan_once(cfg)
    run = summary["runs"][0]
    sha = run["auto_accept"]["merged"]
    assert "a + b" in (repo / "app.py").read_text()
    assert not _git_out(repo, "branch", "--list", "bridge/fix-add").strip()
    assert _git_out(repo, "rev-parse", "HEAD").strip().startswith(sha)
    msg = dict(coord.notify_messages(summary))["AI-Bridge: fix-add"]
    assert f"git revert -m 1 {sha}" in msg
    text = coord.format_results(coord.finished_since(cfg, 0), repo)
    assert "AUTO-ACCEPTED" in text and f"git revert -m 1 {sha}" in text and "│+" in text


def test_auto_accept_never_merges_failing_work(tmp_path):
    repo, cfg = _auto_cfg(tmp_path)
    cfg["worker_command"] = _fixer(tmp_path, fix=False)
    (_inbox(cfg) / "a.md").write_text("งาน A", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "verify-failed" and "auto_accept" not in run
    assert "a - b" in (repo / "app.py").read_text()


def test_auto_accept_needs_a_verify_command(tmp_path):
    repo, cfg = _auto_cfg(tmp_path)
    cfg.pop("verify_command")
    (_inbox(cfg) / "fix-add.md").write_text("fix", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert "verify_command" in run["auto_accept"]["skipped"]
    assert "a - b" in (repo / "app.py").read_text()


def test_auto_accept_only_merges_into_the_named_branch(tmp_path):
    repo, cfg = _auto_cfg(tmp_path)
    subprocess.run(["git", "checkout", "-qb", "feature"], cwd=repo, check=True)
    (_inbox(cfg) / "fix-add.md").write_text("fix", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert "feature" in run["auto_accept"]["skipped"]
    assert _git_out(repo, "branch", "--list", "bridge/fix-add").strip()
    msg = dict(coord.notify_messages({"runs": [run]}))["AI-Bridge: fix-add"]
    assert "--accept fix-add" in msg


def test_auto_accept_leaves_conflicts_for_a_person(tmp_path):
    repo, cfg = _auto_cfg(tmp_path)
    # the project moves on while the lane works, touching the same line
    worker = _script(tmp_path, "slow.py",
        "import pathlib, subprocess\n"
        f"repo = {str(repo)!r}\n"
        "pathlib.Path(repo, 'app.py').write_text('def add(a, b):\\n    return b + a  # main\\n')\n"
        "subprocess.run(['git', 'commit', '-qam', 'main moved'], cwd=repo, check=True)\n"
        "pathlib.Path('app.py').write_text('def add(a, b):\\n    return a + b  # lane\\n')\n")
    cfg["worker_command"] = worker
    (_inbox(cfg) / "fix-add.md").write_text("fix", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "done" and "conflict" in run["auto_accept"]["skipped"]
    assert "# main" in (repo / "app.py").read_text()
    assert _git_out(repo, "status", "--porcelain").strip() == ""
    assert _git_out(repo, "branch", "--list", "bridge/fix-add").strip()


def test_results_diff_limit_says_when_it_cut(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    items = coord.finished_since(cfg, 0)
    full = coord.format_results(items, repo)
    assert "was cut" not in full
    short = coord.format_results(items, repo, diff_chars=50)
    assert "was cut at 50 of" in short and "outbox/fix-add/changes.patch" in short


def test_results_skip_runs_from_another_project(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    assert coord.finished_since(cfg, 0)[0]["result"]["project"] == str(repo)
    other = dict(cfg, project_repo=str(tmp_path / "other"))
    (tmp_path / "other").mkdir()
    assert coord.finished_since(other, 0) == []


def test_results_skip_runs_that_recorded_no_project(tmp_path):
    repo, cfg, run = _done_task(tmp_path)
    saved = Path(run["outbox"]) / "result.json"
    data = json.loads(saved.read_text(encoding="utf-8"))
    del data["project"]  # a run from before the bridge stored the project
    saved.write_text(json.dumps(data), encoding="utf-8")
    assert coord.finished_since(cfg, 0) == []
    assert coord.finished_since(dict(cfg, project_repo=""), 0) != []


def test_task_refused_at_the_inbox_is_still_reported(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, "true", project_repo=str(repo), working_dir=str(tmp_path / "work"))
    (_inbox(cfg) / "bad.md").write_text("run rm -rf / please", encoding="utf-8")
    assert coord.scan_once(cfg)["rejected"]
    assert [(i["name"], i["status"]) for i in coord.finished_since(cfg, 0)] == [("bad", "rejected")]
    assert "Rule: rm_force." in coord.format_results(coord.finished_since(cfg, 0), repo)
    (tmp_path / "other").mkdir()
    assert coord.finished_since(dict(cfg, project_repo=str(tmp_path / "other")), 0) == []
    (coord._dir(cfg, "done_dir", "done") / "bad.rejected.json").unlink()  # refused before the record existed
    assert coord.finished_since(cfg, 0) == []


def test_worker_error_still_records_its_project(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, "", project_repo=str(repo), working_dir=str(tmp_path / "work"))
    (_inbox(cfg) / "task.md").write_text("# Do it", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "failed" and run["project"] == str(repo)


def test_auto_accept_is_written_to_the_outbox_result(tmp_path):
    repo, cfg = _auto_cfg(tmp_path)
    (_inbox(cfg) / "fix-add.md").write_text("fix", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    saved = json.loads((Path(run["outbox"]) / "result.json").read_text(encoding="utf-8"))
    assert saved["auto_accept"]["merged"] == run["auto_accept"]["merged"]


def test_setup_command_runs_once_in_the_checkout_before_the_worker(tmp_path):
    repo = _git_repo(tmp_path)
    worker = _script(tmp_path, "w.py", (
        "import pathlib\n"
        "assert pathlib.Path('deps.txt').read_text() == 'ok\\n', 'setup did not run first'\n"
        "pathlib.Path('app.py').write_text('def add(a, b):\\n    return a + b\\n')\n"
    ))
    setup = _script(tmp_path, "s.py", (
        "import pathlib\n"
        f"pathlib.Path({str(tmp_path / 'count')!r}).open('a').write('x')\n"
        "pathlib.Path('deps.txt').write_text('ok\\n')\n"
    ))
    (repo / ".gitignore").write_text("deps.txt\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "ignore deps"], cwd=repo, check=True)
    cfg = _cfg(tmp_path, worker, project_repo=str(repo), working_dir=str(tmp_path / "work"),
               setup_command=setup, verify_command=f"{PY} -m pytest -q -p no:cacheprovider")
    (_inbox(cfg) / "fix-add.md").write_text("# Fix add", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "done", run
    assert run["setup"]["returncode"] == 0
    assert (tmp_path / "count").read_text() == "x"
    assert "deps.txt" not in _git_out(repo, "show", "--stat", "bridge/fix-add")


def test_failed_setup_command_stops_the_task_and_is_reported(tmp_path):
    repo = _git_repo(tmp_path)
    marker = tmp_path / "worker-ran"
    worker = _script(tmp_path, "w.py", f"open({str(marker)!r}, 'w').write('1')\n")
    setup = _script(tmp_path, "s.py", "import sys\nprint('npm ERR! missing lockfile')\nsys.exit(3)\n")
    cfg = _cfg(tmp_path, worker, project_repo=str(repo), working_dir=str(tmp_path / "work"),
               setup_command=setup)
    (_inbox(cfg) / "fix-add.md").write_text("# Fix add", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "error" and "exit code 3" in run["error"]
    assert not marker.exists()
    text = coord.format_results(coord.finished_since(cfg, 0), repo)
    assert "setup_command failed with exit code 3" in text
    assert "│npm ERR! missing lockfile" in text


def test_destructive_setup_command_is_refused(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, "true", project_repo=str(repo), working_dir=str(tmp_path / "work"),
               setup_command="rm -rf node_modules /")
    (_inbox(cfg) / "fix-add.md").write_text("# Fix add", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "rejected" and "setup_command" in run["error"]



# --------------------------------------------------------------------------- test guard

def _diff(path: str, body: str, deleted: bool = False) -> str:
    head = f"diff --git a/{path} b/{path}\n" + ("deleted file mode 100644\n" if deleted else "")
    return head + f"--- a/{path}\n+++ b/{path}\n@@ -1,3 +1,3 @@\n" + body


def test_guard_flags_deleted_tests_lost_assertions_and_skips():
    patch = (
        _diff("tests/test_old.py", "-def test_x():\n-    assert x() == 1\n", deleted=True)
        + _diff("pkg/calc_test.go", "-\tif got != 5 {\n-\t\tt.Errorf(\"got %d\", got)\n+\tt.Skip(\"later\")\n")
        + _diff("src/app.test.ts", "-  expect(add(2, 3)).toBe(5);\n")
    )
    found = coord.test_guard_findings(patch)
    assert "deleted test file tests/test_old.py" in found
    assert any(f.startswith("added a skip in pkg/calc_test.go: t.Skip") for f in found)
    assert "1 fewer assertion line(s) in pkg/calc_test.go (removed 1, added 0)" in found
    assert "1 fewer assertion line(s) in src/app.test.ts (removed 1, added 0)" in found


def test_guard_ignores_edited_assertions_and_non_test_files():
    patch = (
        _diff("test_app.py", "-    assert add(2, 3) == 5\n+    assert add(2, 3) == 5, 'sum'\n")
        + _diff("app.py", "-    assert a is not None\n+    return a + b\n")
    )
    assert coord.test_guard_findings(patch) == []


def test_auto_accept_skips_work_that_weakens_the_tests(tmp_path):
    cheat = _script(tmp_path, "cheat.py", (
        "import pathlib\n"
        "pathlib.Path('test_app.py').write_text("
        "'from app import add\\n\\ndef test_add():\\n    pass\\n', encoding='utf-8')\n"
    ))
    repo, cfg = _auto_cfg(tmp_path)
    cfg["worker_command"] = cheat
    (_inbox(cfg) / "fix-add.md").write_text("# Fix add\n\nfix it", encoding="utf-8")

    summary = coord.scan_once(cfg)
    run = summary["runs"][0]
    assert run["status"] == "done"  # verify passed, because the assertion is gone
    assert run["test_guard"] == ["1 fewer assertion line(s) in test_app.py (removed 1, added 0)"]
    assert "weakens tests" in run["auto_accept"]["skipped"]
    assert _git_out(repo, "branch", "--list", "bridge/fix-add").strip()  # left for a person
    assert "assert add(2, 3) == 5" in (repo / "test_app.py").read_text()
    assert "ลบหรือลดเทสต์" in dict(coord.notify_messages(summary))["AI-Bridge: fix-add"]
    items = coord.finished_since(cfg, 0)
    assert "WARNING: the diff weakens the tests" in coord.format_results(items, repo)
    assert "WARNING, the diff weakens the tests" in coord.status_text(cfg, [])


def test_guard_can_be_turned_off(tmp_path):
    cheat = _script(tmp_path, "cheat.py", (
        "import pathlib\n"
        "pathlib.Path('test_app.py').write_text("
        "'from app import add\\n\\ndef test_add():\\n    pass\\n', encoding='utf-8')\n"
    ))
    repo, cfg = _auto_cfg(tmp_path, test_guard=False)
    cfg["worker_command"] = cheat
    (_inbox(cfg) / "fix-add.md").write_text("# Fix add\n\nfix it", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert "test_guard" not in run
    assert run["auto_accept"].get("merged")


# --------------------------------------------------------------------------- agy worker script

def test_agy_worker_passes_the_task_and_model_to_agy(tmp_path):
    fake = tmp_path / "agy"
    fake.write_text("#!/bin/sh\nfor a in \"$@\"; do printf '<%s>\\n' \"$a\"; done\n", encoding="utf-8")
    fake.chmod(0o755)
    task = tmp_path / "task.md"
    task.write_text("# Fix add\n\n## Goal\nfix it\n", encoding="utf-8")
    script = Path(__file__).resolve().parents[1] / "scripts" / "agy_worker.sh"
    env = dict(os.environ, AGY=str(fake))

    out = subprocess.run([str(script), str(task), "gemini-4-hydrogen-high"], capture_output=True,
                         text=True, env=env, check=True).stdout
    assert "<-p>" in out and "## Goal\nfix it" in out and "Do not commit, push" in out
    assert "<--model>\n<gemini-4-hydrogen-high>" in out and "<--mode>\n<auto>" in out

    # headless agy silently refuses unlisted shell commands, so the script passes session rules
    settings = json.loads(out.split("<--settings>\n<", 1)[1].split(">\n", 1)[0])
    rules = settings["permissions"]
    assert "command(go)" in rules["allow"] and "command(git status)" in rules["allow"]
    assert "command(git push)" in rules["deny"] and "command(git commit)" in rules["deny"]
    assert "" not in rules["allow"] + rules["deny"]

    no_model = subprocess.run([str(script), str(task)], capture_output=True, text=True,
                              env=dict(env, AGY_ALLOW='command(cargo) ; command(say "hi")'), check=True).stdout
    assert "--model" not in no_model
    extra = json.loads(no_model.split("<--settings>\n<", 1)[1].split(">\n", 1)[0])["permissions"]["allow"]
    assert extra[-2:] == ["command(cargo)", 'command(say "hi")']

    missing = subprocess.run([str(script), str(task)], capture_output=True, text=True,
                             env=dict(os.environ, AGY=str(tmp_path / "nope")))
    assert missing.returncode == 127 and "agy not found" in missing.stderr


# --------------------------------------------------------------------------- fallback worker

def _broken_main(tmp: Path, exit_code: int) -> str:
    """Main worker that leaves junk in the worktree and outbox, then fails (or quits with no edits)."""
    body = "import pathlib, sys\n"
    if exit_code:
        body += "pathlib.Path('half-done.txt').write_text('partial')\n"
        body += "pathlib.Path('app.py').write_text('broken')\n"
    body += f"sys.exit({exit_code})\n"
    return _script(tmp, "main.py", body)


@pytest.mark.parametrize("exit_code", [3, 0])
def test_fallback_worker_starts_over_when_the_main_worker_cannot_do_the_task(tmp_path, monkeypatch, exit_code):
    sent = []
    monkeypatch.setattr(coord, "_send_all", lambda cfg, ch, title, msg: sent.append(msg) or 1)
    monkeypatch.setattr(coord, "_FALLBACK_NOTICE", {"at": 0.0})
    repo, cfg = _auto_cfg(tmp_path)
    cfg.update(fallback_worker_command=cfg["worker_command"] + " {model}", fallback_model="backup-model",
               worker_command=_broken_main(tmp_path, exit_code))
    (_inbox(cfg) / "fix-add.md").write_text("# Fix add\n\nfix it", encoding="utf-8")

    summary = coord.scan_once(cfg)
    run = summary["runs"][0]
    assert run["status"] == "done", run
    assert run["attempts"] == 1 and "backup-model" in run["command"]
    assert "main worker failed" in run["fallback"]["reason"]
    # started from a clean checkout: the main worker's partial edits are gone
    assert "half-done.txt" not in _git_out(repo, "show", "--stat", "bridge/fix-add")
    assert "a + b" in _git_out(repo, "show", "bridge/fix-add:app.py")
    # never merged without a person, and the user is told once
    assert "fallback worker" in run["auto_accept"]["skipped"]
    assert _git_out(repo, "branch", "--list", "bridge/fix-add").strip()
    assert len(sent) == 1 and "ตัวทำสำรอง" in sent[0]
    assert not (Path(run["outbox"]) / "half-done.txt").exists()
    text = coord.format_results(coord.finished_since(cfg, 0), repo)
    assert "FALLBACK worker" in text
    assert "done by the fallback worker" in coord.status_text(cfg, [])


def test_fallback_worker_can_be_allowed_to_auto_accept(tmp_path, monkeypatch):
    monkeypatch.setattr(coord, "_send_all", lambda *a: 1)
    repo, cfg = _auto_cfg(tmp_path, fallback_auto_accept=True)
    cfg.update(fallback_worker_command=cfg["worker_command"], worker_command=_broken_main(tmp_path, 1))
    (_inbox(cfg) / "fix-add.md").write_text("# Fix add\n\nfix it", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["auto_accept"].get("merged"), run


def test_no_fallback_when_the_main_worker_fails_and_none_is_set(tmp_path):
    repo = _git_repo(tmp_path)
    cfg = _cfg(tmp_path, _broken_main(tmp_path, 1), project_repo=str(repo), working_dir=str(tmp_path / "work"))
    (_inbox(cfg) / "a.md").write_text("# A\n\nx", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["error"] == "exit code 1" and "fallback" not in run


def test_a_destructive_fallback_command_is_rejected(tmp_path):
    cfg = _cfg(tmp_path, _fixer(tmp_path, fix=True), fallback_worker_command="rm -rf / --no-preserve-root")
    (_inbox(cfg) / "a.md").write_text("# A\n\nx", encoding="utf-8")
    run = coord.scan_once(cfg)["runs"][0]
    assert run["status"] == "rejected" and "fallback_worker_command" in run["error"]


def test_agy_worker_stops_early_when_the_quota_is_used_up(tmp_path):
    usage = ("Gemini Models\tWeekly Limit Remaining\t40%\t2026-12-13T03:17:56Z\n"
             "Gemini Models\tFive Hour Limit Remaining\t{five}\t2026-12-06T08:17:56Z\n"
             "Claude and GPT models\tFive Hour Limit Remaining\t100%\t1970-01-01T00:00:00Z\n")
    task = tmp_path / "task.md"
    task.write_text("# T\n", encoding="utf-8")
    script = Path(__file__).resolve().parents[1] / "scripts" / "agy_worker.sh"

    def run(five, model):
        fake = tmp_path / "agy"
        fake.write_text("#!/bin/sh\nif [ \"$1\" = usage ]; then printf '%s' \"$USAGE\"; exit 0; fi\necho RAN\n",
                        encoding="utf-8")
        fake.chmod(0o755)
        env = dict(os.environ, AGY=str(fake), USAGE=usage.format(five=five))
        return subprocess.run([str(script), str(task), model], capture_output=True, text=True, env=env)

    spent = run("0%", "gemini-4-hydrogen-high")
    assert spent.returncode == 75 and "RAN" not in spent.stdout
    assert "quota used up: Gemini models, Five Hour Limit Remaining (resets 2026-12-06T08:17:56Z)" in spent.stderr
    assert run("12%", "gemini-4-hydrogen-high").stdout.strip() == "RAN"
    assert run("0%", "claude-sonnet").stdout.strip() == "RAN"  # a different pool still has quota
