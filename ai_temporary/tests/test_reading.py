"""読み込み、検査、取得系コマンド。"""

from decimal import Decimal
import json
from pathlib import Path
import re
import time

import numpy as np
import pytest

from tile_map_master.adapters import json_io
from tile_map_master.adapters.png_io import encode as png
from tile_map_master.adapters.project import Project
from tile_map_master.application.editing import encode_layer
from tile_map_master.cli import execute
from tile_map_master.core import images
from tile_map_master.core.forms import encode
from tile_map_master.core.layers import read_rows, write_rows
from tile_map_master.core.model import Layer

DOCUMENTS = Path(__file__).resolve().parents[2] / "documents"


def run(sandbox, *args):
    result = execute([*args, "--project", str(sandbox.root)])
    json.dumps(result, default=float)
    return result


def found(sandbox):
    """検証で見つかった (コード, ファイル) の一覧。"""
    result = run(sandbox, "validate", "Demo")
    assert result["exitCode"] == (3 if result["errors"] else 0)
    return [(e["code"], e.get("file")) for e in result["errors"]]


def test_document_examples_round_trip():
    text = (DOCUMENTS / "02-ProjectDataFormat.md").read_text("utf-8")
    kinds = set()
    for source in re.findall(r"```json\n(.*?)```", text, re.S):
        data = json_io.parse(source.encode())
        problems = []
        assert json_io.load(source.encode(), data["type"], problems.append) == data, [p.message for p in problems]
        saved = encode(json_io.canonical(data["type"], data))
        # 例は正式書式なので、書き出しても内容と項目順が変わらない。既定値だけは省略される。
        again = json_io.parse(saved)
        assert encode(json_io.canonical(data["type"], again)) == saved
        assert json_io.filled(data["type"], again) == json_io.filled(data["type"], data)
        assert saved.endswith(b"}\n") and b"\r" not in saved and b"    " not in saved
        kinds.add(data["type"])
    assert kinds == {k for k in json_io.KINDS if not k.startswith("Runtime")} - {"CommandResult", "Operations"}


def test_canonical_layer_text():
    data = json_io.canonical("TileMapLayer", json_io.parse(
        b'{"rows":[{"y":1,"runs":[[0,2,"a"]]}],"height":2,"width":4,"name":"","formatVersion":1,'
        b'"type":"TileMapLayer","pivot":{"y":0.250,"x":1.0}}'))
    assert encode(data).decode() == '''{
	"type": "TileMapLayer",
	"formatVersion": 1,
	"width": 4,
	"height": 2,
	"pivot": { "x": 1, "y": 0.25 },
	"scroll": {
		"mode": "Follow",
		"offset": { "x": 0, "y": 0 },
		"velocity": { "x": 0, "y": 0 },
		"factor": { "x": 1, "y": 1 }
	},
	"rows": [
		{ "y": 1, "runs": [[0, 2, "a"]] }
	]
}
'''


def test_valid_project(sandbox):
    assert found(sandbox) == []
    assert run(sandbox, "validate", "Demo")["warnings"] == []
    data = Project(sandbox.root).load("Demo")
    assert data.names == ("grass", "soil")
    assert data.layers[0].grid.tolist() == [[0] * 6, [0] * 6, [2, 2, 0, 0, 1, 0], [2] * 6]


def set_run(*runs):
    return lambda s: s.put("GridMaps/Layer_0.json", s.layer(6, 4, [{"y": 0, "runs": list(runs)}]))


def polygon(*points):
    return lambda s: s.change("Attributes/soil.json", collision=dict(shape="Polygon", points=list(points)))


def animation(**items):
    return lambda s: s.change("ChipImages/grass/Animations/wave.json", **items)


def palette(*colors):
    return lambda s: s.change("ChipImages/Palettes/forest.json", colors=[dict(name=n, color=c) for n, c in colors])


L0, SOIL, GRASS = "GridMaps/Layer_0.json", "Attributes/soil.json", "ChipImages/grass/grass.json"
WAVE, FOREST = "ChipImages/grass/Animations/wave.json", "ChipImages/Palettes/forest.json"
PNG = "ChipImages/soil/Elements/soil_0.png"


