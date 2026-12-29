"""AI の作業区間。別のプロセスの CLI と画面の間で、操作を受け渡す。"""

from dataclasses import replace
import json
import os
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tile_map_master.adapters import locking, work, working
from tile_map_master.cli import execute
from tile_map_master.core.problem import Problem
from tile_map_master.gui.window import Window

from test_gui import CTRL, LEFT, blank, gui  # noqa: F401
from test_saving import operations, tree

RUN = "import sys\nfrom tile_map_master.adapters import work\nwork.WAIT = float(sys.argv.pop(1))\n" \
      "from tile_map_master.cli import run\nsys.exit(run(sys.argv[1:]))"
RENAME = operations([dict(op="SetMap", displayName="AI")])


def call(root, *args):
    return execute([*map(str, args), "--project", str(root)])


def ask(gui, *args, wait=60):  # noqa: F811
    """別のプロセスで実行し、画面を動かしながら終わるのを待つ。"""
    process = subprocess.Popen([sys.executable, "-c", RUN, str(wait), *args, "--json", "--project", str(gui.sandbox.root)],
                               stdout=subprocess.PIPE, env=os.environ)
    gui.qtbot.waitUntil(lambda: process.poll() is not None, timeout=30000)
    return json.loads(process.communicate()[0])


def begin(gui, text="足場を追加"):  # noqa: F811
    return ask(gui, "work", "begin", text)


def back(gui):  # noqa: F811
    gui.qtbot.waitUntil(lambda: not gui.window.work_lock.suspended, timeout=5000)


def age(root, seconds):
    with work._state(root):
        work._save(root, replace(work._load(root), updated=time.time() - seconds))


@pytest.fixture
def file(tmp_path):
    path = tmp_path / "Operations.json"
    path.write_bytes(RENAME)
    return path


def test_without_screen(sandbox, file):
    root = sandbox.root
    assert call(root, "work", "status")["data"] == dict(state="idle", text="", screenOpen=False, elapsedSeconds=0)
    assert call(root, "work", "end")["data"]["ended"] is False
    data = call(root, "work", "begin", "一")["data"]
    assert (data["state"], data["text"], data["screenOpen"]) == ("active", "一", False)
    assert working.roots() == [root.resolve()]
    assert call(root, "work", "begin", "二")["data"]["text"] == "二"
    assert call(root, "apply", "Demo", "--input", file)["success"]
    assert call(root, "work", "end")["data"]["ended"] is True
    # 作業がなければ、状態のファイルも控えも残さない。
    assert not (root / work.FILE).exists() and working.roots() == []
    for args in ([], ["begin"], ["begin", " "], ["begin", "あ" * 201], ["end", "余分"], ["other"]):
        assert call(root, "work", *args)["exitCode"] == 2, args


def test_commands_keep_the_work_alive(sandbox):
    """読み取りも含めて、コマンドの実行を AI が動いている記録とする。5 分途絶えたら、中断とみなす。"""
    root = sandbox.root
    call(root, "work", "begin", "作業")
    age(root, 200)
    call(root, "list")
    assert work.read(root).quiet < 10
    age(root, work.TIMEOUT + 1)
    assert work.read(root).state == work.EXPIRED and call(root, "work", "status")["data"]["state"] == "idle"
    assert not work.touch(root) and work.touch(root, revive=True) and work.read(root).state == work.ACTIVE


def test_hand_over_and_back(gui, file):  # noqa: F811
    window, lock = gui.window, gui.window.work_lock
    window.resize(1200, 800)
    assert begin(gui)["data"]["screenOpen"] is True and not gui.asked
    curtain = lock.curtain
    assert lock.suspended and curtain.isVisible() and curtain.size() == window.size()
    assert curtain.text.text() == "足場を追加" and window.lock_label.text() == "AI の作業中"
    # 画面のどこを操作しても変わらず、画面の側からは書き込めない。
    before = gui.grid()
    gui.drag((0, 0), (2, 0))
    gui.key(Qt.Key.Key_F2)
    assert gui.grid() == before and not gui.tab.session.dirty and window.mode == "map"
    with pytest.raises(Problem, match="作業中"):
        window.space.acquire()
    assert ask(gui, "apply", "Demo", "--input", str(file))["success"]
    window.check_outside()
    assert gui.data.definition["displayName"] == "見本"
    assert ask(gui, "work", "end")["data"]["ended"] is True
    back(gui)
    assert not curtain.isVisible() and gui.data.definition["displayName"] == "AI"
    message = window.statusBar().currentMessage()
    assert "終わりました" in message and "Demo" in message
    gui.drag((0, 0))
    assert gui.tab.session.dirty and window.space.holding


