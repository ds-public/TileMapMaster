"""GUI の編集状態。画面を使わずに、履歴・編集権・外部変更・保存を確かめる。"""

import shutil

import numpy as np
import pytest

from tile_map_master.adapters import autosaves, history, locking
from tile_map_master.application import session as sessions
from tile_map_master.application.editing import Edit
from tile_map_master.application.session import Workspace, whole
from tile_map_master.cli import execute
from tile_map_master.core.problem import Problem, Problems

from test_saving import operations, tree

PLACE = dict(op="SetCells", layer=1, cells=[[0, 0], [2, 1]], attribute="soil")
EDITS = [
    [PLACE],
    [dict(op="SetLayer", layer=0, displayName="地形", pivot=dict(x=0.25, y=1.0), factor=dict(x=1.5, y=2.0), repeat=dict(x=True))],
    [dict(op="AddLayer", index=0, width=9, height=7)],
    [dict(op="CreateAttribute", id="rock", chipImage="soil", collision=dict(shape="Polygon", points=[[0, 0], [0, 8], [8, 8]]))],
    [dict(op="FillRect", layer=0, rect=[1, 1, 4, 3], attribute="rock")],
    [dict(op="MoveLayer", layer=0, to=2)],
    [dict(op="SetBaseLayer", layer=2)],
    [dict(op="RenameAttribute", id="soil", to="earth")],
    [dict(op="ResizeLayer", layer=2, width=4, height=9, allowTruncate=True)],
    [dict(op="FloodFill", layer=2, at=[0, 0], attribute="earth")],
    [dict(op="DuplicateChipImage", id="soil", to="mud"), dict(op="DrawRect", element="mud/soil_0", rect=[0, 0, 3, 3], color="#112233")],
    [dict(op="SetMap", maxColors=16, screen=dict(width=320, height=180))],
    [dict(op="DeleteLayer", layer=1)],
    [dict(op="FillRect", layer=1, rect=[0, 0, 4, 9], attribute=None)],
    [dict(op="DeleteAttribute", id="rock")],
]


def cli(root, *args):
    return execute([*map(str, args), "--project", str(root)])


def same(one, other):
    """2 つの状態が、同じファイルとして書き出されること。"""
    assert whole(one) == whole(other)


@pytest.fixture
def space(sandbox):
    return Workspace(sandbox.root)


def test_gui_and_cli_save_the_same_bytes(sandbox, space, tmp_path):
    root = tmp_path / "cli"
    shutil.copytree(sandbox.root, root)
    session = space.open("Demo")
    for items in EDITS:
        assert session.perform(items, confirm=True)
    session.save([])
    file = tmp_path / "Operations.json"
    file.write_bytes(operations([item for items in EDITS for item in items]))
    assert cli(root, "apply", "Demo", "--input", file, "--confirm")["success"]
    assert tree(sandbox.root / "Maps") == tree(root / "Maps")
    assert session.data.revision == cli(sandbox.root, "info", "Demo")["data"]["revision"]
    item, = cli(sandbox.root, "history", "Demo")["data"]["generations"]
    assert (item["owner"], item["command"]) == ("GUI", "save")
    assert cli(sandbox.root, "undo", "Demo")["success"] and tree(sandbox.map)["Map.json"] != tree(root / "Maps/Demo")["Map.json"]


def test_undo_returns_to_every_state(sandbox, space):
    """保存を挟んでも、各段階の内容と未保存の表示が正しく戻る。"""
    session = space.open("Demo")
    states = [session.data]
    for number, items in enumerate(EDITS):
        session.perform(items, confirm=True)
        states.append(session.data)
        if number == 6:
            session.save([])
            before = tree(sandbox.map)
    for _ in range(2):
        for number in range(len(EDITS) - 1, -1, -1):
            session.undo()
            same(session.data, states[number])
            assert session.dirty == space.holding == (number != 7)
        assert not session.undo_stack
        session.undo()
        for number in range(1, len(states)):
            session.redo()
            same(session.data, states[number])
        assert not session.redo_stack
    assert tree(sandbox.map) == before
    # 戻した状態から編集を続けても、削除した属性などの索引がずれない。
    for _ in range(8):
        session.undo()
    session.perform([dict(op="CreateAttribute", id="new", chipImage="grass"), PLACE | dict(attribute="new")])
    assert not session.redo_stack
    session.save([])
    same(session.data, space.project.load("Demo"))


