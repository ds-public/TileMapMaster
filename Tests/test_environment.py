import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from tile_map_master import bootstrap

ROOT = Path(__file__).resolve().parents[1]
SYSTEM = os.environ.get("SystemRoot", r"C:\Windows")


def launch(name, *args, **env):
    command = [os.path.join(SYSTEM, "System32", "cmd.exe"), "/d", "/c", str(ROOT / name), *args]
    return subprocess.run(command, capture_output=True, env=os.environ | env, timeout=60)


def test_cli_does_not_load_qt():
    code = ("import sys; from tile_map_master.cli import execute; execute(['capabilities']);"
            "print([m for m in sys.modules if m.startswith('PySide6')])")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=ROOT, text=True)
    assert done.stdout.strip() == "[]"


def test_wrapper_passes_arguments_and_status():
    path = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    done = launch("tilemapmaster.cmd", "version", "--json", PATH=path)
    assert done.returncode == 0 and json.loads(done.stdout)["command"] == "version"
    assert launch("tilemapmaster.cmd", "bogus", PATH=path).returncode == 2


@pytest.mark.parametrize("name", ["tilemapmaster.cmd", "tilemapmaster_gui.cmd"])
def test_wrapper_without_python(name):
    done = launch(name, "version", PATH=os.path.join(SYSTEM, "System32"))
    assert done.returncode == 9009 and done.stdout == b""
    assert b"Python" in done.stderr or b"python" in done.stderr


def test_double_click_launcher(tmp_path):
    """仮想環境の Python を使い、起動できなければ理由を表示する。空白、括弧、日本語を含む場所でも動く。"""
    folder = tmp_path / "道具 (1) & a"
    scripts = folder / ".venv" / "Scripts"
    scripts.mkdir(parents=True)
    shutil.copy(ROOT / "TileMapMaster.bat", folder)
    # 仮想環境の代わりに、元の Python へ転送する実行ファイルと設定を置く。
    for name in ("python.exe", "pythonw.exe"):
        shutil.copy(Path(sys.executable).parent / name, scripts)
    shutil.copy(Path(sys.prefix) / "pyvenv.cfg", folder / ".venv")
    record = "import pathlib, sys; pathlib.Path(__file__).with_name('log.txt').open('a').write(repr(sys.argv[1:]) + '\\n')\n"

    def run(code):
        (folder / "tilemapmaster_gui.py").write_text(record + code, "utf-8")
        return subprocess.run(["cmd.exe", "/d", "/c", r".\TileMapMaster.bat"], cwd=folder, capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=60)
    failed = run("sys.stderr.write('reason'); sys.exit(1)")
    assert failed.returncode == 1 and b"reason" in failed.stderr
    log = folder / "log.txt"
    assert log.read_text() == "['--check']\n"
    assert run("").returncode == 0
    limit = time.monotonic() + 20
    while log.read_text().count("\n") < 3 and time.monotonic() < limit:
        time.sleep(0.1)
    assert log.read_text().splitlines()[1:] == ["['--check']", "[]"]


def test_old_python_is_explained(monkeypatch):
    monkeypatch.setattr(bootstrap.sys, "version_info", (3, 14, 0))
    assert "3.15 以上" in bootstrap.obstacle((), "requirements.txt")


def test_missing_package_is_explained(monkeypatch, capsys):
    monkeypatch.setattr(bootstrap, "SHARED", ("no_such_package",))
    monkeypatch.setattr(bootstrap.sys, "argv", ["tilemapmaster.py", "version", "--json"])
    assert bootstrap.main() == 1
    output = capsys.readouterr()
    assert json.loads(output.out)["errors"][0]["code"] == "MISSING_DEPENDENCY"
    assert "pip install -r requirements.txt" in output.err
