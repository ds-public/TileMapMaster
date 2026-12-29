"""ツールのフォルダの外に、情報を残さないことを確認する。"""

import re
import subprocess
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QFileDialog
import pytest
from shiboken6 import delete
from tile_map_master import system_folder
from tile_map_master.adapters import settings
from tile_map_master.gui import qt_dialogs


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "tile_map_master"
WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="Windows のレジストリを使う")


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def test_default_place(monkeypatch):
    monkeypatch.delenv(system_folder.VARIABLE)
    assert system_folder.system_folder() == ROOT / ".system"
    if (ROOT / ".git").exists():
        command = ["git", "check-ignore", ".system/Settings.ini"]
        assert subprocess.run(command, cwd=ROOT, capture_output=True).returncode == 0


def test_source_leaves_nothing_outside():
    """利用者のフォルダやレジストリに書く機能を、直接使わない。以前の保存先を調べる処理だけを例外とする。"""
    for path in SOURCE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert path.name == "qt_dialogs.py" or not re.search(r"\bQ(File|Color|Font)Dialog\b", text), path
        assert path.name in ("qt_dialogs.py", "preferences.py") or not re.search(r"\bQSettings\(", text), path
        assert not re.search(r"gettempdir|mkdtemp|QStandardPaths|expanduser|TemporaryDirectory\((prefix|\))", text), path


@pytest.fixture
def records():
    before = qt_dialogs.read_registry()
    yield before
    qt_dialogs.restore_registry(before)


@WINDOWS
def test_file_dialogs_leave_nothing(application, tmp_path, monkeypatch, records):
    file = tmp_path / "a.json"
    file.write_text("{}")
    # 何もしなければ Qt が書くことを確かめる。書かなくなれば、この処理は要らない
    plain = QFileDialog(None, "", str(tmp_path))
    plain.setOption(QFileDialog.Option.DontUseNativeDialog)
    delete(plain)
    assert qt_dialogs.read_registry() != records
    qt_dialogs.restore_registry(records)

    def choose(dialog):
        dialog.show()
        dialog.selectFile(str(file))
        return 1

    dialog = qt_dialogs.FileDialog
    monkeypatch.setattr(QFileDialog, "exec", choose)
    options = QFileDialog.Option.DontUseNativeDialog
    name, _ = dialog.getOpenFileName(None, "", str(tmp_path), "JSON (*.json)", options=options)
    names, _ = dialog.getOpenFileNames(None, "", str(tmp_path), "JSON (*.json)", options=options)
    assert Path(name) == file and [Path(item) for item in names] == [file]
    seen = []

    def cancel(opened):
        seen.append((Path(opened.directory().path()), Path(opened.selectedFiles()[0]).name if opened.selectedFiles() else ""))
        return 0

    monkeypatch.setattr(QFileDialog, "exec", cancel)
    # 場所を省くと、前に選んだ場所から始める
    assert dialog.getOpenFileName(None, "", "", "*.json") == ("", "") and seen[-1][0] == tmp_path
    assert dialog.getSaveFileName(None, "", "New.json", "*.json") == ("", "") and seen[-1] == (tmp_path, "New.json")
    place = tmp_path.parent
    assert dialog.getSaveFileName(None, "", str(place / "b.json"), "*.json") == ("", "") and seen[-1] == (place, "b.json")
    assert dialog.getExistingDirectory(None, "", str(place)) == "" and seen[-1][0] == place
    assert qt_dialogs.read_registry() == records


@WINDOWS
def test_registry_is_restored_exactly(monkeypatch):
    import winreg

    path = "Software\\TileMapMasterTest"
    monkeypatch.setattr(qt_dialogs, "QT_KEY", path)
    try:
        with qt_dialogs.untouched():
            winreg.CreateKey(winreg.HKEY_CURRENT_USER, path + "\\A\\B").Close()
        assert qt_dialogs.read_registry() == {}
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path + "\\A") as key:
            winreg.SetValueEx(key, "list", 0, winreg.REG_MULTI_SZ, ["x", "y"])
            winreg.SetValueEx(key, "raw", 0, winreg.REG_BINARY, b"\0\1")
            before = qt_dialogs.read_registry()
            with qt_dialogs.untouched():
                winreg.SetValueEx(key, "list", 0, winreg.REG_SZ, "z")
                winreg.DeleteValue(key, "raw")
                winreg.SetValueEx(key, "new", 0, winreg.REG_DWORD, 1)
            assert qt_dialogs.read_registry() == before
    finally:
        qt_dialogs.restore_registry({})


def test_temporary_folder():
    with system_folder.temporary() as folder:
        assert Path(folder).parent == system_folder.system_folder() / "temp"
    assert not Path(folder).exists()


def test_former_settings_are_moved(tmp_path):
    old, new = tmp_path / "AppData/TileMapMaster/Settings.json", tmp_path / "new/Settings.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"undoLimit": 7}')
    settings.move(old, new)
    assert new.read_text() == '{"undoLimit": 7}' and not old.parent.exists()
    old.parent.mkdir()
    old.write_text("{}")
    settings.move(old, new)  # 新しい側にある設定は変えない
    assert new.read_text() == '{"undoLimit": 7}' and not old.parent.exists()
    settings.save(undoLimit=9)
    assert settings.path() == system_folder.system_folder() / "Settings.json" and settings.number("undoLimit") == 9