def test_unsaved_items_can_be_deleted(space):
    """保存前に作ったものの削除も 1 操作とし、削除の後の空振りは操作に数えない。"""
    session = space.open("Demo")
    for create, delete in ((dict(op="CreateAttribute", id="new", chipImage="soil"), dict(op="DeleteAttribute", id="new")),
                           (dict(op="CreateChipImage", id="new"), dict(op="DeleteChipImage", id="new")),
                           (dict(op="CreatePalette", id="new", maxColors=4), dict(op="DeletePalette", id="new"))):
        assert session.perform([create]) and session.dirty
        assert session.perform([delete]) and not session.dirty
    session.perform([dict(op="FillRect", layer=0, rect=[0, 0, 6, 4], attribute=None)])
    session.perform([dict(op="DeleteAttribute", id="soil")])
    assert session.perform([dict(op="FillRect", layer=0, rect=[0, 0, 6, 4], attribute=None)]) is False
    assert len(session.undo_stack) == 8


def test_random_edits(space):
    random = np.random.default_rng(3)
    session = space.open("Demo")
    states = [session.data]
    for _ in range(90):
        layer = int(random.integers(len(session.data.layers)))
        height, width = session.data.layers[layer].grid.shape
        x, y = int(random.integers(width)), int(random.integers(height))
        attribute = [None, "soil", "grass"][random.integers(3)]
        item = [dict(op="SetCells", layer=layer, cells=[[x, y]], attribute=attribute),
                dict(op="FillRect", layer=layer, rect=[x, y, width - x, height - y], attribute=attribute),
                dict(op="AddLayer", index=layer, width=5, height=5) if len(session.data.layers) < 8 else
                dict(op="DeleteLayer", layer=layer),
                dict(op="MoveLayer", layer=layer, to=0),
                dict(op="ResizeLayer", layer=layer, width=x + 1, height=height + 1)][random.integers(5)]
        if session.perform([item], confirm=True):
            states.append(session.data)
    assert len(states) > 40
    for state in states[-2::-1]:
        session.undo()
        same(session.data, state)
    assert not session.dirty
    for state in states[1:]:
        session.redo()
        same(session.data, state)


def test_editing_right_is_held_only_while_dirty(sandbox, space, tmp_path):
    file = tmp_path / "Operations.json"
    file.write_bytes(operations([dict(op="SetMap", displayName="CLI")]))
    session = space.open("Demo")
    assert cli(sandbox.root, "apply", "Demo", "--input", file)["success"]
    assert space.moved() and space.outdated() == [session] and not space.moved()
    # 読み直す前の古い内容には、変更を加えられない。
    with pytest.raises(Problem) as found:
        session.perform([PLACE])
    assert found.value.code == "EXTERNAL_MODIFICATION" and not space.holding and not session.dirty
    session.load()
    assert session.data.definition["displayName"] == "CLI" and space.outdated() == []
    session.perform([PLACE])
    result = cli(sandbox.root, "apply", "Demo", "--input", file)
    assert result["exitCode"] == 5 and result["errors"][0]["value"]["owner"] == "GUI"
    assert cli(sandbox.root, "info", "Demo")["success"]
    session.undo()
    assert not space.holding and cli(sandbox.root, "create", "Other", "--width", 2, "--height", 2, "--colors", 4)["success"]
    assert space.outdated() == []
    # 複数のマップを編集している間は、最後の 1 つが終わるまで保持する。
    other = space.open("Other")
    session.redo()
    other.perform([dict(op="SetMap", displayName="2")])
    session.save([])
    assert space.holding and not space.moved()
    other.discard()
    assert not space.holding


def test_failures_change_nothing(sandbox, space):
    session = space.open("Demo")
    before = session.data
    for items, code in (([dict(op="SetCells", layer=1, cells=[[9, 9]], attribute="soil")], "OUT_OF_RANGE"),
                        ([PLACE, dict(op="DeleteAttribute", id="grass")], "REFERENCE_IN_USE"),
                        ([dict(op="DeleteLayer", layer=0)], "CONFIRMATION_REQUIRED"),
                        ([dict(op="SetLayer", layer=0, pivot=dict(x=2, y=0))], "INVALID_VALUE")):
        with pytest.raises(Problems) as found:
            session.perform(items)
        assert found.value.items[0].code in (code, "OUT_OF_RANGE") and session.data is before and not space.holding
    assert session.perform([dict(op="SetCells", layer=1, cells=[[0, 0]], attribute=None)]) is False
    assert not session.undo_stack and not space.holding
    with locking.editing(sandbox.root, "CLI"):
        with pytest.raises(Problem) as found:
            session.perform([PLACE])
    assert found.value.code == "SESSION_LOCKED" and found.value.place["value"]["owner"] == "CLI"


