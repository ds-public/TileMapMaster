import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from PIL import Image
import pytest

from tile_map_master import bootstrap

ROOT = Path(__file__).resolve().parents[2]
SYSTEM = os.environ.get("SystemRoot", r"C:\Windows")


def launch(name, *args, folder=ROOT, **env):
    command = [os.path.join(SYSTEM, "System32", "cmd.exe"), "/d", "/c", str(folder / name), *args]
    return subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, env=os.environ | env, timeout=60)


def test_cli_does_not_load_qt():
    code = ("import sys; from tile_map_master.cli import execute; execute(['capabilities']);"
            "print([m for m in sys.modules if m.startswith('PySide6')])")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=ROOT, text=True)
    assert done.stdout.strip() == "[]"


def test_wrapper_passes_arguments_and_status():
    path = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    done = launch("tmm.bat", "version", "--json", PATH=path)
    assert done.returncode == 0 and json.loads(done.stdout)["command"] == "version"
    assert launch("tmm.bat", "bogus", PATH=path).returncode == 2


@pytest.mark.parametrize("name", ["tmm.bat", "tmm-gui.bat"])
def test_wrapper_without_python(name, tmp_path):
    """仮想環境も PATH の Python もない場所では、導入方法を表示する。"""
    (tmp_path / "tools").mkdir()
    for file in (name, "tools/find_python.ps1"):
        shutil.copy(ROOT / file, tmp_path / file)
    done = launch(name, "version", folder=tmp_path, PATH=os.path.join(SYSTEM, "System32"))
    assert done.returncode == 9009 and (done.stdout == b"" or name == "tmm-gui.bat")
    assert b"Python" in done.stderr or b"python" in done.stderr


def test_double_click_launcher(tmp_path):
    """仮想環境の Python を使い、起動できなければ理由を表示する。空白、括弧、日本語を含む場所でも動く。"""
    folder = tmp_path / "道具 (1) & a"
    scripts = folder / ".venv" / "Scripts"
    scripts.mkdir(parents=True)
    shutil.copy(ROOT / "tmm-gui.bat", folder)
    # 仮想環境の代わりに、元の Python へ転送する実行ファイルと設定を置く。
    for name in ("python.exe", "pythonw.exe"):
        shutil.copy(Path(sys.executable).parent / name, scripts)
    shutil.copy(Path(sys.prefix) / "pyvenv.cfg", folder / ".venv")
    package = folder / "tile_map_master" / "gui"
    package.mkdir(parents=True)
    for place in (package.parent, package):
        (place / "__init__.py").touch()
    log = package / "log.txt"
    record = "import pathlib, sys; pathlib.Path(__file__).with_name('log.txt').open('a').write(repr(sys.argv[1:]) + '\\n')\n"

    def run(code, *args):
        (package / "__main__.py").write_text(record + code, "utf-8")
        return subprocess.run(["cmd.exe", "/d", "/c", r".\tmm-gui.bat", *args], cwd=folder, capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=60)
    failed = run("sys.stderr.write('reason'); sys.exit(1)")
    assert failed.returncode == 1 and b"reason" in failed.stderr
    assert log.read_text() == "['--check']\n"
    assert run("", "Demo").returncode == 0
    limit = time.monotonic() + 20
    while log.read_text().count("\n") < 3 and time.monotonic() < limit:
        time.sleep(0.1)
    assert log.read_text().splitlines()[1:] == ["['--check']", "['Demo']"]


@pytest.mark.parametrize("name", ["tmm.bat", "tmm-gui.bat", "setup.bat"])
def test_batch_files_use_crlf(name):
    """ラベルを含むバッチは、LF だけだと正しく動かない場合がある。"""
    data = (ROOT / name).read_bytes()
    assert data.isascii() and data.count(b"\n") == data.count(b"\r\n")


def test_tool_is_not_replaced_by_files_in_current_folder(tmp_path):
    (tmp_path / "json.py").write_text("raise SystemExit(77)", "utf-8")
    command = ["cmd.exe", "/d", "/c", str(ROOT / "tmm.bat"), "version", "--json"]
    done = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=60)
    assert done.returncode == 0 and json.loads(done.stdout)["success"]


def test_old_python_is_explained(monkeypatch):
    monkeypatch.setattr(bootstrap.sys, "version_info", (3, 14, 0))
    assert "3.15 以上" in bootstrap.obstacle(())


def test_missing_package_is_explained(monkeypatch, capsys):
    monkeypatch.setattr(bootstrap, "SHARED", ("no_such_package",))
    monkeypatch.setattr(bootstrap.sys, "argv", ["tmm", "version", "--json"])
    assert bootstrap.main() == 1
    output = capsys.readouterr()
    assert json.loads(output.out)["errors"][0]["code"] == "MISSING_DEPENDENCY"
    assert "setup.bat" in output.err


def test_application_icon():
    """窓に付属のアイコンを使い、タスクバーでは Python と別のアプリとして扱わせる。"""
    code = """
import ctypes, sys
from PySide6.QtGui import QImage
from tile_map_master import bootstrap
from tile_map_master.gui import start

def begin(window, *names):
    size = QImage(str(bootstrap.ICON)).size()
    shown = window.windowIcon().pixmap(size, 1.0).toImage().convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
    print(not shown.isNull() and shown == QImage(str(bootstrap.ICON)).convertToFormat(shown.format()))
    name = ctypes.c_wchar_p()
    ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(name))
    print(name.value)
    return False

start.begin = begin
sys.argv = ["gui"]
sys.exit(bootstrap.gui_main())
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=ROOT, text=True, timeout=60,
                          env=os.environ | dict(QT_QPA_PLATFORM="offscreen"))
    assert done.returncode == 0 and done.stdout.split() == ["True", "TileMapMaster.Gui"], done.stderr


def test_shortcut_icon_matches():
    """ショートカット用の .ico は、アプリのアイコンと同じ絵で、大きく表示しても粗くならない寸法を持つ。"""
    icon = Image.open(bootstrap.ICON.with_suffix(".ico"))
    assert {(size, size) for size in (16, 24, 32, 48, 64, 96, 128, 256)} == icon.info["sizes"]
    source = Image.open(bootstrap.ICON).convert("RGBA")
    for scale in (1, 2, 8):
        size = (source.width * scale, source.height * scale)
        shown = icon.ico.getimage(size).convert("RGBA")
        assert shown.tobytes() == source.resize(size, Image.Resampling.NEAREST).tobytes()
