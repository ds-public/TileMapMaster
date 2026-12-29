"""GUI の管理機能。デプロイ、入力元、保存履歴、自動復旧、検証と移動、処理の中止、個人設定を確かめる。"""

import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtWidgets import QApplication

from tile_map_master.adapters import autosaves, history, settings
from tile_map_master.application.session import whole
from tile_map_master.core import progress
from tile_map_master.core.problem import Problem, Problems
from tile_map_master.gui import sheet
from tile_map_master.gui.dialogs import Busy, DeployDialog, Listing
from tile_map_master.gui.widgets import picture

from test_gui import CTRL, Driver, blank, gui  # noqa: F401
from test_saving import tree

ROOT = Path(__file__).resolve().parents[2]
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def manage(gui):  # noqa: F811
    """steps の先頭の関数にダイアログを渡す。なければ閉じる。"""
    gui.steps, gui.dialogs = [], []

    def opened(dialog, editing=False):
        gui.dialogs.append(dialog)
        if gui.steps:
            gui.steps.pop(0)(dialog)
        return bool(dialog.result())
    gui.window.open_dialog = opened
    return gui


def texts(dialog):
    return [dialog.list.item(n).text() for n in range(dialog.list.count())]


def pick(row, button=0):
    def run(dialog):
        dialog.list.setCurrentRow(row)
        assert dialog.buttons[button].isEnabled(), dialog.buttons[button].toolTip()
        dialog.buttons[button].click()
    return run


def stash(gui):  # noqa: F811
    """自動退避を実行し、書き終えるまで待つ。"""
    gui.window.autosave()
    gui.qtbot.waitUntil(lambda: gui.window.saving is None)


def saved(gui):  # noqa: F811
    return [item["id"] for _, item in autosaves.listing(gui.sandbox.root)]


def message(gui):  # noqa: F811
    return gui.window.statusBar().currentMessage()


# ---- デプロイ


def test_deploy(manage, sandbox):
    window = manage.window
    assert window.output_label.text() == "未出力"
    manage.steps = [lambda d: (d.verify.setChecked(True), d.accept())]
    manage.key(Qt.Key.Key_D, CTRL | SHIFT)
    dialog = manage.dialogs[0]
    assert isinstance(dialog, DeployDialog) and "属性 2 件" in dialog.counts.text() and dialog.atlas.text() == "24×24 px"
    assert "描き比べ" in message(manage) and window.output_label.text() == "出力は最新"
    # CLI での出力と同じ内容になる。
    files = tree(sandbox.map / "Output")
    again = manage.cli("deploy", "Demo")
    assert again["success"] and not again["data"]["changed"] and tree(sandbox.map / "Output") == files
    manage.drag((0, 0))
    manage.key(Qt.Key.Key_S, CTRL)
    assert window.output_label.text() == "出力が古い"


def test_deploy_adds_numbers(manage, sandbox):
    """番号のない以前のデータをデプロイしても、開いているマップは読み直されず、続けて編集できる。"""
    window = manage.window
    for name in ("grass", "soil"):
        sandbox.change(f"Attributes/{name}.json", index=None)
    session = manage.tab.session
    session.load()
    window.refresh()
    data = manage.data
    assert session.data.unnumbered == {"grass", "soil"} and not session.dirty
    manage.steps = [lambda d: d.accept()]
    window.deploy()
    assert window.output_state()["upToDate"] and window.output_label.text() == "出力は最新"
    window.check_outside()
    assert manage.tab.session.data.attributes is data.attributes and not session.saved.unnumbered
    manage.drag((0, 0))
    manage.key(Qt.Key.Key_S, CTRL)
    assert not session.dirty and sandbox.read("Attributes/grass.json")["index"] == 1


def test_deploy_size_mode(manage):
    def change(dialog):
        dialog.mode.setCurrentIndex(1)
        assert dialog.atlas.text() == "32×16 px"
        dialog.accept()
    manage.steps = [change]
    manage.window.deploy()
    assert manage.cli("deploy", "Demo", "--size-mode", "power-of-two", "--dry-run")["data"]["changed"] is False


