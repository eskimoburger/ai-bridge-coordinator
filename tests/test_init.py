"""Tests for --init: project detection, the dry run, the PATH check and the config write."""
from __future__ import annotations

import json
import os
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ai_bridge_coordinator as coord  # noqa: E402

PY = shlex.quote(sys.executable)


def _git_repo(path: Path, files: dict) -> Path:
    path.mkdir(parents=True)
    for name, body in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(body, encoding="utf-8")
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t" + "@" + "example" + ".invalid"],
                 ["config", "user.name", "t"], ["add", "-A"], ["commit", "-qm", "init"]):
        subprocess.run(["git", *args], cwd=path, check=True)
    return path


def _worktrees(repo: Path) -> int:
    out = subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True).stdout
    return len(out.splitlines())


# --------------------------------------------------------------------------- detection

def test_detects_wails_like_the_hand_tuned_config(tmp_path):
    repo = tmp_path / "game"
    (repo / "frontend").mkdir(parents=True)
    (repo / "wails.json").write_text('{"name": "game"}', encoding="utf-8")
    (repo / "go.mod").write_text("module game\n", encoding="utf-8")
    (repo / "frontend" / "package.json").write_text(json.dumps({"scripts": {"build": "tsc && vite build"}}))
    (repo / "frontend" / "package-lock.json").write_text("{}")
    found = coord.detect_project(repo, {})
    assert found["kind"] == "wails"
    assert found["setup"] == "cd frontend && npm ci --no-audit --no-fund --loglevel=error"
    assert found["verify"] == "(cd frontend && npm run build) && go vet ./... && go test ./..."


def test_detects_go_node_and_unknown(tmp_path):
    go = tmp_path / "go"
    go.mkdir()
    (go / "go.mod").write_text("module x\n")
    assert coord.detect_project(go, {})["verify"] == "go test ./..."

    node = tmp_path / "node"
    node.mkdir()
    (node / "package.json").write_text(json.dumps({"scripts": {"build": "vite build", "test": "vitest run"}}))
    (node / "pnpm-lock.yaml").write_text("")
    found = coord.detect_project(node, {})
    assert found["setup"] == "pnpm install --frozen-lockfile"
    assert found["verify"] == "pnpm run build && pnpm test"

    (node / "package.json").write_text(json.dumps({"scripts": {"test": 'echo "Error: no test specified" && exit 1'}}))
    found = coord.detect_project(node, {})
    assert found["verify"] == "" and found["notes"]

    empty = tmp_path / "empty"
    empty.mkdir()
    assert coord.detect_project(empty, {})["kind"] is None


def test_detects_python_with_a_python_that_has_pytest(tmp_path, monkeypatch):
    repo = tmp_path / "py"
    repo.mkdir()
    (repo / "test_app.py").write_text("def test_x():\n    assert True\n")
    monkeypatch.setattr(coord, "python_with_pytest", lambda env: "python3.14")
    assert coord.detect_project(repo, {})["verify"] == "python3.14 -m pytest -q -p no:cacheprovider"

    monkeypatch.setattr(coord, "python_with_pytest", lambda env: None)
    found = coord.detect_project(repo, {})
    assert found["verify"].startswith("python3 -m pytest") and "pytest" in found["notes"][0]


def test_tools_in_commands_and_worker():
    assert coord.command_tools("(cd frontend && npm run build) && go vet ./... && go test ./...") == ["npm", "go"]
    assert coord.command_tools("python3.14 -m pytest -q") == ["python3.14"]
    assert coord.worker_tool('env -u ZAI_KEY X=1 /opt/bin/opencode run -f {task_file} "do it"') == "/opt/bin/opencode"
    assert coord.worker_tool("opencode run") == "opencode"


# --------------------------------------------------------------------------- config write

def test_config_values_replace_and_keep_everything_else():
    text = ("# my bridge\nbridge_root: ~/AI-Bridge\n# verify_command: old example\n"
            "verify_command: pytest  # inline\nmodel: x\n")
    out = coord.set_config_values(text, {"project_repo": "~/p", "setup_command": "", "verify_command": 'go test "./..."'})
    assert out.startswith("# my bridge\nbridge_root: ~/AI-Bridge\n# verify_command: old example\n")
    assert 'verify_command: "go test \\"./...\\""' in out and "model: x" in out
    assert out.rstrip().endswith('project_repo: "~/p"')
    assert "setup_command" not in out  # empty and absent: not added


