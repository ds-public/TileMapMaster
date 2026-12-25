"""CLI が書き込みを始めるときの、未保存の変更の確認。CLI は別のプロセスで動かす。"""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtCore import QTimer

from tile_map_master.adapters import autosaves, handover
from tile_map_master.gui.window import Window

from test_gui import blank, gui  # noqa: F401
from test_saving import operations, tree

ROOT = Path(__file__).resolve().parent.parent
RUN = "import sys; sys.path.insert(0, sys.argv.pop(1))\nfrom tile_map_master.adapters import handover\n" \
      "handover.WAIT = float(sys.argv.pop(1))\nfrom tile_map_master.cli import run\nsys.exit(run(sys.argv[1:]))"


def call(gui, file, wait=60):  # noqa: F811
    """別のプロセスで apply を実行し、画面を動かしながら終わるのを待つ。"""
    process = subprocess.Popen(
        [sys.executable, "-c", RUN, str(ROOT), str(wait), "apply", "Demo", "--input", str(file), "--json",
         "--project", str(gui.sandbox.root)], stdout=subprocess.PIPE, env=os.environ)
    gui.qtbot.waitUntil(lambda: process.poll() is not None, timeout=30000)
    return json.loads(process.communicate()[0])


@pytest.fixture
def file(tmp_path):
    path = tmp_path / "Operations.json"
    path.write_bytes(operations([dict(op="SetMap", displayName="CLI")]))
    return path


@pytest.mark.parametrize("answer", ["保存して始める", "保存せずに始める", "始めさせない"])
def test_answers(gui, file, answer):  # noqa: F811
    before = tree(gui.sandbox.map)
    gui.drag((0, 0))
    gui.window.autosave()
    gui.qtbot.waitUntil(lambda: gui.window.saving is None)
    gui.answers = [answer]
    result = call(gui, file)
    assert "AI" in gui.asked[-1][1] and len(gui.asked) == 1
    refused = answer == "始めさせない"
    assert result["success"] != refused and gui.tab.session.dirty == refused == gui.window.space.holding
    assert bool(autosaves.listing(gui.sandbox.root)) == refused
    assert not (gui.sandbox.root / handover.FILE).exists()
    if refused:
        assert result["exitCode"] == 5 and "取り消され" in result["errors"][0]["message"] and tree(gui.sandbox.map) == before
        return
    gui.window.check_outside()
    assert gui.data.definition["displayName"] == "CLI" and gui.grid()[0][0] == ("soil" if answer == "保存して始める" else "")


def test_no_question_without_changes(gui, file):  # noqa: F811
    assert call(gui, file)["success"] and not gui.asked


def test_failed_save_refuses(gui, file):  # noqa: F811
    gui.drag((0, 0))
    gui.sandbox.change("Attributes/grass.json", displayName="外部")
    gui.answers = ["保存して始める", "キャンセル"]
    result = call(gui, file)
    assert result["exitCode"] == 5 and "保存できなかった" in result["errors"][0]["message"] and gui.tab.session.dirty


def test_withdrawn(gui, file):  # noqa: F811
    """CLI が待つのをやめたら、確認を閉じて変更を残す。"""
    gui.drag((0, 0))
    window, shown = gui.window, []
    window.ask = lambda *args: Window.ask(window, *args)
    watch = QTimer(interval=20)
    watch.timeout.connect(lambda: window.box and shown.append(window.box.text()))
    watch.start()
    result = call(gui, file, 2)
    gui.qtbot.waitUntil(lambda: window.box is None and window.request is None)
    watch.stop()
    window.ask = gui.answer
    assert shown and result["exitCode"] == 5 and "答えがない" in result["errors"][0]["message"]
    assert gui.tab.session.dirty