@pytest.mark.parametrize("change, code, file", [
    (lambda s: s.put("Map.json", b"\xef\xbb\xbf{}"), "INVALID_JSON", "Map.json"),
    (lambda s: s.put("Map.json", b'{"type":"TileMap","type":"TileMap"}'), "INVALID_JSON", "Map.json"),
    (lambda s: s.put(L0, b'{"type":"TileMapLayer","width":NaN}'), "INVALID_JSON", L0),
    (lambda s: s.put(L0, b"\xff"), "INVALID_JSON", L0),
    (lambda s: s.change("Map.json", type="Palette"), "INVALID_VALUE", "Map.json"),
    (lambda s: s.change("Map.json", formatVersion=2), "UNSUPPORTED_VERSION", "Map.json"),
    (lambda s: s.change("Map.json", chipSize=16), "INVALID_VALUE", "Map.json"),
    (lambda s: s.change("Map.json", chipSize=8.0), "INVALID_VALUE", "Map.json"),
    (lambda s: s.change("Map.json", maxColors=5), "INVALID_VALUE", "Map.json"),
    (lambda s: s.change("Map.json", extra=1), "INVALID_VALUE", "Map.json"),
    (lambda s: s.change("Map.json", layers=None), "INVALID_VALUE", "Map.json"),
    (lambda s: s.change("Map.json", layers=[1, 0]), "INVALID_VALUE", "Map.json"),
    (lambda s: s.change("Map.json", baseLayer=dict(number=2, width=6, height=4)), "UNKNOWN_ID", "Map.json"),
    (lambda s: s.change("Map.json", baseLayer=dict(number=0, width=5, height=4)), "INVALID_VALUE", "Map.json"),
    (lambda s: (s.map / "GridMaps/Layer_1.json").unlink(), "MISSING_FILE", "GridMaps/Layer_1.json"),
    (lambda s: s.change(L0, pivot=dict(x=0.1234567, y=0)), "INVALID_VALUE", L0),
    (lambda s: s.change(L0, pivot=dict(x=1.1, y=0)), "INVALID_VALUE", L0),
    (lambda s: s.change(L0, scroll=dict(factor=dict(x=-1, y=1))), "INVALID_VALUE", L0),
    (lambda s: s.change(L0, scroll=dict(velocity=dict(x=0.00001, y=1))), "INVALID_VALUE", L0),
    (set_run([0, 1, "none"], [2, 3, "none"]), "UNKNOWN_ID", L0),
    (set_run([0, 7, "soil"]), "OUT_OF_RANGE", L0),
    (set_run([-1, 2, "soil"]), "OUT_OF_RANGE", L0),
    (set_run([0, 0, "soil"]), "OUT_OF_RANGE", L0),
    (set_run([0, 3, "soil"], [2, 1, "grass"]), "INVALID_VALUE", L0),
    (set_run([0, True, "soil"]), "INVALID_VALUE", L0),
    (set_run([0, 1]), "INVALID_VALUE", L0),
    (lambda s: s.change(L0, rows=[{"y": 4, "runs": []}]), "OUT_OF_RANGE", L0),
    (lambda s: s.change(L0, rows=[{"y": 1, "runs": []}, {"y": 1, "runs": []}]), "INVALID_VALUE", L0),
    (lambda s: s.change(L0, rows=[5]), "INVALID_VALUE", L0),
    (lambda s: s.change(SOIL, chipImage="none"), "UNKNOWN_ID", SOIL),
    (lambda s: s.change(SOIL, collision=dict(shape="Rectangle", x=4, y=0, width=5, height=8)), "INVALID_VALUE", SOIL),
    (lambda s: s.change(SOIL, collision=dict(shape="None", x=4)), "INVALID_VALUE", SOIL),
    (lambda s: s.change(SOIL, collision=dict(shape="Polygon")), "INVALID_VALUE", SOIL),
    (polygon([0, 0], [4, 0], [8, 0]), "INVALID_VALUE", SOIL),
    (polygon([0, 0], [8, 0], [2, 2], [0, 8]), "INVALID_VALUE", SOIL),
    (polygon([0, 0], [9, 0], [0, 8]), "INVALID_VALUE", SOIL),
    (polygon([4, 0], [6, 8], [0, 3], [8, 3], [2, 8]), "INVALID_VALUE", SOIL),
    (polygon([0, 0], [0, 0], [8, 8]), "INVALID_VALUE", SOIL),
    (lambda s: s.change(GRASS, image=dict(element="none")), "UNKNOWN_ID", GRASS),
    (lambda s: s.change(GRASS, deployAnimation="none"), "UNKNOWN_ID", GRASS),
    (lambda s: s.change(GRASS, representativeColor="#80112233"), "INVALID_VALUE", GRASS),
    (lambda s: s.change(GRASS, pose=dict(rotation=45)), "INVALID_VALUE", GRASS),
    (lambda s: (s.map / GRASS).unlink(), "MISSING_FILE", GRASS),
    (animation(durationFrames=15), "OUT_OF_RANGE", WAVE),
    (animation(frameRate=121), "INVALID_VALUE", WAVE),
    (animation(tracks=dict(visible=[dict(frame=3, value=True), dict(frame=3, value=False)])), "INVALID_VALUE", WAVE),
    (animation(tracks=dict(image=[dict(frame=3, value=dict(element="none"))])), "UNKNOWN_ID", WAVE),
    (palette(("a", "#112233"), ("a", "#445566")), "INVALID_VALUE", FOREST),
    (palette(("a", "#00112233"), ("b", "#00445566")), "INVALID_VALUE", FOREST),
    (palette(*((str(i), f"#11223{i}") for i in range(5))), "COLOR_LIMIT_EXCEEDED", FOREST),
    (lambda s: (s.map / FOREST).unlink(), "UNKNOWN_ID", "ChipImages/grass/.TileMapMaster/Editor.json"),
    (lambda s: s.put("Attributes/草.json", b"{}"), "INVALID_ID", "Attributes/草.json"),
    (lambda s: s.put("Attributes/com1.json", b"{}"), "INVALID_ID", "Attributes/com1.json"),
    (lambda s: s.put(PNG, b"abc"), "INVALID_IMAGE", PNG),
    (lambda s: s.put(PNG, png(np.zeros((16, 8, 4), np.uint8))), "INVALID_IMAGE", PNG),
    (lambda s: s.put(PNG, png(np.zeros((8, 8, 3), np.uint8))), "INVALID_IMAGE", PNG),
    (lambda s: s.put(PNG, (s.map / PNG).read_bytes()[:60]), "INVALID_IMAGE", PNG),
])
def test_broken_data(sandbox, change, code, file):
    change(sandbox)
    assert found(sandbox) == [(code, file)]