@pytest.mark.parametrize("answer", ["保存して続ける", "中止"])
def test_deploy_with_unsaved_changes(manage, answer):
    manage.drag((0, 0))
    manage.answers, manage.steps = [answer], [lambda d: d.accept()]
    manage.window.deploy()
    done = answer != "中止"
    assert manage.tab.session.dirty != done and manage.window.output_state()["exists"] == done


def test_deploy_keeps_other_maps_dirty(manage):
    """他のマップが未保存で、この GUI が編集権を持っていてもデプロイできる。"""
    window = manage.window
    assert manage.cli("duplicate", "Demo", "--to", "Other")["success"]
    manage.drag((0, 0))
    window.open_map("Other")
    manage.steps = [lambda d: d.accept()]
    window.deploy()
    assert window.output_state()["upToDate"] and window.space.holding and not manage.cli("save", "Other")["success"]


def test_deploy_over_foreign_files(manage, sandbox):
    output = sandbox.map / "Output" / "Demo" / "Map.json"
    manage.steps = [lambda d: d.accept()]
    manage.window.deploy()
    output.write_bytes(b"changed")
    manage.steps, manage.answers = [lambda d: d.accept()] * 2, ["キャンセル", "置き換えてデプロイ"]
    manage.window.deploy()
    assert "1 件" in manage.dialogs[-1].warnings.item(0).text() and output.read_bytes() == b"changed"
    assert manage.asked[-1][0] == "出力先の上書き" and "--confirm" not in str(manage.asked)
    manage.window.deploy()
    assert output.read_bytes() != b"changed"


# ---- プレビューの入力元


def test_preview_source(manage, sandbox):
    window = manage.window
    window.show_preview()
    bar = window.player.source
    bar.setCurrentIndex(1)
    bar.activated.emit(1)
    assert "出力データがない" in window.player.banner.text() and window.player.banner.isVisible()
    plain = window.preview.render(200, 120).copy()
    manage.steps = [lambda d: d.accept()]
    window.deploy()
    assert not window.player.banner.isVisible() and (window.preview.render(200, 120) == plain).all()
    assert window.preview.renderer.scene is manage.tab.output[1]
    # 未保存の変更は、出力データの表示には出ない。保存すると、古いことを知らせる。
    window.perform([dict(op="FillRect", layer=0, rect=[0, 0, 6, 4], attribute="grass")])
    assert (window.preview.render(200, 120) == plain).all() and not window.player.banner.isVisible()
    window.save_tabs([manage.tab])
    assert "出力後に制作データが変更されています" in window.player.banner.text()
    assert (window.preview.render(200, 120) == plain).all()
    window.set_source("authoring")
    assert not window.player.banner.isVisible() and not (window.preview.render(200, 120) == plain).all()
    # 壊れた出力は、理由を示して制作データを表示する。
    (sandbox.map / "Output" / "Demo" / "Map.json").write_bytes(b"{")
    window.set_source("deployed")
    assert "読み込めない" in window.player.banner.text() and manage.tab.output[1] is None
    window.set_source("authoring")
    assert not window.player.banner.isVisible()


def test_preview_follows_outside_deploy(manage):
    window = manage.window
    window.show_preview()
    window.set_source("deployed")
    assert manage.cli("deploy", "Demo")["success"]
    window.check_outside()
    assert not window.player.banner.isVisible() and window.output_label.text() == "出力は最新"


# ---- 保存履歴


