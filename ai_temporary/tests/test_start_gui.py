"""プロジェクトの管理ファイルと、選択画面。"""

from datetime import datetime, timezone
import json
import shutil

import pytest

pytest.importorskip("pytestqt")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from tile_map_master.adapters import project, settings
from tile_map_master.application.saving import create_project
from tile_map_master.cli import execute
from tile_map_master.core.problem import Problem
from tile_map_master.gui import start
from tile_map_master.gui.window import Window


def make(folder, name="森", memo=""):
    create_project(folder, 16, name, memo=memo)
    settings.remember(folder)
    return folder


def management(root):
    return json.loads((root / project.project_file(root)).read_bytes())


def rewrite(root, **items):
    path = root / project.project_file(root)
    path.write_text(json.dumps(management(root) | items, ensure_ascii=False), encoding="utf-8")


# ---- 管理ファイル


def test_name_of_the_management_file(tmp_path):
    root = make(tmp_path / "Game", memo="説明")
    assert [p.name for p in root.iterdir() if p.is_file()] == ["Game.tmm.json"]
    assert management(root) | dict(savedAt="") == dict(
        type="TileMapProject", formatVersion=1, displayName="森", memo="説明", savedAt="", chipSize=16)
    # フォルダの名前を変えても、1 つだけなら使える。
    moved = root.rename(tmp_path / "Renamed")
    assert project.project_file(moved) == "Game.tmm.json" and project.find_project(moved) == moved
    shutil.copy(moved / "Game.tmm.json", moved / "Other.tmm.json")
    with pytest.raises(Problem, match="複数"):
        project.project_file(moved)
    (moved / "Other.tmm.json").rename(moved / "Renamed.tmm.json")
    assert project.project_file(moved) == "Renamed.tmm.json"


def test_former_file_is_renamed_when_saved(sandbox):
    root = sandbox.root
    (root / "プロジェクト.tmm.json").unlink()
    former = sandbox.put("../../" + project.LEGACY, sandbox.head("TileMapProject", displayName="古い", chipSize=8))
    assert project.find_project(root) == root and project.Project(root).definition["displayName"] == "古い"
    before = datetime.now(timezone.utc).replace(microsecond=0)
    assert execute(["create", "Other", "--width", "1", "--height", "1", "--colors", "4", "--project", str(root)])["success"]
    assert not former.exists() and management(root)["displayName"] == "古い" and project.saved_at(root) >= before


def test_every_save_leaves_the_time(sandbox):
    root = sandbox.root
    for command in (["duplicate", "Demo", "--to", "Copy"], ["rename", "Copy", "--to", "Next"], ["delete", "Next", "--confirm"],
                    ["set-project", "--display-name", "名前", "--memo", "説明"]):
        sandbox.age()
        assert execute([*command, "--project", str(root)])["success"]
        assert management(root)["savedAt"] > "2026-01-02T03:04:05Z", command
    listed = execute(["list", "--project", str(root)])["data"]
    assert (listed["displayName"], listed["memo"], listed["savedAt"]) == ("名前", "説明", management(root)["savedAt"])
    assert execute(["set-project", "--project", str(root)])["exitCode"] == 2
    assert execute(["set-project", "--memo", "あ" * 1001, "--project", str(root)])["exitCode"] == 3


# ---- 一覧


def test_list_keeps_only_usable_projects(tmp_path):
    good, gone, empty, broken = (make(tmp_path / name) for name in ("good", "gone", "empty", "broken"))
    shutil.rmtree(gone)
    (empty / "empty.tmm.json").unlink()
    (broken / "broken.tmm.json").write_text("{")
    away = next(f"{letter}:\\Game" for letter in "QRSTUVWXYZ" if not start.Path(f"{letter}:\\").exists())
    settings.remember(away)
    assert start.existing() == [away, str(good)] == settings.recent()
    assert start.examine(away).problem == "見つかりません"
    rewrite(good, savedAt="2026-12-25T00:00:00Z")
    assert start.examine(good).saved == datetime(2026, 12, 25, tzinfo=timezone.utc)
    rewrite(good, savedAt="2026-99-99T00:00:00Z")
    assert start.examine(good).problem


@pytest.fixture
def dialog(qtbot, tmp_path):
    make(tmp_path / "one", "一", "最初の行\n<b>次</b>")
    make(tmp_path / "two", "二", "\n".join(map(str, range(20))))
    dialog = start.Start(start.existing())
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def test_rows(dialog, tmp_path):
    two, one = (dialog.rows.item(i) for i in range(2))
    assert [row.data(start.PARTS)[0] for row in (two, one)] == ["二", "一"] and dialog.path == str(tmp_path / "two")
    assert "<b>次" in one.toolTip() and len(two.toolTip().splitlines()) == start.MEMO_LINES + 1 and "…" in two.toolTip()
    assert two.data(start.PARTS)[1].startswith("保存 20")
    dialog.rows.setCurrentRow(1)
    assert dialog.path == str(tmp_path / "one")
    actions = dialog.menu(one).actions()
    assert not any(action.icon().isNull() for action in actions)
    texts = [action.text() for action in actions]
    assert texts[1:] == ["プロジェクトの表示名を設定", "リストからプロジェクトを削除"]
    dialog.remove(str(tmp_path / "one"))
    assert settings.recent() == dialog.names() == [str(tmp_path / "two")] and (tmp_path / "one/one.tmm.json").exists()