def test_all_problems_are_reported(sandbox):
    sandbox.change("Map.json", maxColors=5, extra=1)
    sandbox.put(PNG, b"")
    set_run([2, 1, "none"], [4, 2, "none"])(sandbox)
    sandbox.change(SOIL, chipImage="none")
    # Map.json が壊れているとレイヤーの一覧が分からないため、レイヤーの問題は出ない。
    assert sorted(found(sandbox)) == [("INVALID_IMAGE", PNG), ("INVALID_VALUE", "Map.json"),
                                      ("INVALID_VALUE", "Map.json"), ("UNKNOWN_ID", SOIL)]


def test_unknown_attribute_is_one_diagnostic(sandbox):
    set_run([2, 1, "none"], [4, 2, "none"])(sandbox)
    error, = run(sandbox, "validate", "Demo")["errors"]
    assert error["cell"] == [2, 0] and error["value"] == dict(kind="attribute", id="none", count=3)


def test_warnings_do_not_block(sandbox):
    pixels = np.zeros((8, 8, 4), np.uint8)
    pixels[0, :5] = [[i, 0, 0, 255] for i in range(5)]
    sandbox.put(PNG, png(pixels))
    for file in ("memo.txt", "GridMaps/Layer_5.json", "Attributes/memo.txt", "ChipImages/soil/x.json"):
        sandbox.put(file, b"x")
    sandbox.put("Output/Demo/anything.json", b"x")
    sandbox.put("../テスト/Map.json", b"x")
    result = run(sandbox, "validate", "--all")
    assert result["success"]
    assert sorted((w["code"], w["file"]) for w in result["warnings"]) == sorted([
        ("COLOR_LIMIT_EXCEEDED", PNG), ("UNKNOWN_FILE", "Attributes/memo.txt"), ("UNKNOWN_FILE", "ChipImages/soil/x.json"),
        ("UNKNOWN_FILE", "GridMaps/Layer_5.json"), ("UNKNOWN_FILE", "Maps/テスト"), ("UNKNOWN_FILE", "memo.txt")])
    assert run(sandbox, "validate", "Demo", "--strict")["exitCode"] == 3