def test_empty_setup_replaces_the_old_projects_setup(tmp_path):
    # switching from a Wails project to a Go one must not leave `npm ci` behind
    text = 'setup_command: "cd frontend && npm ci"\nverify_command: x\n'
    cfg = tmp_path / "c.yaml"
    cfg.write_text(coord.set_config_values(text, {"setup_command": "", "verify_command": "go test ./..."}))
    loaded = coord.load_config(cfg)
    assert loaded["setup_command"] == "" and loaded["verify_command"] == "go test ./..."


def test_relative_tools_are_left_to_the_dry_run():
    assert coord.missing_tools(["./gradlew", "scripts/test.sh"], {"PATH": "/usr/bin"}) == []


def test_config_round_trips_through_the_loader(tmp_path):
    cfg = tmp_path / "c.yaml"
    cmd = "(cd web && npm run build) && go test ./... # not a comment"
    cfg.write_text(coord.set_config_values("model: x\n", {"verify_command": cmd}), encoding="utf-8")
    assert coord.load_config(cfg)["verify_command"] == cmd


# --------------------------------------------------------------------------- dry run

def test_dry_run_passes_and_cleans_up(tmp_path):
    repo = _git_repo(tmp_path / "p", {"a.txt": "x\n"})
    dry = coord.init_dry_run({}, repo, "echo setting up", f"{PY} -c 'print(1)'", dict(os.environ))
    assert dry["ok"] and [s["name"] for s in dry["steps"]] == ["setup", "verify"]
    assert _worktrees(repo) == 1


def test_dry_run_reports_a_missing_command_as_a_path_problem(tmp_path):
    repo = _git_repo(tmp_path / "p", {"a.txt": "x\n"})
    env = dict(os.environ, PATH="/usr/bin:/bin")
    dry = coord.init_dry_run({}, repo, "", "no-such-tool-xyz --check", env)
    step = dry["steps"][0]
    assert not dry["ok"] and step["returncode"] == 127 and step["problem"] == "path"
    assert _worktrees(repo) == 1


def test_dry_run_flags_files_the_commands_leave_behind(tmp_path):
    repo = _git_repo(tmp_path / "p", {"a.txt": "x\n", ".gitignore": "node_modules/\n"})
    dry = coord.init_dry_run({}, repo, "mkdir -p node_modules && echo x > node_modules/m && echo y > out.txt", "true", dict(os.environ))
    assert not dry["ok"] and dry["leftovers"] == ["out.txt"]
    assert _worktrees(repo) == 1


# --------------------------------------------------------------------------- launchd and the whole command

def _agent(agents: Path, cfg_path: Path, path_value: str) -> Path:
    agents.mkdir(parents=True, exist_ok=True)
    plist = agents / "local.ai-bridge.plist"
    with open(plist, "wb") as fh:
        plistlib.dump({"Label": "local.ai-bridge", "EnvironmentVariables": {"PATH": path_value},
                       "ProgramArguments": ["/usr/bin/python3", str(coord.HERE), "--loop", "--config", str(cfg_path)]}, fh)
    return plist


def test_finds_the_launchd_job_for_this_config_only(tmp_path):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("model: x\n")
    agents = tmp_path / "LaunchAgents"
    _agent(agents, cfg, "/usr/bin:/bin")
    job = coord.find_launchd_job(cfg, agents)
    assert job["label"] == "local.ai-bridge"
    assert coord.launchd_env(job)["PATH"] == "/usr/bin:/bin"
    assert coord.find_launchd_job(tmp_path / "other.yaml", agents) is None


def test_missing_tools_points_at_the_folder_this_terminal_uses(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "mytool"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    out = coord.missing_tools(["mytool", "sh"], {"PATH": "/usr/bin:/bin"})
    assert out == [{"tool": "mytool", "dir": str(bin_dir)}]


def _project_and_config(tmp_path: Path) -> tuple[Path, Path]:
    repo = _git_repo(tmp_path / "proj", {"go.mod": "module x\n"})
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"# keep me\nbridge_root: {tmp_path / 'bridge'}\nworker_command: true\nverify_command: old\n",
                   encoding="utf-8")
    return repo, cfg