def test_history(manage, sandbox):
    before = tree(sandbox.map)
    manage.drag((0, 0))
    manage.key(Qt.Key.Key_S, CTRL)
    after = tree(sandbox.map)
    manage.answers = ["キャンセル", "戻す"]
    manage.steps = [pick(0), pick(0), lambda d: None]
    manage.window.show_history()
    assert "GUI" in texts(manage.dialogs[0])[0] and not manage.dialogs[0].buttons[1].isEnabled()
    assert tree(sandbox.map) == before and "取り消し済み" in texts(manage.dialogs[-1])[0]
    assert manage.grid()[0][0] == "" and not manage.tab.session.undo_stack
    manage.steps = [pick(0, 1)]
    manage.window.show_history()
    assert tree(sandbox.map) == after and manage.grid()[0][0] == "soil"


def test_history_needs_saved_state(manage):
    manage.drag((0, 0))
    manage.key(Qt.Key.Key_S, CTRL)
    manage.drag((1, 0))
    manage.window.show_history()
    button = manage.dialogs[0].buttons[0]
    assert not button.isEnabled() and "未保存" in button.toolTip()


# ---- 自動復旧


def test_autosave(manage, sandbox):
    window, before = manage.window, tree(sandbox.map)
    stash(manage)
    assert not saved(manage)
    manage.drag((0, 0))
    stash(manage)
    stash(manage)
    # 変更がなければ、同じ内容を重ねて残さない。
    assert len(saved(manage)) == 1 and tree(sandbox.map) == before
    for x in range(1, 5):
        manage.drag((x, 0))
        stash(manage)
    assert len(saved(manage)) == 3
    manage.key(Qt.Key.Key_S, CTRL)
    assert not saved(manage)
    manage.drag((0, 1))
    stash(manage)
    manage.key(Qt.Key.Key_Z, CTRL)
    stash(manage)
    assert not saved(manage) and not window.space.holding


def test_saving_during_autosave(manage):
    """退避の準備中に保存したら、古い内容を退避しない。"""
    manage.drag((0, 0))
    manage.window.autosave()
    manage.key(Qt.Key.Key_S, CTRL)
    manage.qtbot.waitUntil(lambda: manage.window.saving is None)
    assert not saved(manage) and not manage.tab.session.dirty


def test_autosave_once_per_turn(manage):
    """退避の途中で編集しても、同じマップの退避は次の周期まで行わない。他のマップは続けて退避する。"""
    window = manage.window
    assert manage.cli("duplicate", "Demo", "--to", "Other")["success"]
    manage.drag((0, 0))
    window.open_map("Other")
    window.perform([dict(op="SetMap", displayName="2")])
    window.autosave()
    window.perform([dict(op="SetMap", displayName="3")])
    window.opened[0].session.perform([dict(op="SetMap", displayName="4")])
    manage.qtbot.waitUntil(lambda: window.saving is None)
    assert len(saved(manage)) == 2
    stash(manage)
    assert len(saved(manage)) >= 3


def test_quit_during_autosave(manage):
    manage.drag((0, 0))
    manage.window.autosave()
    manage.answers = ["破棄"]
    assert manage.window.close()
    manage.qtbot.waitUntil(lambda: manage.window.saving is None)
    assert not saved(manage)


def test_discarding_removes_autosaves(manage):
    manage.drag((0, 0))
    stash(manage)
    manage.answers = ["破棄"]
    manage.key(Qt.Key.Key_W, CTRL)
    assert not manage.window.opened and not saved(manage)


def reopen(gui, steps, answers=()):  # noqa: F811
    """プロジェクトを開き直し、自動復旧の画面に答える。"""
    root, window = gui.sandbox.root, gui.window
    for tab in list(window.opened):
        window.drop(tab)
    window.space = None
    gui.steps, gui.answers, gui.dialogs = list(steps), list(answers), []
    window.open_project(root)


def leave_autosave(gui, sandbox, name="Demo"):  # noqa: F811
    """強制終了した後と同じ状態を作る。"""
    gui.window.perform([dict(op="FillRect", layer=0, rect=[0, 0, 3, 1], attribute="soil")])
    files, base = whole(gui.data), gui.tab.session.saved.revision
    gui.key(Qt.Key.Key_Z, CTRL)
    return autosaves.write(sandbox.root, name, files, base), files


