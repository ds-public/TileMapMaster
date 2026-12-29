"""AI の応答の終了時に、フックから画面の操作を戻す処理を確かめる。"""

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from tile_map_master import system_folder
from tile_map_master.adapters import work, working

ROOT = Path(__file__).resolve().parents[2]


def hooks(name):
    """設定にある {イベント: (コマンド, 制限時間)} を返す。"""
    found = {}
    for event, groups in json.loads((ROOT / name).read_text("utf-8"))["hooks"].items():
        (hook,) = [hook for group in groups for hook in group["hooks"]]
        found[event] = hook["command"], hook["timeout"]
    return found


CLAUDE = hooks(".claude/settings.json")


def bash():
    git = shutil.which("git")
    for folder in Path(git).resolve().parents if git else ():
        if (folder / "bin" / "bash.exe").is_file():
            return str(folder / "bin" / "bash.exe")
    pytest.skip("Git Bash がない")


@pytest.fixture
def projects(tmp_path, monkeypatch):
    """AI が作業を始めたままの、2 つのプロジェクト。"""
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    roots = [tmp_path / "一つ目 #1", tmp_path / "二つ目"]
    for root in roots:
        root.mkdir()
        work.begin(root, "作業中")
    return roots


def log():
    return (system_folder.system_folder() / "end_work.log").read_text("utf-8").splitlines()


@pytest.mark.parametrize("event", CLAUDE)
def test_claude_hooks(projects, monkeypatch, tmp_path, event):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(ROOT))
    command, timeout = CLAUDE[event]
    done = subprocess.run([bash(), "-c", command], cwd=tmp_path, input=b"{}", capture_output=True, timeout=timeout)
    # 標準出力は、AI のアプリが結果として読むことがある。
    assert done.returncode == 0 and done.stdout == b"", done.stderr
    assert [work.read(root).state for root in projects] == ["idle", "idle"] and working.roots() == []
    lines = log()
    assert len(lines) == 2 and all(f" claude {event} " in line and line.endswith(" OK") for line in lines)


def test_events():
    """応答の終了、API のエラーによる中断、セッションの終了を扱う。"""
    assert set(CLAUDE) == {"Stop", "StopFailure", "SessionEnd"}


def test_working_projects(projects):
    """終えたプロジェクトと、なくなったプロジェクトは、控えに残さない。"""
    first, second = projects
    assert set(working.roots()) == {first.resolve(), second.resolve()}
    work.end(first)
    assert working.roots() == [second.resolve()]
    shutil.rmtree(second)
    assert working.roots() == [] and not list(working.folder().iterdir())


def test_failure_is_reported(projects):
    """1 つで失敗しても、ほかは戻す。AI に続けさせる意味になる 2 は返さない。"""
    broken, other = projects
    path = broken / work.FILE
    path.unlink()
    path.mkdir()
    (path / "x").write_text("")
    done = subprocess.run([str(ROOT / "tools" / "end_work.bat"), "claude", "Stop"], capture_output=True)
    assert done.returncode == 1 and done.stdout == b"" and done.stderr
    assert work.read(other).state == "idle"
    assert sorted(line.endswith(" OK") for line in log()) == [False, True]