def test_undo_survives_without_changes(gui):  # noqa: F811
    gui.drag((0, 0))
    gui.key(Qt.Key.Key_S, CTRL)
    begin(gui)
    ask(gui, "work", "end")
    back(gui)
    assert gui.tab.session.undo_stack and "読み直" not in gui.window.statusBar().currentMessage()


@pytest.mark.parametrize("answer", ["保存して始める", "保存せずに始める", "始めさせない"])
def test_unsaved_is_asked(gui, answer):  # noqa: F811
    before = tree(gui.sandbox.map)
    gui.drag((0, 0))
    gui.answers = [answer]
    result = begin(gui)
    refused = answer == "始めさせない"
    assert len(gui.asked) == 1 and result["success"] != refused
    assert gui.window.work_lock.suspended != refused and gui.tab.session.dirty == refused
    assert (tree(gui.sandbox.map) != before) == (answer == "保存して始める")
    if refused:
        assert result["exitCode"] == 5 and "取り消され" in result["errors"][0]["message"]


def test_withdrawn(gui):  # noqa: F811
    """AI が待つのをやめたら、確認を閉じて変更を残す。"""
    gui.drag((0, 0))
    window = gui.window
    window.ask = lambda *args: Window.ask(window, *args)
    result = ask(gui, "work", "begin", "作業", wait=2)
    gui.qtbot.waitUntil(lambda: window.box is None and window.request is None)
    window.ask = gui.answer
    assert result["exitCode"] == 5 and "答えがない" in result["errors"][0]["message"]
    assert gui.tab.session.dirty and not window.work_lock.suspended and not (gui.sandbox.root / work.FILE).exists()


def test_forced_release(gui, file):  # noqa: F811
    root, curtain = gui.sandbox.root, gui.window.work_lock.curtain
    begin(gui)
    QTest.mouseClick(curtain.ask, LEFT)
    QTest.mouseClick(curtain.cancel, LEFT)
    assert gui.window.work_lock.suspended
    QTest.mouseClick(curtain.ask, LEFT)
    # AI が書き込んでいる間は、解除しない。
    with locking.editing(root, "CLI"):
        QTest.mouseClick(curtain.accept, LEFT)
        assert gui.window.work_lock.suspended and "書き込んでいる" in curtain.detail.text()
    QTest.mouseClick(curtain.ask, LEFT)
    QTest.mouseClick(curtain.accept, LEFT)
    assert not gui.window.work_lock.suspended and not curtain.isVisible()
    result = call(root, "apply", "Demo", "--input", file)
    assert result["exitCode"] == 5 and "強制解除" in result["errors"][0]["message"]
    gui.drag((0, 0))
    assert gui.tab.session.dirty
    gui.answers = ["保存して始める"]
    assert begin(gui)["success"] and call(root, "apply", "Demo", "--input", file)["success"]


def test_quiet_ai_is_released(gui):  # noqa: F811
    root, curtain = gui.sandbox.root, gui.window.work_lock.curtain
    begin(gui)
    age(root, 130)
    gui.qtbot.waitUntil(lambda: "2 分が過ぎました" in curtain.detail.text(), timeout=5000)
    age(root, work.TIMEOUT + 1)
    back(gui)
    assert "途絶えた" in gui.window.statusBar().currentMessage() and work.read(root).state == work.IDLE


def test_opened_during_work(gui, qtbot):  # noqa: F811
    """AI の作業中に開いた画面は、操作を止めた状態で始まる。閉じれば、開いている記録もなくなる。"""
    root = gui.sandbox.root
    begin(gui)
    second = Window()
    qtbot.addWidget(second)
    second.show()
    second.open_project(root)
    assert second.work_lock.suspended and second.work_lock.curtain.isVisible()
    call(root, "work", "end")
    qtbot.waitUntil(lambda: not second.work_lock.suspended and not gui.window.work_lock.suspended, timeout=5000)
    assert second.close() and work.status(root)["screenOpen"]
    assert gui.window.close() and not work.status(root)["screenOpen"]


def test_other_editing_screen_answers(gui, qtbot):  # noqa: F811
    """編集していない画面は、ほかの画面の未保存の変更を飛ばして作業を始めさせない。"""
    second = Window()
    qtbot.addWidget(second)
    second.show()
    second.open_project(gui.sandbox.root)
    gui.drag((0, 0))
    gui.answers = ["始めさせない"]
    assert begin(gui)["exitCode"] == 5 and gui.tab.session.dirty and not second.work_lock.suspended
    gui.answers = ["保存して始める"]
    assert begin(gui)["success"]
    qtbot.waitUntil(lambda: second.work_lock.suspended and gui.window.work_lock.suspended, timeout=5000)
    second.close()