def test_recovery(manage, sandbox):
    before = tree(sandbox.map)
    _, files = leave_autosave(manage, sandbox)
    reopen(manage, [lambda d: None])
    assert isinstance(manage.dialogs[0], Listing) and len(saved(manage)) == 1
    reopen(manage, [pick(0)])
    assert manage.tab.session.dirty and whole(manage.data) == files and tree(sandbox.map) == before
    assert len(saved(manage)) == 1 and len(manage.dialogs) == 1
    manage.key(Qt.Key.Key_Z, CTRL)
    assert not manage.tab.session.dirty
    manage.key(Qt.Key.Key_Y, CTRL)
    manage.key(Qt.Key.Key_S, CTRL)
    assert not saved(manage) and manage.cli("validate", "Demo")["success"]


def test_recovery_after_change(manage, sandbox):
    leave_autosave(manage, sandbox)
    manage.qtbot.wait(50)
    sandbox.change("Attributes/grass.json", name="外部")
    # 退避した後に保存されていれば、開いたときには尋ねず、メニューから選べる。
    reopen(manage, [])
    assert not manage.dialogs and len(saved(manage)) == 1
    manage.steps, manage.answers = [pick(0, 1), pick(0, 1)], ["キャンセル", "破棄"]
    manage.window.show_recovery()
    assert "正式データが変更" in texts(manage.dialogs[0])[0] and not saved(manage)


def test_recovery_of_removed_map(manage, sandbox):
    leave_autosave(manage, sandbox, "Gone")
    reopen(manage, [lambda d: None])
    dialog = manage.dialogs[0]
    assert not dialog.buttons[0].isEnabled() and dialog.buttons[1].isEnabled()


def test_recovery_of_broken_data(manage, sandbox):
    _, files = leave_autosave(manage, sandbox)
    for token in saved(manage):
        autosaves.discard(sandbox.root, "Demo", token)
    autosaves.write(sandbox.root, "Demo", files | {"Attributes/soil.json": b"{}"}, "")
    reopen(manage, [pick(0), pick(0, 1)], ["閉じる", "破棄"])
    assert not manage.tab.session.dirty and ("エラー" in [title for title, _ in manage.asked]) and not saved(manage)


CRASH = '''
import sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from tile_map_master.gui.window import Window
app = QApplication([])
window = Window()
window.show()
window.open_project(Path(sys.argv[1]))
window.open_map("Demo")
window.perform([dict(op="FillRect", layer=0, rect=[0, 0, 3, 1], attribute="soil")])
window.saver.start(100)
def check():
    if window.tab.session.stashes:
        print("READY", flush=True)
timer = QTimer(interval=50)
timer.timeout.connect(check)
timer.start()
app.exec()
'''


def test_recovery_after_kill(manage, sandbox):
    """実際の GUI を強制終了しても、退避した変更を復元できる。"""
    reopen(manage, [])
    process = subprocess.Popen([sys.executable, "-c", CRASH, str(sandbox.root)], cwd=ROOT, stdout=subprocess.PIPE,
                               env=os.environ | dict(QT_QPA_PLATFORM="offscreen"), text=True)
    try:
        assert process.stdout.readline().strip() == "READY"
        # 動いている間は、他の GUI が退避データに触れない。
        reopen(manage, [])
        assert not manage.dialogs
    finally:
        process.kill()
        process.communicate()
    reopen(manage, [pick(0)])
    assert manage.tab.session.dirty and manage.grid(0)[0] == ["soil"] * 3 + [""] * 3


# ---- 検証と移動


def test_validate_and_jump(manage, sandbox):
    window = manage.window
    window.validate()
    assert message(manage) == "問題はありません" and not manage.dialogs
    sandbox.put("Extra.txt", b"x")
    window.validate_all()
    assert "Extra.txt" in texts(manage.dialogs[0])[0]
    assert not manage.dialogs[0].buttons[0].isEnabled() and manage.dialogs[0].buttons[1].isEnabled()


