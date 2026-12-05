"""Tests for the overlap guard: tasks that list the same files never run at the same time."""
from __future__ import annotations

import shlex
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ai_bridge_coordinator as coord  # noqa: E402

PY = shlex.quote(sys.executable)


def _task(folder: Path, name: str, files: list[str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    body = "\n".join(f"- `{f}`" for f in files)
    path = folder / f"{name}.md"
    path.write_text(f"# {name}\n\n## Goal\nDo it.\n\n## Relevant files\n{body}\n\n## Acceptance criteria\n- ok\n",
                    encoding="utf-8")
    return path


def test_reads_relevant_files_in_the_usual_shapes(tmp_path):
    task = tmp_path / "t.md"
    task.write_text(
        "# T\n\n## Goal\nchange `not/this.py`\n\n## Relevant files\n"
        "- `src/auth/login.py` (the redirect)\n- tests/test_login.py\n* ./web/app.ts\n"
        "- src/auth/login.py\n\n## Acceptance criteria\n- `pytest -q` passes\n",
        encoding="utf-8")
    assert coord.task_files(task) == ["src/auth/login.py", "tests/test_login.py", "web/app.ts"]

    rendered = tmp_path / "r.md"  # copied from a rendered page: the # marks are gone
    rendered.write_text("Fix it\nRelevant files\n- backend/a.go\nAcceptance criteria\n- go test passes\n",
                        encoding="utf-8")
    assert coord.task_files(rendered) == ["backend/a.go"]

    thai = tmp_path / "th.md"
    thai.write_text("## ไฟล์ที่เกี่ยวข้อง\n- app.py\n## เกณฑ์ผ่าน\n- ok\n", encoding="utf-8")
    assert coord.task_files(thai) == ["app.py"]

    web = tmp_path / "w.md"  # framework file names with + ( ) @ and a quoted path with a space
    web.write_text("## Relevant files\n- src/routes/(app)/+page.svelte\n- packages/@ui/button.tsx\n"
                   "- `docs/user guide.md`\n- app/[id]/page.tsx\n## Do not\n- x\n", encoding="utf-8")
    assert coord.task_files(web) == ["src/routes/(app)/+page.svelte", "packages/@ui/button.tsx",
                                     "docs/user guide.md", "app/[id]/page.tsx"]
    assert coord.paths_overlap("app/[id]/page.tsx", "app/other.tsx")  # cut at the glob: blocks more, never less

    none = tmp_path / "n.md"
    none.write_text("# T\n\njust do it\n", encoding="utf-8")
    assert coord.task_files(none) == []


def test_path_overlap_rules():
    assert coord.paths_overlap("src/a.py", "src/a.py")
    assert coord.paths_overlap("src/auth/", "src/auth/login.py")
    assert coord.paths_overlap("src/auth/**", "src/auth/x/y.ts")
    assert coord.paths_overlap("**/*.py", "anything.py")
    assert not coord.paths_overlap("src/a.py", "src/ab.py")
    assert not coord.paths_overlap("frontend/src/a.ts", "backend/a.go")


def _recorder(tmp_path: Path) -> tuple[str, Path]:
    log = tmp_path / "order.log"
    worker = tmp_path / "worker.py"
    worker.write_text(
        "import pathlib, sys, time\n"
        "task, out, log = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])\n"
        "name = task.parent.name\n"
        "with log.open('a') as fh: fh.write(f'start {name}\\n')\n"
        "time.sleep(1.5)\n"
        "out.mkdir(parents=True, exist_ok=True); (out / 'r.md').write_text('ok')\n"
        "with log.open('a') as fh: fh.write(f'end {name}\\n')\n",
        encoding="utf-8")
    cmd = f"{PY} {shlex.quote(str(worker))} {{task_file}} {{outbox_dir}} {shlex.quote(str(log))}"
    return cmd, log


def _cfg(tmp_path: Path, cmd: str, **extra) -> dict:
    cfg = {"bridge_root": str(tmp_path / "bridge"), "worker_command": cmd,
           "max_parallel": 2, "max_lanes": 2, "round_minutes": 1}
    cfg.update(extra)
    return cfg


def test_tasks_sharing_a_file_run_one_after_another(tmp_path):
    cmd, log = _recorder(tmp_path)
    cfg = _cfg(tmp_path, cmd)
    inbox = Path(cfg["bridge_root"]) / "inbox"
    _task(inbox, "a-first", ["app.py", "test_app.py"])
    _task(inbox, "b-second", ["app.py"])

    summary = coord.scan_once(cfg, quiet=True)

    assert sorted(summary["accepted"]) == ["a-first.md", "b-second.md"]
    assert log.read_text().split() == ["start", "a-first", "end", "a-first", "start", "b-second", "end", "b-second"]


def test_tasks_with_separate_files_still_run_together(tmp_path):
    cmd, log = _recorder(tmp_path)
    cfg = _cfg(tmp_path, cmd)
    inbox = Path(cfg["bridge_root"]) / "inbox"
    _task(inbox, "a-first", ["frontend/a.ts"])
    _task(inbox, "b-second", ["backend/b.go"])

    coord.scan_once(cfg, quiet=True)

    words = log.read_text().split()
    assert words[0] == "start" and words[2] == "start"  # both started before either ended


def test_overlap_guard_can_be_turned_off(tmp_path):
    cmd, log = _recorder(tmp_path)
    cfg = _cfg(tmp_path, cmd, overlap_guard=False)
    inbox = Path(cfg["bridge_root"]) / "inbox"
    _task(inbox, "a-first", ["app.py"])
    _task(inbox, "b-second", ["app.py"])

    coord.scan_once(cfg, quiet=True)

    words = log.read_text().split()
    assert words[0] == "start" and words[2] == "start"


def test_status_says_which_lane_a_queued_task_waits_for(tmp_path):
    cfg = {"bridge_root": str(tmp_path / "bridge")}
    coord.ensure_tree(cfg)
    _task(Path(cfg["bridge_root"]) / "inbox", "b-second", ["app.py", "docs/x.md"])
    lane = {"run_id": "a-first", "started": time.time(), "files": ["app.py"]}

    text = coord.status_text(cfg, [lane])

    assert "- Queued in the inbox: b-second (waits for a-first, which also changes app.py)" in text


def test_with_auto_accept_the_waiting_task_builds_on_the_merged_one(tmp_path):
    import subprocess

    repo = tmp_path / "project"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "bridge" + "@" + "example" + ".invalid"],
                 ["config", "user.name", "bridge"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    (repo / "shared.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

    worker = tmp_path / "append.py"  # both tasks append to the end of the same file
    worker.write_text(
        "import pathlib, sys\n"
        "name = pathlib.Path(sys.argv[1]).parent.name\n"
        "p = pathlib.Path('shared.txt'); p.write_text(p.read_text() + f'from {name}\\n')\n",
        encoding="utf-8")
    cfg = _cfg(tmp_path, f"{PY} {shlex.quote(str(worker))} {{task_file}}", project_repo=str(repo),
               working_dir=str(tmp_path / "work"), dangerously_auto_accept=True,
               verify_command=f"{PY} -c pass")
    inbox = Path(cfg["bridge_root"]) / "inbox"
    _task(inbox, "a-first", ["shared.txt"])
    _task(inbox, "b-second", ["shared.txt"])

    runs = coord.scan_once(cfg, quiet=True)["runs"]

    assert [r["auto_accept"].get("merged") is not None for r in runs] == [True, True], runs
    assert (repo / "shared.txt").read_text() == "base\nfrom a-first\nfrom b-second\n"


def test_status_command_reads_running_lanes_from_disk(tmp_path):
    cfg = {"bridge_root": str(tmp_path / "bridge")}
    coord.ensure_tree(cfg)
    root = Path(cfg["bridge_root"])
    lane = root / "working" / "a-first"
    lane.mkdir(parents=True)
    (_task(root / "inbox", "a-first", ["app.py"])).rename(lane / "task.md")  # as claim_task does
    _task(root / "inbox", "b-second", ["app.py"])

    text = coord.status_text(cfg)  # running=None: what --status prints

    assert "- Queued in the inbox: b-second (waits for a-first, which also changes app.py)" in text


def test_done_marker_has_the_finish_time_not_the_task_write_time(tmp_path):
    import os

    cmd, _ = _recorder(tmp_path)
    cfg = _cfg(tmp_path, cmd)
    task = _task(Path(cfg["bridge_root"]) / "inbox", "a-first", ["app.py"])
    old = time.time() - 3600
    os.utime(task, (old, old))  # written an hour ago, e.g. before the browser last pulled results
    pulled = time.time() - 60

    coord.scan_once(cfg, quiet=True)

    assert [i["name"] for i in coord.finished_since(cfg, pulled)] == ["a-first"]