def test_init_without_a_terminal_only_reports(tmp_path, capsys):
    repo, cfg = _project_and_config(tmp_path)
    before = cfg.read_text()
    code = coord.run_init(cfg, str(repo), verify_cmd="true", agents_dir=tmp_path / "none", restart=False)
    assert code == 0
    assert cfg.read_text() == before
    assert "ไม่ทำ" in capsys.readouterr().out


def test_init_yes_fixes_path_and_writes_config(tmp_path, monkeypatch):
    repo, cfg = _project_and_config(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "mycheck"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    agents = tmp_path / "LaunchAgents"
    plist = _agent(agents, cfg, "/usr/bin:/bin")

    code = coord.run_init(cfg, str(repo), setup_cmd="", verify_cmd="mycheck --all", yes=True,
                          agents_dir=agents, restart=False)

    assert code == 0
    with open(plist, "rb") as fh:
        assert plistlib.load(fh)["EnvironmentVariables"]["PATH"] == f"/usr/bin:/bin:{bin_dir}"
    assert list(agents.glob("local.ai-bridge.plist.bak-*"))
    loaded = coord.load_config(cfg)
    assert loaded["verify_command"] == "mycheck --all"
    assert Path(loaded["project_repo"]).expanduser().resolve() == repo.resolve()
    assert cfg.read_text().startswith("# keep me\n")
    assert list(tmp_path.glob("config.backup-*.yaml"))


def test_init_yes_does_not_write_when_the_dry_run_fails(tmp_path):
    repo, cfg = _project_and_config(tmp_path)
    before = cfg.read_text()
    code = coord.run_init(cfg, str(repo), verify_cmd="false", yes=True, agents_dir=tmp_path / "none", restart=False)
    assert code == 1
    assert cfg.read_text() == before


def test_init_yes_creates_the_launch_agent_when_there_is_none(tmp_path, monkeypatch, capsys):
    repo, cfg = _project_and_config(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}:relative/dir:{tmp_path / 'gone'}:/usr/bin:/bin")
    agents = tmp_path / "LaunchAgents"

    code = coord.run_init(cfg, str(repo), setup_cmd="", verify_cmd="true", yes=True,
                          agents_dir=agents, restart=False)

    assert code == 0
    with open(agents / "local.ai-bridge.plist", "rb") as fh:
        data = plistlib.load(fh)
    args = data["ProgramArguments"]
    assert args[1:] == [str(coord.HERE.resolve()), "--loop", "--config", str(cfg.resolve())]
    assert Path(args[0]).exists() and "/Cellar/" not in args[0]
    assert data["KeepAlive"] is True and data["RunAtLoad"] is True
    path = data["EnvironmentVariables"]["PATH"].split(":")
    assert path[0] == str(bin_dir) and "relative/dir" not in path and str(tmp_path / "gone") not in path
    assert path.count("/usr/bin") == 1 and "/sbin" in path
    assert data["StandardOutPath"].endswith("Library/Logs/ai-bridge.log")
    assert coord.find_launchd_job(cfg, agents)["label"] == "local.ai-bridge"
    assert "launchctl bootstrap" in capsys.readouterr().out  # restart=False: tells the user instead


def test_init_never_replaces_a_launch_agent_that_runs_another_config(tmp_path, capsys):
    repo, cfg = _project_and_config(tmp_path)
    agents = tmp_path / "LaunchAgents"
    plist = _agent(agents, tmp_path / "other.yaml", "/usr/bin:/bin")
    before = plist.read_bytes()
    coord.run_init(cfg, str(repo), setup_cmd="", verify_cmd="true", yes=True, agents_dir=agents, restart=False)
    assert plist.read_bytes() == before
    assert "ไม่สร้างใหม่" in capsys.readouterr().out


def test_protected_folders(tmp_path):
    home = tmp_path / "home"
    assert coord.in_protected_folder(home / "Desktop" / "proj", home)
    assert coord.in_protected_folder(home / "Library/CloudStorage/x/My Drive", home)
    assert not coord.in_protected_folder(home / "code" / "Desktop", home)
    assert not coord.in_protected_folder(home / "DesktopStuff", home)