@pytest.mark.parametrize("file, check", [
    ("Attributes/grass.json", lambda w: w.mode == "map" and w.tab.attribute == "grass"),
    ("ChipImages/grass/Elements/grass_1.png", lambda w: w.mode == "image" and w.tab.element == "grass/grass_1"),
    ("ChipImages/grass/Animations/wave.json", lambda w: w.mode == "image" and w.tab.chip == "grass"),
    ("ChipImages/soil/soil.json", lambda w: w.mode == "image" and w.tab.chip == "soil"),
])
def test_targets(manage, file, check):
    window = manage.window
    window.target(Problem("INVALID_VALUE", "試験", file=file))()
    manage.qtbot.wait(20)
    assert check(window) and not manage.asked


def test_target_cell(manage):
    window = manage.window
    window.set_whole(True)
    window.target(Problem("INVALID_VALUE", "試験", file="GridMaps/Layer_1.json", cell=[2, 1]))()
    manage.qtbot.wait(20)
    assert window.mode == "map" and not manage.tab.whole and manage.tab.layer == 1 and tuple(manage.tab.selection) == (2, 1, 1, 1)


def test_target_in_other_map(manage):
    assert manage.cli("duplicate", "Demo", "--to", "Other")["success"]
    manage.window.target(Problem("INVALID_VALUE", "試験", map="Other", file="Attributes/soil.json"))()
    manage.qtbot.wait(20)
    assert manage.tab.session.name == "Other" and manage.tab.attribute == "soil"
    assert manage.window.target(Problem("INVALID_VALUE", "試験", map="None", file="Map.json")) is None
    assert manage.window.target(Problem("INVALID_VALUE", "試験", file="Other.txt")) is None


def test_missing_target(manage):
    manage.window.target(Problem("INVALID_VALUE", "試験", file="Attributes/none.json"))()
    manage.qtbot.wait(20)
    assert "編集中の内容にはありません" in manage.asked[-1][1]


def test_error_dialog_jumps(manage):
    window = manage.window
    items = [Problem("INVALID_VALUE", "試験", file=f"Attributes/{name}.json") for name in ("soil", "grass")]
    manage.answers, manage.steps = ["一覧を表示"], [pick(1)]
    window.report(Problems(items))
    manage.qtbot.wait(20)
    assert manage.tab.attribute == "grass"


def test_uses(manage):
    window = manage.window

    def choose(text):
        return lambda fields: fields["対象"].setCurrentText(text)
    manage.fields, manage.steps = [choose("属性　soil")], [pick(0)]
    window.find_uses()
    manage.qtbot.wait(20)
    assert len(texts(manage.dialogs[-1])) == manage.cli("refs", "Demo", "--attribute", "soil")["data"]["count"] == 8
    assert tuple(manage.tab.selection) == (0, 2, 1, 1)
    window.edit_chip("grass")
    manage.fields = [choose("パレット　forest")]
    window.find_uses()
    assert texts(manage.dialogs[-1]) and "チップ画像 grass" in texts(manage.dialogs[-1])[0]


# ---- 処理の中止


def test_cancel_before_writing(manage, sandbox, monkeypatch):
    """書き込みの準備中に中止すると、正式データも未保存の変更も変わらない。"""
    before = tree(sandbox.map)
    manage.drag((0, 0))
    real, main = progress.check, threading.get_ident()

    def check(fix=False):
        task = getattr(progress._local, "task", None)
        if task and threading.get_ident() != main:
            task.cancel()
        real(fix)
    monkeypatch.setattr(progress, "check", check)
    manage.key(Qt.Key.Key_S, CTRL)
    monkeypatch.undo()
    assert tree(sandbox.map) == before and manage.tab.session.dirty and message(manage) == "中止しました。"
    assert not manage.asked
    manage.key(Qt.Key.Key_S, CTRL)
    assert not manage.tab.session.dirty


def test_cannot_cancel_after_writing_started():
    task = progress.Task()
    with progress.running(task):
        progress.check()
        progress.fix()
        task.cancel()
        progress.check()
    assert not task.cancelled
    progress.check()