def test_revision_follows_authoring_files(sandbox):
    def revision():
        return run(sandbox, "info", "Demo")["data"]["revision"]
    first = revision()
    for file in ("Output/Demo/Map.json", ".TileMapMaster/Deploy.json", "memo.txt"):
        sandbox.put(file, b"x")
    assert revision() == first
    sandbox.put("Map.json", (sandbox.map / "Map.json").read_bytes() + b"\n")
    assert revision() != first


def test_counterclockwise_polygon_is_reordered(sandbox):
    polygon([0, 0], [0, 8], [8, 8])(sandbox)
    data = run(sandbox, "get", "Demo", "--attribute", "soil")["data"]
    assert data["definition"]["collision"]["points"] == [[0, 0], [8, 8], [0, 8]]


def test_info_and_list(sandbox):
    data = run(sandbox, "info", "Demo")["data"]
    assert data["counts"] == dict(attributes=2, chipImages=2, elements=3, animations=1, palettes=1)
    assert data["screen"] == dict(width=384, height=216)
    assert [(i["isBase"], i["filledCells"]) for i in data["layers"]] == [(True, 9), (False, 0)]
    sandbox.put("../Broken/Map.json", b"{")
    maps = run(sandbox, "list")["data"]["maps"]
    assert [(m["id"], m["valid"]) for m in maps] == [("Broken", False), ("Demo", True)]


def test_get(sandbox):
    data = run(sandbox, "get", "Demo", "--layer", "0", "--rect", "1,2,4,2")["data"]
    assert data["definition"]["rows"] == [{"y": 2, "runs": [[1, 1, "soil"], [4, 1, "grass"]]},
                                          {"y": 3, "runs": [[1, 4, "soil"]]}]
    assert run(sandbox, "get", "Demo", "--layer", "0")["data"]["definition"]["rows"] == sandbox.read(L0)["rows"]
    chip = run(sandbox, "get", "Demo", "--chip", "grass")["data"]
    assert chip["elements"] == ["grass_0", "grass_1"] and chip["representativeColor"] == "#FF00FF00"
    assert run(sandbox, "get", "Demo", "--chip", "grass", "--animation", "wave")["data"]["definition"]["frameRate"] == 10
    colors = run(sandbox, "get", "Demo", "--palettes")["data"]["palettes"][0]["definition"]["colors"]
    assert colors[1]["color"] == "#FF00FF00"
    for args, status in ((["--layer", "2"], 3), (["--layer", "0", "--rect", "0,0,7,1"], 3), (["--chip", "none"], 3),
                         ([], 2), (["--chips", "--attributes"], 2), (["--chips", "--rect", "0,0,1,1"], 2),
                         (["--layer", "0", "--rect", "0,0,1"], 2), (["--attribute", "soil", "--animation", "a"], 2)):
        assert run(sandbox, "get", "Demo", *args)["exitCode"] == status


def test_refs(sandbox):
    data = run(sandbox, "refs", "Demo", "--attribute", "soil")["data"]
    assert data["count"] == 8 and data["cells"][0] == dict(layer=0, cell=[0, 2])
    data = run(sandbox, "refs", "Demo", "--chip", "soil")["data"]
    assert data["attributes"] == ["soil"]
    assert data["imageUses"] == [dict(chipImage="grass", animation="wave", element="soil/soil_0")]
    assert run(sandbox, "refs", "Demo", "--element", "soil/soil_0")["data"]["count"] == 2
    assert run(sandbox, "refs", "Demo", "--palette", "forest")["data"]["chipImages"] == ["grass"]
    assert run(sandbox, "refs", "Demo", "--element", "soil")["exitCode"] == 2


