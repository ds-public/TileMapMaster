"""documents/01-Specification.md 第 8 章の受け入れ条件を、CLI の呼び出しだけで通して確かめる。

条件 4（強制終了）は、test_saving.py と test_deploying.py の test_kill_at_every_file_change で確かめる。
"""

import json
from pathlib import Path
import re

import numpy as np
from PIL import Image
import pytest

from tile_map_master.application.session import Workspace
from tile_map_master.cli import execute

from test_saving import tree

ROOT = Path(__file__).resolve().parents[2]


def run(root, *args):
    return execute([*map(str, args), "--project", str(root)])


def done(root, *args):
    result = run(root, *args)
    assert result["success"], result["errors"]
    return result["data"]


def picture(root, tmp_path, *args):
    output = tmp_path / "picture.png"
    done(root, "render", "demo", "--output", output, *args)
    with Image.open(output) as image:
        return np.array(image)


@pytest.fixture
def make(tmp_path):
    """操作列から作ったマップ demo を持つプロジェクト。"""
    def build(width, height, *items):
        root = tmp_path / "Project"
        assert execute(["create-project", str(root), "--chip-size", "8"])["success"]
        done(root, "create", "demo", "--width", width, "--height", height, "--colors", 16)
        if items:
            file = tmp_path / "Operations.json"
            file.write_bytes(json.dumps(dict(type="Operations", formatVersion=1, operations=items)).encode())
            done(root, "apply", "demo", "--input", file)
        return root
    return build


CHIP = [dict(op="CreateChipImage", id="a"), dict(op="DrawRect", element="a/a_0", rect=[0, 0, 8, 8], color="#FF8000", filled=True),
        dict(op="CreateAttribute", id="a", chipImage="a")]


def test_1_deployed_map_looks_the_same(tmp_path, make):
    items = json.loads((ROOT / "Samples/Tutorial/Operations.json").read_bytes())["operations"]
    root = make(48, 27, *items)
    done(root, "deploy", "demo")
    conditions = [["--view", "dots"]] + [
        ["--time", time, "--camera", camera, "--zoom", zoom, "--screen", screen]
        for time, camera, zoom, screen in ((0, "0,0", 100, "384x216"), ("0.5", "13,-7", 200, "320x180"),
                                           ("7.123456", "-1001,50", 50, "384x216"), ("0.499999", "3,3", 25, "255x143"))]
    for options in conditions:
        one, other = (picture(root, tmp_path, "--source", source, *options) for source in ("authoring", "deployed"))
        assert np.array_equal(one, other) and one[..., :3].any(), options


def test_2_single_chip_is_centered(tmp_path, make):
    root = make(1, 1, *CHIP, dict(op="SetCells", layer=0, cells=[[0, 0]], attribute="a"))
    done(root, "deploy", "demo")
    for source in ("authoring", "deployed"):
        seen = picture(root, tmp_path, "--source", source, "--screen", "384x216")
        rows, columns = seen[..., 0].nonzero()
        assert (columns.min(), rows.min(), columns.max(), rows.max()) == (188, 104, 195, 111)


def test_3_map_without_chips(make):
    root = make(6, 4)
    assert done(root, "deploy", "demo", "--verify")["committed"] and done(root, "info", "demo")["output"]["upToDate"]


def test_5_cli_cannot_write_while_gui_edits(tmp_path, make):
    root = make(6, 4, *CHIP)
    space = Workspace(root)
    space.open("demo").perform([dict(op="SetMap", displayName="編集中")])
    file, before = tmp_path / "Operations.json", tree(root / "Maps")
    for args in (["apply", "demo", "--input", file], ["deploy", "demo"], ["undo", "demo"], ["duplicate", "demo", "--to", "other"],
                 ["rename", "demo", "--to", "other"], ["delete", "demo", "--confirm"],
                 ["create", "other", "--width", 1, "--height", 1, "--colors", 16]):
        assert run(root, *args)["exitCode"] == 5, args
    assert tree(root / "Maps") == before
    # 読み取りはできる。
    done(root, "info", "demo")
    space.close("demo")
    done(root, "deploy", "demo")


def test_6_every_listed_command_exists():
    """CLI 仕様の対応表にあるコマンドと、操作の表にある操作が、すべて使える。"""
    text = (ROOT / "documents/03-CliSpecification.md").read_text("utf-8")
    table = text.split("\n## 8. ")[1].split("\n## ")[0]
    usable = execute(["capabilities"])["data"]
    commands = {name.split()[0] for line in table.splitlines() if line.startswith("| ")
                for name in re.findall(r"`([a-z][a-z-]+(?: --[a-z]+)?)`", line)}
    assert len(commands) >= 19 and commands <= set(usable["commands"])
    chapter = text.split("\n## 4. ")[1].split("\n## 5. ")[0]
    names = {name for line in chapter.splitlines() if line.startswith("| `")
             for name in re.findall(r"`([A-Z][A-Za-z]+)`", line.split("|")[1])}
    assert len(names) > 40 and names == set(usable["operations"])