def test_busy_dialog_cancels(manage):
    window, seen = manage.window, []

    def run():
        while True:
            progress.check()
            time.sleep(0.01)

    def press():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, Busy):
            seen.append(dialog.button.isVisible())
            timer.stop()
            dialog.button.click()
    timer = QTimer(interval=50)
    timer.timeout.connect(press)
    timer.start()
    with pytest.raises(Problem) as found:
        window.work("試験", run, True)
    assert found.value.code == "CANCELLED" and seen == [True] and not window.busy


# ---- 個人設定


def test_settings(manage):
    window = manage.window

    def change(fields):
        fields["「元に戻す」の上限（回）"].setValue(2)
        fields["保存履歴の上限（世代）"].setValue(1)
        fields["グリッドの色"].setText("#FF0000")
    manage.fields = [change]
    window.edit_settings()
    assert window.canvas.grid_color.name() == "#ff0000" and window.preview.grid_color == "#FFFF0000"
    for x in range(4):
        manage.drag((x, 0))
        manage.key(Qt.Key.Key_S, CTRL) if x < 2 else None
    assert len(manage.tab.session.undo_stack) == 2
    assert manage.cli("history", "Demo")["data"]["count"] == 1
    manage.fields = [lambda fields: fields["グリッドの色"].setText("")]
    window.edit_settings()
    assert settings.grid_color() is None
    manage.fields = [lambda fields: fields["グリッドの色"].setText("red")]
    window.guard(window.edit_settings)
    assert manage.asked[-1][0] == "エラー" and settings.grid_color() is None


def test_backup_interval(manage, sandbox):
    """間隔は「ファイル」で選ぶ。既定は 10 分。無しなら、退避せず、開いた直後にも知らせない。"""
    window = manage.window
    menu = next(a.menu() for a in window.menuBar().actions()[0].menu().actions() if a.text() == "バックアップ間隔")

    def checked():
        return [a.text() for a in menu.actions() if a.isChecked()]
    assert [a.text() for a in menu.actions()] == ["無し", "5 分", "10 分", "30 分", "60 分"] and checked() == ["10 分"]
    assert window.saver.isActive() and window.saver.interval() == 600_000
    for action, minutes in zip(menu.actions()[1:], (5, 10, 30, 60)):
        action.trigger()
        assert window.saver.isActive() and window.saver.interval() == minutes * 60_000 and settings.backup() == minutes
    menu.actions()[0].trigger()
    assert not window.saver.isActive() and checked() == ["無し"] and settings.backup() == 0
    leave_autosave(manage, sandbox)
    reopen(manage, [])
    assert not manage.dialogs and len(saved(manage)) == 1
    menu.actions()[3].trigger()
    reopen(manage, [lambda d: None])
    assert len(manage.dialogs) == 1 and window.saver.interval() == 1_800_000


def test_broken_settings():
    """手で書き換えた不正な値は、既定の値として扱う。"""
    settings.save(undoLimit="a", autosaveMinutes=7, historyGenerations=True, historyMegabytes=None, gridColor=5, window=3)
    assert [settings.number(name) for name in settings.NUMBERS] == [100, 50, 512]
    assert settings.grid_color() is None and settings.backup() == 10 and history.capacity() == 512 << 20


def test_window_placement(manage, qtbot):
    window = manage.window
    window.resize(window.minimumSizeHint().width() + 20, window.height())
    width = window.width()
    assert window.close() and settings.load()["window"]
    other = type(window)()
    qtbot.addWidget(other)
    other.watch.stop()
    # 画面より大きい場合は、Qt が収まる大きさへ直す。
    assert other.width() == min(width, other.screen().availableGeometry().width())


# ---- チップのプレビュー