def test_refs_lists_first_100_cells(sandbox):
    sandbox.change("Map.json", baseLayer=dict(number=0, width=20, height=20))
    sandbox.put(L0, sandbox.layer(20, 20, [{"y": y, "runs": [[0, 20, "soil"]]} for y in range(20)]))
    data = run(sandbox, "refs", "Demo", "--attribute", "soil")["data"]
    assert data["count"] == 400 and len(data["cells"]) == 100 and data["cells"][-1]["cell"] == [19, 4]


def test_pixels_and_colors(sandbox):
    pixels = np.zeros((8, 8, 4), np.uint8)
    pixels[0, 0] = 9, 9, 9, 0
    pixels[0, 1] = 1, 2, 3, 255
    sandbox.put(PNG, png(pixels))
    data = run(sandbox, "pixels", "Demo", "--element", "soil/soil_0")["data"]
    assert data["colors"] == ["#00090909", "#FF010203", "#00000000"] and data["rows"][0] == [0, 1, 2, 2, 2, 2, 2, 2]
    data = run(sandbox, "colors", "Demo", "--element", "soil/soil_0")["data"]["elements"][0]
    assert data["colorCount"] == 2 and data["representativeColor"] == "#FF010203"
    assert data["colors"] == [dict(color="#00000000", count=63), dict(color="#FF010203", count=1)]
    assert len(run(sandbox, "colors", "Demo")["data"]["elements"]) == 3


@pytest.mark.parametrize("pixels, expected", [
    ([[1, 2, 3, 0], [9, 9, 9, 0]], "#00000000"),
    ([[9, 0, 0, 100], [9, 0, 0, 101], [0, 0, 1, 200]], "#FF090000"),
    ([[9, 0, 0, 100], [0, 9, 0, 100]], "#FF000900"),
])
def test_representative(pixels, expected):
    assert images.representative(np.array([pixels], np.uint8)) == expected


def test_project_lookup(sandbox, monkeypatch, tmp_path):
    def root():
        result = execute(["list"])
        return result["exitCode"], (result["data"] or {}).get("project")
    monkeypatch.chdir(tmp_path)
    assert root() == (2, None)
    monkeypatch.chdir(sandbox.map / "GridMaps")
    assert root() == (0, str(sandbox.root))
    # 明示した場所が無効なら、現在のフォルダからは探さない。
    monkeypatch.setenv("TILEMAPMASTER_PROJECT", str(tmp_path))
    assert root() == (2, None)
    assert run(sandbox, "list")["success"]
    assert run(sandbox, "info", "demo")["errors"][0]["code"] == "UNKNOWN_ID"


def test_schema_command():
    assert execute(["schema", "TileMap"])["data"]["schema"]["title"] == "TileMapMaster TileMap v1"
    assert execute(["schema", "None"])["exitCode"] == 2


def test_responses_follow_schema(sandbox):
    set_run([0, 1, "none"])(sandbox)
    for args in (["validate", "Demo"], ["list"], ["get", "Demo"]):
        raw = json.dumps(run(sandbox, *args), default=float).encode()
        problems = []
        json_io.load(raw, "CommandResult", problems.append)
        assert [p.message for p in problems] == []


def test_rows_round_trip_random():
    random = np.random.default_rng(5)
    names = [f"a{i}" for i in range(5)]
    index = {n: i for i, n in enumerate(names, 1)}
    for _ in range(50):
        height, width = random.integers(1, 12, 2).tolist()
        grid = random.integers(0, 6, (height, width)).astype(np.uint16)
        rows = write_rows(grid, names)
        assert np.array_equal(read_rows(rows, width, height, index, pytest.fail), grid)


def test_layer_text_matches_general_writer():
    """レイヤー専用の書き出しは、汎用の書き出しとバイト単位で一致する。"""
    random = np.random.default_rng(6)
    names = ["a", "草\\\"", "b.c", "d"]
    definition = dict(type="TileMapLayer", formatVersion=1, width=9, height=5, pivot=dict(x=Decimal("0.5"), y=1))
    for high in (1, 2, 5, 5, 5):
        grid = random.integers(0, high, (5, 9)).astype(np.uint16)
        expected = encode(definition | dict(rows=write_rows(grid, names)))
        assert encode_layer(Layer(definition, grid), names) == expected


