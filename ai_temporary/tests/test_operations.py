"""プロジェクトとマップの作成、一括操作。"""

import io
import json
from pathlib import Path
import re
import time
from types import SimpleNamespace

import numpy as np
import pytest

from tile_map_master.adapters import json_io
from tile_map_master.adapters.project import Project
from tile_map_master.application import operations as ops
from tile_map_master.cli import execute
from tile_map_master.core.painting import nearest, over

from test_saving import operations, tree

DOCUMENTS = Path(__file__).resolve().parents[2] / "documents"


@pytest.fixture
def send(sandbox, monkeypatch):
    """操作列を標準入力から渡す。"""
    def run(*items, options=(), raw=None):
        stream = io.BytesIO(operations(items) if raw is None else raw)
        monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=stream))
        return execute(["apply", "Demo", "--input", "-", "--project", str(sandbox.root), *options])
    return run


def load(sandbox):
    data = Project(sandbox.root).load("Demo")
    assert data.problems == []
    return data


def definition(sandbox, file):
    return json.loads((sandbox.map / file).read_bytes())


def test_map_from_empty_folder(tmp_path, monkeypatch):
    """空のフォルダから、CLI だけでドット絵と属性を持つマップを作る。"""
    monkeypatch.chdir(tmp_path)
    assert execute(["create-project", "Game", "--chip-size", "8", "--display-name", "見本"])["success"]
    monkeypatch.chdir(tmp_path / "Game")
    made = execute(["create", "forest", "--width", "16", "--height", "8", "--colors", "16"])
    assert made["data"]["createdFiles"] == ["GridMaps/Layer_0.json", "Map.json"]
    Path("Input.json").write_bytes(operations([
        dict(op="CreateChipImage", id="grass", name="草"),
        dict(op="SetPixelMap", element="grass/grass_0", at=[0, 4], legend={"g": "#00FF00", "s": "#FF804020"},
             rows=["gggggggg", "gsgsgsgs", "ssssssss", "ssssssss"]),
        dict(op="CreateAttribute", id="grass", chipImage="grass", strings=["ground"],
             collision=dict(shape="Rectangle", x=0, y=4, width=8, height=4)),
        dict(op="SetGrid", layer=0, at=[0, 6], legend={".": None, "#": "grass"}, rows=["..####..........", "#" * 16])]))
    done = execute(["apply", "forest", "--input", "Input.json", "--expect-revision", made["data"]["revision"]])
    assert done["success"] and done["warnings"] == [] and done["data"]["changedCells"] == 20
    info = execute(["info", "forest"])["data"]
    assert info["revision"] == done["data"]["revision"] and info["layers"][0]["filledCells"] == 20
    assert execute(["validate", "--all"])["success"]
    pixels = execute(["pixels", "forest", "--element", "grass/grass_0"])["data"]
    assert pixels["colors"] == ["#00000000", "#FF00FF00", "#FF804020"] and pixels["rows"][5] == [1, 2] * 4
    ignored = Path(".TileMapMaster/.gitignore").read_text("utf-8").split()
    assert {"Session.lock", "Session.json", "State.json", "Transactions/", "History/", "Autosave/"} <= set(ignored)