def test_sheet_columns_and_order():
    assert [sheet.columns_for(size, 4096) for size in (8, 16, 24, 32)] == [64, 32, 16, 16]
    # 枚数が少なければ減らす。
    assert [sheet.columns_for(8, count) for count in (1, 256, 257, 1024, 1025)] == [16, 16, 32, 32, 64]
    tiles = [np.full((32, 32, 4), n + 1, np.uint8) for n in range(17)]
    image = sheet.arranged(tiles, 32, 16)
    assert image.shape == (64, 512, 4)
    assert image[0, 0, 0] == 1 and image[31, 511, 0] == 16 and image[32, 0, 0] == 17 and not image[32:, 32:].any()


def test_sheet_places_match_numbers():
    tile = np.full((8, 8, 4), 255, np.uint8)
    cells, columns = sheet.placed({1: ("a", tile), 4: ("b", tile)}, [("c", tile)], 8)
    # 左上は番号 0 の空。欠番も空け、番号のないものは次の行から置く。
    assert columns == 16 and len(cells) == 17 and not cells[0][1].any()
    assert [cells[n][0] for n in (0, 1, 2, 4, 16)] == ["番号: 0\n空のマス", "a", "番号: 2\n使われていません", "b", "c"]
    assert [n for n, (_, pixels) in enumerate(cells) if pixels is None] == [2, 3, *range(5, 16)]
    assert len(sheet.placed({}, [], 8)[0]) == 1
    # 番号のないものがなければ、最後の番号で終わる。
    assert len(sheet.placed({65535: ("a", tile)}, [], 8)[0]) == 65536


def test_sheet_dialog(manage):
    window = manage.window
    seen = []

    def look(dialog):
        dialog.show()
        view = dialog.sheet
        # 位置が属性の番号になる。使う属性のないチップ画像は、次の行から。
        size, places = manage.data.definition["chipSize"], dict(soil=1, grass=2, alone=16)
        assert view.columns % 16 == 0 and view.scale >= 1 and not dialog.grid.isChecked()
        assert view.scale * view.image.width() <= dialog.area.viewport().width() * view.devicePixelRatioF()
        for name, place in places.items():
            tile = picture(window.chip_tile(name))
            assert view.image.copy(place % 16 * size, place // 16 * size, size, size) == tile
        assert view.image.pixelColor(0, 0).alpha() == 0 and dialog.count == 3
        step = size * view.scale / view.devicePixelRatioF()
        assert view.at(QPointF(step * 1.5, step / 2)) == 1 and view.at(QPointF(step * 1.5, step * 1.5)) is None
        assert [view.tips[n] for n in (0, 1, 2, 3, 16)] == [
            "番号: 0\n空のマス", "ID: soil\n番号: 1", "草\nID: grass\n番号: 2", "", "ID: alone\n番号なし（使う属性がありません）"]
        # 空のマスには市松模様を敷き、何も置かない場所には敷かない。
        shown, wide = view.grab().toImage(), size * view.scale

        def colors(place):
            return {shown.pixelColor(place * wide + x, y).name() for x in range(1, wide) for y in range(1, wide)}
        assert len(colors(0)) == 2 and colors(3) == {sheet.theme.color("window").name()}

        def line():
            return view.grab().toImage().pixelColor(size * view.scale, 1)
        dialog.grid.click()
        assert line() == view.grid_color and settings.chips_grid()
        dialog.grid.click()
        assert line() != view.grid_color and not settings.chips_grid()
        dialog.grid.click()
        # 広げると倍率が上がり、狭めても等倍より小さくしない。
        before = view.scale
        dialog.resize(view.image.width() * (before + 1) + 80, 400)
        assert view.scale > before
        view.fit(10)
        assert view.scale == 1
        seen.append(dialog)
    manage.steps = [look, lambda dialog: seen.append(dialog.grid.isChecked())]
    window.perform([dict(op="CreateChipImage", id="alone")])
    window.sheet_button.click()
    window.sheet_button.click()
    assert len(seen) == 2 and seen[1] is True


def test_sheet_needs_a_map(blank):
    assert not blank.sheet_button.isEnabled()