def test_dense_layer_speed(sandbox):
    """最大サイズの最も細かい配置を 1 秒以内に読む。遅い PC での誤判定を避けるため、最短の回で判定する。"""
    names = ["soil", "grass"]
    rows = [{"y": y, "runs": [[x, 1, names[(x + y) % 2]] for x in range(1024)]} for y in range(1024)]
    sandbox.put(L0, sandbox.layer(1024, 1024, rows))
    sandbox.change("Map.json", baseLayer=dict(number=0, width=1024, height=1024))
    times = []
    for _ in range(3):
        start = time.perf_counter()
        data = Project(sandbox.root).load("Demo")
        times.append(time.perf_counter() - start)
    assert not data.problems and (data.layers[0].grid > 0).all()
    print(f"load {min(times):.3f}s")
    assert min(times) < 1


def test_decimals_stay_exact(sandbox):
    sandbox.change(L0, scroll=dict(velocity=dict(x=0.1, y=-12.3456)))
    velocity = Project(sandbox.root).load("Demo").layers[0].definition["scroll"]["velocity"]
    assert velocity == dict(x=Decimal("0.1"), y=Decimal("-12.3456"))


def test_attribute_numbers(sandbox):
    """番号のない属性には、使っていない番号を ID の順で付ける。重複は問題とする。"""
    def load():
        return Project(sandbox.root).load("Demo")
    sandbox.change("Attributes/soil.json", index=5)
    sandbox.put("Attributes/b.json", sandbox.head("TileAttribute", chipImage="soil"))
    sandbox.put("Attributes/a.json", sandbox.head("TileAttribute", chipImage="soil"))
    data = load()
    assert not data.problems and data.unnumbered == {"a", "b"}
    assert {name: item["index"] for name, item in data.attributes.items()} == dict(a=6, b=7, grass=2, soil=5)
    # 上限まで使っていれば、空いている小さい番号を付ける。
    sandbox.change("Attributes/soil.json", index=65535)
    assert {name: item["index"] for name, item in load().attributes.items()} == dict(a=1, b=3, grass=2, soil=65535)
    sandbox.change("Attributes/soil.json", index=2)
    problem, = load().problems
    assert problem.code == "INVALID_VALUE" and problem.place["file"] == "Attributes/soil.json" and "grass" in problem.message
    for index in (0, 65536, "1"):
        sandbox.change("Attributes/soil.json", index=index)
        assert load().problems


def test_former_names(sandbox):
    """0.1.0 までの displayName を name として読み、保存すると新しい形になる。"""
    files = ("Attributes/grass.json", "ChipImages/grass/grass.json", "ChipImages/grass/Animations/wave.json",
             "GridMaps/Layer_0.json", "ChipImages/Palettes/forest.json")
    for file in files:
        sandbox.change(file, name=None, displayName="旧")
    data = Project(sandbox.root).load("Demo")
    assert not data.problems
    chip = data.chips["grass"]
    assert [d["name"] for d in (data.attributes["grass"], chip.definition, chip.animations["wave"],
                                    data.layers[0].definition, data.palettes["forest"])] == ["旧"] * 5
    # 保存し直していないレイヤーも、出力では新しい形になる。
    assert execute(["deploy", "Demo", "--project", str(sandbox.root)])["success"]
    shipped = json.loads((sandbox.map / "Output/Demo/GridMaps/Layer_0.json").read_bytes())
    assert shipped["name"] == "旧" and "displayName" not in shipped
    source = sandbox.root / "operations.json"
    source.write_bytes(json.dumps(dict(type="Operations", formatVersion=1, operations=[
        dict(op="SetAttribute", id="grass", memo="説明"), dict(op="SetChipImage", id="grass", memo="説明"),
        dict(op="SetAnimation", chipImage="grass", id="wave", memo="説明"),
        dict(op="SetLayer", layer=0, memo="説明"), dict(op="SetPalette", id="forest", memo="説明")])).encode())
    assert execute(["apply", "Demo", "--input", str(source), "--project", str(sandbox.root)])["success"]
    assert all({"name": "旧", "memo": "説明"}.items() <= sandbox.read(file).items() and "displayName" not in sandbox.read(file)
               for file in files)
    sandbox.change(files[0], displayName="両方")
    assert "displayName" in Project(sandbox.root).load("Demo").problems[0].message