def test_rename_from_the_list(dialog, tmp_path, monkeypatch):
    def fill(opened):
        opened.name.setText(" 新しい名前 ")
        opened.memo.setPlainText("あ" * 1001)
        assert not opened.accept_button.isEnabled() and "1001" in opened.notice.text()
        opened.memo.setPlainText("新しい説明")
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(start.Describe, "exec", fill)
    dialog.rename(str(tmp_path / "one"))
    assert (management(tmp_path / "one")["displayName"], management(tmp_path / "one")["memo"]) == ("新しい名前", "新しい説明")
    assert dialog.path == str(tmp_path / "one") and dialog.rows.currentItem().data(start.FOUND).name == "新しい名前"


def test_create_and_browse(dialog, tmp_path, monkeypatch):
    def fill(opened):
        opened.name.setText("新作")
        for folder in ("日本語", "con", "one", ""):
            opened.folder.setText(folder)
            assert not opened.accept_button.isEnabled()
        opened.folder.setText("New_1")
        opened.size.setCurrentText("32 px")
        opened.finish()
        return opened.result()
    monkeypatch.setattr(start.NewProject, "exec", fill)
    monkeypatch.setattr(start.FileDialog, "getExistingDirectory", lambda parent, title, place: str(tmp_path))
    dialog.create()
    assert dialog.path == str(tmp_path / "New_1") and dialog.result() == QDialog.DialogCode.Accepted
    assert management(tmp_path / "New_1")["chipSize"] == 32
    picked = tmp_path / "New_1/New_1.tmm.json"
    monkeypatch.setattr(start.FileDialog, "getOpenFileName", lambda *args: (str(picked), ""))
    dialog.path = None
    dialog.browse()
    assert dialog.path == str(tmp_path / "New_1")
    # 以前の版のプロジェクトは、1 つ下のフォルダのファイルを選ぶ。
    former = tmp_path / "New_1" / project.LEGACY
    picked.rename(former)
    picked = former
    dialog.browse()
    assert dialog.path == str(tmp_path / "New_1")
    former.write_text("{")
    dialog.path = None
    dialog.browse()
    assert dialog.path is None and "開けません" in dialog.notice.text()


# ---- 起動


def test_begin(qtbot, tmp_path, monkeypatch):
    one, two = make(tmp_path / "one"), make(tmp_path / "two")
    asked, answers = [], []

    def choose(parent=None, notice="", **options):
        asked.append(notice)
        return answers.pop(0)
    monkeypatch.setattr(start, "choose", choose)
    window = Window()
    qtbot.addWidget(window)
    window.watch.stop()
    answers += [None]
    assert not start.begin(window) and not window.isVisible() and asked == [""]
    answers += [str(one)]
    assert start.begin(window) and window.space.project.root == one and window.isVisible()
    settings.save(autoOpen=True)
    settings.remember(two)
    assert start.begin(window) and window.space.project.root == two and len(asked) == 2
    # 開けなければ、理由を添えて選び直す。
    (two / "two.tmm.json").unlink()
    answers += [str(one)]
    assert start.begin(window) and "管理ファイルがありません" in asked[-1] and window.space.project.root == one
    answers += [None]
    assert not start.begin(window, str(two)) and str(two) in asked[-1]


def test_open_project_is_renamed_on_the_screen(qtbot, sandbox, monkeypatch):
    window = Window()
    qtbot.addWidget(window)
    window.watch.stop()
    window.open_project(sandbox.root)
    monkeypatch.setattr(start.Describe, "exec", lambda self: self.name.setText("改名") or True)
    # 未保存の変更がある間も変えられ、未保存の変更は残る。
    window.open_map("Demo")
    window.perform([dict(op="SetMap", displayName="未保存")])

    def show(dialog):
        assert "開いています" in dialog.rows.item(0).data(start.PARTS)[0]
        dialog.rename(str(sandbox.root))
        assert not dialog.notice.text()
        return False
    monkeypatch.setattr(start.Start, "exec", show)
    window.open()
    assert window.windowTitle().startswith("改名　") and management(sandbox.root)["displayName"] == "改名"
    assert "改名" in window.home.title.text() and window.tab.session.dirty
    assert window.home.title.textFormat() == Qt.TextFormat.PlainText
    window.tab.session.discard()