def test_create_refusals(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert execute(["create-project", "Game", "--chip-size", "8", "--dry-run"])["data"]["committed"] is False
    assert not Path("Game").exists()
    assert execute(["create-project", "Game", "--chip-size", "12"])["exitCode"] == 2
    assert execute(["create-project", "Game", "--chip-size", "8"])["success"]
    before = tree(tmp_path)
    assert execute(["create-project", "Game", "--chip-size", "8"])["exitCode"] == 2
    assert tree(tmp_path) == before
    monkeypatch.chdir("Game")
    size = ["--width", "4", "--height", "4", "--colors", "4"]
    assert execute(["create", "a", *size, "--dry-run"])["data"]["committed"] is False
    assert not Path("Maps").exists()
    assert execute(["create", "a", *size])["success"]
    for args, status in ((["A", *size], 3), (["con", *size], 3), (["b", "--width", "0", *size[2:]], 2),
                         (["b", "--width", "1025", *size[2:]], 2), (["b", *size[:4], "--colors", "5"], 2)):
        assert execute(["create", *args])["exitCode"] == status
    assert [m["id"] for m in execute(["list"])["data"]["maps"]] == ["a"]


def test_cells(sandbox, send):
    assert send(
        dict(op="FillRect", layer=1, rect=[0, 0, 3, 2], attribute="grass"),
        dict(op="SetCells", layer=1, cells=[[0, 0], [2, 1]], attribute=None),
        dict(op="SetRuns", layer=0, rows=[{"y": 0, "runs": [[1, 2, "grass"]]}]),
        dict(op="SetGrid", layer=0, at=[4, 1], legend={".": None, "草": "grass"}, rows=["草草", ".草"]))["success"]
    data = load(sandbox)
    assert data.layers[1].grid.tolist() == [[0, 1, 1], [1, 1, 0]]
    assert data.layers[0].grid.tolist() == [[0, 1, 1, 0, 0, 0], [0, 0, 0, 0, 1, 1], [2, 2, 0, 0, 0, 1], [2] * 6]


def test_new_attribute_keeps_existing_cells(sandbox, send):
    """既存より前に並ぶ ID を追加しても、配置済みのセルの意味は変わらない。"""
    done = send(dict(op="CreateAttribute", id="aaa", chipImage="soil"),
                dict(op="FillRect", layer=0, rect=[0, 0, 1, 1], attribute="aaa"))
    assert done["data"]["changedCells"] == 1
    rows = definition(sandbox, "GridMaps/Layer_0.json")["rows"]
    assert rows[0] == {"y": 0, "runs": [[0, 1, "aaa"]]} and rows[1] == {"y": 2, "runs": [[0, 2, "soil"], [4, 1, "grass"]]}


def test_attribute_numbers_are_kept(sandbox, send):
    """番号は、属性の追加、設定、ID の変更で変わらない。削除した番号は、すぐには使い回さない。"""
    def numbers():
        return {name: item["index"] for name, item in load(sandbox).attributes.items()}
    send(dict(op="CreateAttribute", id="aaa", chipImage="soil"), dict(op="DuplicateAttribute", id="soil", to="copy"),
         dict(op="SetAttribute", id="soil", name="土"), dict(op="RenameAttribute", id="grass", to="zzz"))
    assert numbers() == dict(aaa=3, copy=4, soil=1, zzz=2)
    send(dict(op="DeleteAttribute", id="aaa"), dict(op="CreateAttribute", id="new", chipImage="soil"))
    assert numbers() == dict(copy=4, new=5, soil=1, zzz=2)


def test_numbers_are_saved_together(sandbox, send):
    """番号のない以前のデータは、どこかを変えて保存したときに、すべての属性へ番号を書き込む。"""
    for name in ("grass", "soil"):
        sandbox.change(f"Attributes/{name}.json", index=None)
    assert send(dict(op="SetMap", displayName="見本"))["data"]["changed"] is False
    done = send(dict(op="CreateAttribute", id="aaa", chipImage="soil"))["data"]
    assert done["modifiedFiles"] == ["Attributes/grass.json", "Attributes/soil.json"]
    assert [definition(sandbox, f"Attributes/{name}.json")["index"] for name in ("grass", "soil", "aaa")] == [1, 2, 3]


def test_map_and_attribute_settings(sandbox, send):
    done = send(dict(op="SetMap", displayName="", maxColors=16, screen=dict(width=320, height=180)),
                dict(op="SetAttribute", id="grass", name="", strings=[], chipImage="soil"),
                dict(op="SetAttribute", id="soil", collision=dict(shape="Polygon", points=[[0, 0], [0, 8], [8, 8]])))
    assert done["data"]["createdFiles"] == [".TileMapMaster/Editor.json"]
    assert done["data"]["modifiedFiles"] == ["Attributes/grass.json", "Attributes/soil.json", "Map.json"]
    data = load(sandbox)
    assert "displayName" not in data.definition and data.definition["maxColors"] == 16
    assert data.editor["screen"] == dict(width=320, height=180)
    assert data.attributes["grass"] == dict(type="TileAttribute", formatVersion=1, index=2, chipImage="soil")
    assert data.attributes["soil"]["collision"]["points"] == [[0, 0], [8, 8], [0, 8]]


def test_chip_images(sandbox, send):
    done = send(dict(op="CreateChipImage", id="own"),
                dict(op="CreateChipImage", id="flip", image=dict(chipImage="soil", element="soil_0"), pose=dict(flipX=True)),
                dict(op="SetChipImage", id="soil", representativeColor="#112233", palette="forest", paletteMode="Warn"),
                dict(op="SetChipImage", id="grass", deployAnimation=None, palette=None, pose=dict(rotation=90),
                     image=dict(chipImage="grass", element="grass_1")))
    assert done["success"], done["errors"]
    data = load(sandbox)
    assert list(data.chips["own"].elements) == ["own_0"] and not data.chips["own"].elements["own_0"].any()
    assert data.chips["flip"].elements == {} and data.chips["flip"].definition["pose"] == dict(flipX=True)
    assert data.chips["soil"].definition["representativeColor"] == "#FF112233"
    assert data.chips["soil"].editor["paletteMode"] == "Warn"
    grass = data.chips["grass"]
    assert grass.definition["image"] == dict(element="grass_1") and "deployAnimation" not in grass.definition
    assert "palette" not in grass.editor


def test_pixel_map(sandbox, send):
    done = send(dict(op="SetPixelMap", element="soil/soil_0", at=[-1, 7], legend={"a": "#80FFFFFF", ".": None},
                     rows=["aa.a", "aaaa"], blend=True),
                dict(op="SetPixelMap", element="soil/soil_0", at=[7, 0], legend={"a": "#01020304"}, rows=["aa"]))
    assert done["success"]
    pixels = load(sandbox).chips["soil"].elements["soil_0"]
    soil = [0x80, 0x40, 0x20, 255]
    assert pixels[0, 7].tolist() == [2, 3, 4, 1] and pixels[0, 6].tolist() == soil
    assert pixels[7, 1].tolist() == soil and pixels[7, 3].tolist() == soil
    assert pixels[7, 0].tolist() == pixels[7, 2].tolist() == [192, 160, 144, 255]
    # 画像の外だけを指定した場合は、何も変わらない。
    assert send(dict(op="SetPixelMap", element="soil/soil_0", at=[8, 0], legend={"a": "#FFFFFF"}, rows=["a"]))[
        "data"]["changed"] is False


def test_palette_modes(sandbox, send):
    draw = dict(op="SetPixelMap", element="grass/grass_0", legend={"a": "#FF10F010"}, rows=["a"])
    assert send(draw)["warnings"] == []
    done = send(dict(op="SetChipImage", id="grass", paletteMode="Warn"), draw | dict(at=[1, 0]))
    assert [w["code"] for w in done["warnings"]] == ["COLOR_NOT_IN_PALETTE"] and done["warnings"][0]["operation"] == 1
    assert send(draw | dict(at=[2, 0]), options=["--strict"])["errors"][0]["code"] == "STRICT_WARNING"
    assert send(dict(op="SetChipImage", id="grass", paletteMode="Nearest"), draw | dict(at=[3, 0]))["warnings"] == []
    pixels = load(sandbox).chips["grass"].elements["grass_0"]
    assert pixels[0, :4, 0].tolist() == [0x10, 0x10, 0, 0]


def test_nearest_keeps_transparency_apart():
    pixels = np.array([[9, 9, 9, 0], [0, 0, 0, 1], [10, 0, 0, 255]], np.uint8)
    table = np.array([[0, 0, 0, 0], [0, 0, 0, 255], [20, 0, 0, 255]], np.uint8)
    # 3 つ目は 2 色から等距離なので、並び順で先の色になる。
    assert nearest(pixels, table).tolist() == [[0, 0, 0, 0], [0, 0, 0, 255], [0, 0, 0, 255]]
    assert nearest(pixels, table[1:])[0].tolist() == [9, 9, 9, 0]
    assert nearest(pixels, table[:1])[1:].tolist() == pixels[1:].tolist()


def test_over():
    def blend(a, b):
        return over(np.array([a], np.uint8), np.array([b], np.uint8))[0].tolist()
    assert blend([1, 2, 3, 0], [4, 5, 6, 7]) == [4, 5, 6, 7]
    assert blend([1, 2, 3, 255], [4, 5, 6, 7]) == [1, 2, 3, 255]
    assert blend([1, 2, 3, 0], [4, 5, 6, 0])[3] == 0


GOOD = dict(op="SetMap", displayName="途中まで適用")


@pytest.mark.parametrize("item, code, place", [
    (dict(op="FillRect", layer=0, rect=[0, 0, 7, 1], attribute="soil"), "OUT_OF_RANGE", dict(cell=[0, 0])),
    (dict(op="FillRect", layer=0, rect=[0, 0, 0, 1], attribute="soil"), "OUT_OF_RANGE", {}),
    (dict(op="FillRect", layer=2, rect=[0, 0, 1, 1], attribute="soil"), "UNKNOWN_ID", {}),
    (dict(op="FillRect", layer=0, rect=[0, 0, 1, 1], attribute="none"), "UNKNOWN_ID", {}),
    (dict(op="SetCells", layer=0, cells=[[0, 0], [0, -1]], attribute="soil"), "OUT_OF_RANGE",
     dict(cell=[0, -1], file="GridMaps/Layer_0.json")),
    (dict(op="SetRuns", layer=0, rows=[{"y": 1, "runs": [[2, 1, "none"]]}]), "UNKNOWN_ID", dict(cell=[2, 1])),
    (dict(op="SetGrid", layer=0, at=[0, 0], legend={"a": "soil"}, rows=["ab"]), "INVALID_VALUE", {}),
    (dict(op="SetGrid", layer=0, at=[0, 0], legend={"a": "soil"}, rows=["aa", "a"]), "INVALID_VALUE", {}),
    (dict(op="SetGrid", layer=0, at=[5, 0], legend={"a": "soil"}, rows=["aa"]), "OUT_OF_RANGE", {}),
    (dict(op="CreateAttribute", id="SOIL", chipImage="soil"), "DUPLICATE_ID", {}),
    (dict(op="CreateAttribute", id="nul", chipImage="soil"), "INVALID_ID", {}),
    (dict(op="CreateAttribute", id="a", chipImage="none"), "UNKNOWN_ID", {}),
    (dict(op="SetAttribute", id="none"), "UNKNOWN_ID", {}),
    (dict(op="SetAttribute", id="soil", collision=dict(shape="Rectangle", x=4, y=0, width=5, height=1)), "INVALID_VALUE", {}),
    (dict(op="CreateChipImage", id="palettes"), "INVALID_ID", {}),
    (dict(op="CreateChipImage", id="a", image=dict(element="a_0")), "UNKNOWN_ID", {}),
    (dict(op="SetChipImage", id="soil", deployAnimation="wave"), "UNKNOWN_ID", {}),
    (dict(op="SetChipImage", id="soil", palette="none"), "UNKNOWN_ID", {}),
    (dict(op="SetChipImage", id="soil", representativeColor="#80000000"), "INVALID_VALUE", {}),
    (dict(op="SetPixelMap", element="soil/none", legend={"a": None}, rows=["a"]), "UNKNOWN_ID", {}),
])
def test_failed_operation_changes_nothing(sandbox, send, item, code, place):
    before = tree(sandbox.root)
    result = send(GOOD, item)
    error, = result["errors"]
    assert error["code"] == code and error["operation"] == 1 and result["data"] is None
    assert error | place == error
    assert tree(sandbox.root) == before


def test_all_mistakes_are_reported_before_applying(sandbox, send):
    result = send(GOOD, dict(op="FillRect", layer=0, rect=[0, 0, 1], attribute="soil"), dict(op="Bogus"), 5,
                  dict(op="SetCells", layer=0, cells=[[0, 0.5]], attribute="soil", extra=1),
                  dict(op="SetRuns", layer=0, rows=[1]), dict(op="SetGrid", layer=0, at=[0, 0], legend={"ab": "x"}, rows=["a"]),
                  dict(op="SetPixelMap", element="soil", legend={"a": "red"}, rows=["a"]))
    assert [e["operation"] for e in result["errors"]] == [1, 2, 3, 4, 4, 5, 6, 7, 7]
    assert {e["code"] for e in result["errors"]} == {"INVALID_VALUE"}


@pytest.mark.parametrize("raw, code", [
    (b"{", "INVALID_JSON"), (b"[]", "INVALID_VALUE"), (b'{"type":"Operations"}', "INVALID_VALUE"),
    (b'{"type":"Operations","formatVersion":2,"operations":[]}', "UNSUPPORTED_VERSION"),
    (b'{"type":"Operations","formatVersion":1,"operations":{}}', "INVALID_VALUE"),
])
def test_bad_input(send, raw, code):
    assert send(raw=raw)["errors"][0]["code"] == code


def test_dry_run_matches_real_run(sandbox, send):
    items = [dict(op="CreateChipImage", id="a"), dict(op="FillRect", layer=0, rect=[0, 0, 2, 1], attribute="soil")]
    before = tree(sandbox.root)
    dry = send(*items, options=["--dry-run"])["data"]
    assert tree(sandbox.root) == before and dry["committed"] is False and dry["changed"] is True
    real = send(*items)["data"]
    assert real == dry | dict(committed=True)
    assert execute(["info", "Demo", "--project", str(sandbox.root)])["data"]["revision"] == real["revision"]


def test_no_change_is_not_saved(sandbox, send):
    before = tree(sandbox.root)
    result = send(dict(op="SetMap", displayName="見本"), dict(op="FillRect", layer=0, rect=[0, 3, 6, 1], attribute="soil"),
                  dict(op="FillRect", layer=1, rect=[0, 0, 3, 2], attribute="soil"),
                  dict(op="FillRect", layer=1, rect=[0, 0, 3, 2], attribute=None),
                  dict(op="SetChipImage", id="soil", representativeColor=None))["data"]
    assert result["changed"] is result["committed"] is False and result["changedCells"] == 0
    assert tree(sandbox.root) == before


def test_expected_revision(sandbox, send):
    revision = load(sandbox).revision
    assert send(GOOD, options=["--expect-revision", revision])["success"]
    assert send(dict(op="SetMap", displayName="2"), options=["--expect-revision", revision])["exitCode"] == 6


def test_lowering_color_limit_needs_confirmation(sandbox, send):
    many = dict(op="SetPixelMap", element="soil/soil_0", legend={c: f"#0000{i}0" for i, c in enumerate("abcde")},
                rows=["abcde"])
    assert send(dict(op="SetMap", maxColors=16), many)["warnings"] == []
    lower = dict(op="SetMap", maxColors=4)
    before = tree(sandbox.root)
    result = send(lower)
    assert result["exitCode"] == 7 and result["errors"][0]["value"] == dict(elements=["soil/soil_0"])
    assert "CONFIRMATION_REQUIRED" in [w["code"] for w in send(lower, options=["--dry-run"])["warnings"]]
    assert tree(sandbox.root) == before
    done = send(lower, options=["--confirm"])
    assert done["success"] and [w["code"] for w in done["warnings"]] == ["COLOR_LIMIT_EXCEEDED"]


def test_broken_map_is_not_edited(sandbox, send):
    sandbox.put("Attributes/soil.json", b"{")
    before = tree(sandbox.root)
    assert send(GOOD)["errors"][0]["code"] == "INVALID_JSON"
    assert tree(sandbox.root) == before


def test_schema_follows_project_data(sandbox):
    """操作の項目は、保存する定義と同じ値域を使う。"""
    def bare(s):
        if isinstance(s, dict):
            return {k: bare(v) for k, v in s.items() if k not in ("default", "x-keep")}
        return [bare(v) for v in s] if isinstance(s, list) else s
    defs = json_io.schema("Operations")["$defs"]
    assert set(defs) == set(ops.OPERATIONS)
    for name, kind, keys in (("SetAttribute", "TileAttribute", ["chipImage", "collision", "strings"]),
                             ("CreateChipImage", "ChipImage", ["image", "pose"]),
                             ("SetMap", "TileMap", ["maxColors"]), ("SetMap", "MapEditor", ["screen"])):
        for key in keys:
            assert defs[name]["properties"][key] == bare(json_io.schema(kind)["properties"][key])


def test_documented_fields():
    """仕様書の表と Schema で、必須項目と任意項目が一致する。"""
    text = (DOCUMENTS / "03-CliSpecification.md").read_text("utf-8")
    table = {}
    for names, required, optional in re.findall(r"^\| (`[A-Z]\w+`[^|]*) \| ([^|]*) \| ([^|]*) \|$", text, re.M):
        for name in re.findall(r"`(\w+)`", names):
            fields = [set(re.findall(r"`(\w+)`", re.sub("（[^）]*）", "", part))) for part in (required, optional)]
            table[name] = fields
    for name, schema in json_io.schema("Operations")["$defs"].items():
        required = set(schema["required"]) - {"op"}
        assert table[name] == [required, schema["properties"].keys() - required - {"op"}], name


def test_many_operations_speed(sandbox, send):
    """上限の 100,000 件を現実的な時間で処理できる。"""
    items = [dict(op="FillRect", layer=0, rect=[i % 6, i % 4, 1, 1], attribute="soil") for i in range(100_000)]
    start = time.perf_counter()
    assert send(*items)["success"]
    print(f"apply 100,000: {time.perf_counter() - start:.2f}s")
    assert send(*items, items[0])["errors"][0]["code"] == "OUT_OF_RANGE"


def test_dense_layer_save_speed(sandbox, send):
    sandbox.put("GridMaps/Layer_0.json", sandbox.layer(1024, 1024, []))
    sandbox.change("Map.json", baseLayer=dict(number=0, width=1024, height=1024))
    rows = ["ab" * 512, "ba" * 512] * 512
    start = time.perf_counter()
    result = send(dict(op="SetGrid", layer=0, at=[0, 0], legend=dict(a="soil", b="grass"), rows=rows))
    print(f"save dense: {time.perf_counter() - start:.2f}s")
    assert result["data"]["changedCells"] == 1024 * 1024