def test_external_change_while_dirty(sandbox, space):
    """ロックに従わないツールが書き換えた場合。上書き保存すると、外部の変更は保存履歴に残る。"""
    session = space.open("Demo")
    session.perform([PLACE])
    sandbox.change("Attributes/grass.json", displayName="外部")
    sandbox.put("Attributes/extra.json", sandbox.head("TileAttribute", chipImage="soil"))
    outside = tree(sandbox.map)
    with pytest.raises(Problem) as found:
        session.save([])
    assert found.value.code == "EXTERNAL_MODIFICATION" and session.dirty and tree(sandbox.map) == outside
    session.stash()
    kept = [path.read_bytes() for path in sandbox.root.rglob("*.zip")]
    session.save([], overwrite=True)
    assert not session.dirty and not space.holding
    same(session.data, space.project.load("Demo"))
    assert sandbox.read("Attributes/grass.json")["displayName"] == "草"
    assert cli(sandbox.root, "undo", "Demo")["success"] and tree(sandbox.map) == outside
    # 保存すると退避データは消える。残っていた場合の内容は、CLI で復元できる。
    assert len(kept) == 1 and not cli(sandbox.root, "autosaves")["data"]["autosaves"]
    autosaves.put(sandbox.root, "Demo", kept[0])
    token = cli(sandbox.root, "autosaves")["data"]["autosaves"][0]["id"]
    assert cli(sandbox.root, "recover", "Demo", "--id", token, "--confirm")["success"]
    same(session.data, space.project.load("Demo"))


def test_overwrite_after_map_was_removed(sandbox, space):
    session = space.open("Demo")
    session.perform([PLACE])
    shutil.rmtree(sandbox.map)
    session.save([], overwrite=True)
    same(session.data, space.project.load("Demo"))


def test_history_is_limited(sandbox):
    space = Workspace(sandbox.root, limit=5)
    session = space.open("Demo")
    for number in range(8):
        session.perform([dict(op="SetMap", displayName=f"{number}")])
    session.undo()
    assert (len(session.undo_stack), len(session.redo_stack)) == (4, 1)
    for _ in range(9):
        session.undo()
    assert session.data.definition["displayName"] == "2" and session.dirty
    space.capacity = 2 * 4096
    session.perform([dict(op="SetMap", displayName="x")])
    session.perform([dict(op="SetMap", displayName="y")])
    session.perform([dict(op="SetMap", displayName="z")])
    assert len(session.undo_stack) == 2


def test_memory_of_large_layers(sandbox, space):
    """最大のレイヤーを何度塗り替えても、変更範囲の前後だけを保持する。"""
    session = space.open("Demo")
    session.perform([dict(op="ResizeLayer", layer=n, width=1024, height=1024) for n in (0, 1)])
    start = space.used
    session.perform([dict(op="FillRect", layer=0, rect=[0, 0, 1024, 1024], attribute="soil")])
    assert 4 << 20 <= space.used - start <= (4 << 20) + 8192
    start = space.used
    for number in range(20):
        session.perform([dict(op="SetCells", layer=number % 2, cells=[[number, 3]], attribute="grass")])
    assert space.used - start < 20 * 8192
    held = [value for delta in session.undo_stack[2:] for state in delta.states for layer in state.layers.values()
            for value in layer if isinstance(value, np.ndarray)]
    assert sum(value.nbytes for value in held) < 100
    assert all(layer.origin is None for layer in session.data.layers.values())


def test_recovers_interrupted_save(sandbox, space, monkeypatch):
    """CLI が保存の途中で止まっても、開くときと読み直すときに復旧する。"""
    calls = []
    monkeypatch.setattr(sessions.transactions, "leftover", lambda root: calls.append(root) or False)
    space.open("Demo").load()
    assert len(calls) == 2
