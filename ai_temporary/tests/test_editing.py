"""レイヤー、参照の更新、画素、アニメーション、パレットの操作。"""

import copy
from pathlib import Path
import random
import re
import time

import numpy as np
import pytest

from tile_map_master.adapters.project import Project
from tile_map_master.application import saving
from tile_map_master.cli import execute
from tile_map_master.core import painting
from tile_map_master.core.colors import rgba
from tile_map_master.core.images import colors
from tile_map_master.core.problem import Problem, Problems

from test_saving import operations, tree

SPECIFICATION = (Path(__file__).resolve().parents[2] / "documents/03-CliSpecification.md").read_text("utf-8")


def apply(sandbox, *items, **options):
    warnings = options.pop("warnings", [])
    return saving.apply(Project(sandbox.root), "Demo", operations(items), warnings, **options)


def refuse(sandbox, *items, **options):
    """失敗した操作の最初の診断。制作データが変わらないことも確かめる。"""
    before = tree(sandbox.root)
    with pytest.raises((Problem, Problems)) as caught:
        apply(sandbox, *items, **options)
    assert tree(sandbox.root) == before
    return (caught.value.items[0] if isinstance(caught.value, Problems) else caught.value).diagnostic()


def load(sandbox, name="Demo"):
    data = Project(sandbox.root).load(name)
    assert data.problems == [], [p.diagnostic() for p in data.problems]
    return data


def picture(data, number):
    """配置を属性 ID の二次元リストで返す。空セルは None。"""
    return [[data.names[n - 1] if n else None for n in row] for row in data.layers[number].grid.tolist()]


def test_capabilities_match_specification():
    """仕様書にあるコマンドと操作がすべて使え、それ以外はない。"""
    part = SPECIFICATION.split("\n## 3.")[1].split("\n## 5.")[0]
    table, operations_part = part.split("\n## 4.")
    cells = " ".join(re.findall(r"^\| ([^|]*(?:\\\|[^|]*)*) \|", table, re.M))
    commands = set(re.findall(r"`([a-z][a-z-]+)", cells)) | {"render"}
    names = {n for row in re.findall(r"^\| (`[A-Z]\w+`[^|]*) \|", operations_part, re.M) for n in re.findall(r"`(\w+)`", row)}
    data = execute(["capabilities"])["data"]
    assert set(data["commands"]) == commands
    assert set(data["operations"]) == names and len(names) == 52


# ---- レイヤー


def test_layers_move_with_contents(sandbox):
    """番号が変わっても、配置・設定・基準の指定はレイヤー自体に付いて動く。"""
    apply(sandbox, dict(op="AddLayer", index=1, width=9, name="追加"),
          dict(op="SetLayer", layer=1, mode="Auto", velocity=dict(x=-6.5, y=0), repeat=dict(y=True), pivot=dict(x=0.25, y=1)),
          dict(op="FillRect", layer=1, rect=[0, 0, 2, 1], attribute="grass"))
    data = load(sandbox)
    assert [layer.grid.shape for layer in data.layers.values()] == [(4, 6), (4, 9), (2, 3)]
    added = data.layers[1].definition
    assert added["scroll"]["repeat"] == dict(y=True) and float(added["scroll"]["velocity"]["x"]) == -6.5
    first = picture(data, 0)
    result = apply(sandbox, dict(op="MoveLayer", layer=0, to=2))
    assert result["changedCells"] == 0
    data = load(sandbox)
    assert picture(data, 2) == first and data.definition["baseLayer"] == dict(number=2, width=6, height=4)
    assert data.layers[0].definition == added
    apply(sandbox, dict(op="SetBaseLayer", layer=0), dict(op="SetLayer", layer=0, repeat=dict(y=None)))
    data = load(sandbox)
    assert data.definition["baseLayer"] == dict(number=0, width=9, height=4)
    assert "repeat" not in data.layers[0].definition["scroll"]


def test_layer_limits(sandbox):
    apply(sandbox, *[dict(op="AddLayer")] * 6)
    assert list(load(sandbox).layers) == list(range(8))
    assert refuse(sandbox, dict(op="AddLayer"))["code"] == "OUT_OF_RANGE"
    result = apply(sandbox, *[dict(op="DeleteLayer", layer=1)] * 7)
    assert result["deletedFiles"] == [f"GridMaps/Layer_{n}.json" for n in range(1, 8)]
    assert refuse(sandbox, dict(op="DeleteLayer", layer=0))["code"] == "INVALID_VALUE"
    assert refuse(sandbox, dict(op="AddLayer", index=2))["code"] == "OUT_OF_RANGE"


def test_new_base_after_deletion(sandbox):
    """寸法が最も近いレイヤーを選び、同点なら番号が小さいほうにする。"""
    apply(sandbox, dict(op="DeleteLayer", layer=1), dict(op="AddLayer", width=20, height=4), dict(op="AddLayer", width=8, height=3),
          dict(op="AddLayer", width=5, height=2), dict(op="AddLayer", width=6, height=1))
    found = refuse(sandbox, dict(op="DeleteLayer", layer=0))
    assert found["code"] == "CONFIRMATION_REQUIRED" and found["value"] == dict(layer=0, cells=9) and found["operation"] == 0
    result = apply(sandbox, dict(op="DeleteLayer", layer=0), confirm=True)
    assert result["changedCells"] == 9
    assert load(sandbox).definition["baseLayer"] == dict(number=1, width=8, height=3)


def test_resize_layer(sandbox):
    size = dict(op="ResizeLayer", layer=0, width=4, height=3)
    found = refuse(sandbox, size)
    assert found["code"] == "CONFIRMATION_REQUIRED" and found["value"] == dict(layer=0, cells=7, rect=[0, 2, 6, 2])
    warnings = []
    assert apply(sandbox, size, dry_run=True, warnings=warnings)["changedCells"] == 7
    assert [w.code for w in warnings] == ["CONFIRMATION_REQUIRED"]
    before = picture(load(sandbox), 0)
    assert apply(sandbox, size | dict(allowTruncate=True))["changedCells"] == 7
    data = load(sandbox)
    assert picture(data, 0) == [row[:4] for row in before[:3]]
    assert data.definition["baseLayer"] == dict(number=0, width=4, height=3)
    # 空セルだけが失われる場合は、確認しない。
    apply(sandbox, dict(op="ResizeLayer", layer=1, width=1, height=1), dict(op="ResizeLayer", layer=0, width=7, height=5))
    assert picture(load(sandbox), 0) == [[*row[:4], None, None, None] for row in before[:3]] + [[None] * 7] * 2


# ---- セル


def slow_flood(free, x, y):
    result = np.zeros(free.shape, bool)
    stack = [(x, y)]
    while stack:
        x, y = stack.pop()
        if 0 <= x < free.shape[1] and 0 <= y < free.shape[0] and free[y, x] and not result[y, x]:
            result[y, x] = True
            stack += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
    return result


def test_flood_matches_simple_version():
    make = np.random.default_rng(1)
    for _ in range(300):
        shape = tuple(make.integers(1, 14, 2))
        free = make.random(shape) < make.choice([0.4, 0.6, 0.8, 1])
        y, x = (int(make.integers(0, n)) for n in shape)
        assert np.array_equal(painting.flood(free, x, y), slow_flood(free, x, y))


def test_flood_speed():
    """最大寸法の、区間が細かく分かれた配置。"""
    grid = np.random.default_rng(2).random((1024, 1024)) < 0.7
    grid[0, 0] = True
    start = time.perf_counter()
    painting.flood(grid, 0, 0)
    print(f"flood: {time.perf_counter() - start:.2f}s")


def test_flood_fill_and_copy(sandbox):
    apply(sandbox, dict(op="FloodFill", layer=0, at=[0, 0], attribute="grass"))
    data = load(sandbox)
    assert picture(data, 0)[:3] == [["grass"] * 6, ["grass"] * 6, ["soil", "soil", "grass", "grass", "grass", "grass"]]
    # 元の範囲と重なる位置へ移動する。
    result = apply(sandbox, dict(op="CopyRect", layer=0, rect=[0, 2, 3, 2], to=[1, 2], cut=True))
    assert picture(load(sandbox), 0)[2:] == [[None, "soil", "soil", "grass", "grass", "grass"],
                                              [None, "soil", "soil", "soil", "soil", "soil"]]
    assert result["changedCells"] == 3
    clip = dict(op="CopyRect", layer=0, rect=[0, 2, 3, 2], to=[-1, 1], toLayer=1)
    assert refuse(sandbox, clip)["code"] == "OUT_OF_RANGE"
    apply(sandbox, clip | dict(allowClip=True))
    assert picture(load(sandbox), 1) == [[None] * 3, ["soil", "soil", None]]
    skip = dict(op="CopyRect", layer=0, rect=[0, 2, 2, 1], to=[0, 1], toLayer=1)
    apply(sandbox, skip | dict(skipEmpty=True))
    assert picture(load(sandbox), 1)[1] == ["soil", "soil", None]
    apply(sandbox, skip)
    assert picture(load(sandbox), 1)[1] == [None, "soil", None]
    assert apply(sandbox, dict(op="CopyRect", layer=0, rect=[0, 0, 1, 1], to=[99, 0], allowClip=True))["changed"] is False


def test_copy_from_other_map(sandbox):
    root = ["--project", str(sandbox.root)]
    assert execute(["duplicate", "Demo", "--to", "Other", *root])["success"]
    apply(sandbox, dict(op="CreateAttribute", id="a_first", chipImage="soil"),
          dict(op="FillRect", layer=0, rect=[0, 0, 6, 4], attribute=None))
    copied = dict(op="CopyRect", layer=0, rect=[0, 2, 6, 2], to=[0, 0], fromMap="Other")
    apply(sandbox, copied)
    # 属性の並びが違っても、ID で対応させる。
    assert picture(load(sandbox), 0)[:2] == picture(load(sandbox, "Other"), 0)[2:]
    assert refuse(sandbox, copied | dict(cut=True))["code"] == "INVALID_VALUE"
    assert refuse(sandbox, copied | dict(fromMap="None"))["value"]["kind"] == "map"
    found = refuse(sandbox, dict(op="FillRect", layer=0, rect=[0, 0, 6, 4], attribute=None),
                   dict(op="RenameAttribute", id="soil", to="earth"), copied)
    assert found["code"] == "UNKNOWN_ID" and found["value"]["ids"] == ["soil"]


# ---- 参照


def everything(sandbox):
    return b"".join(data for file, data in tree(sandbox.map).items() if file.endswith(".json"))


def test_rename_updates_every_reference(sandbox):
    """古い ID が、どのファイルにも残らない。"""
    result = apply(sandbox, dict(op="RenameAttribute", id="soil", to="earth"), dict(op="RenameChipImage", id="soil", to="mud"),
                   dict(op="RenameElement", element="mud/soil_0", to="mud_0"),
                   dict(op="RenameElement", element="grass/grass_1", to="leaf"),
                   dict(op="RenameAnimation", chipImage="grass", id="wave", to="sway"),
                   dict(op="RenamePalette", id="forest", to="woods"))
    assert result["changedCells"] == 0
    data = load(sandbox)
    text = everything(sandbox)
    for old in (b"soil", b"grass_1", b"wave", b"forest"):
        assert old not in text
    assert not any(old in file for file in tree(sandbox.map) for old in ("soil", "wave", "forest", "grass_1"))
    assert not (sandbox.map / "ChipImages/soil").exists()
    grass = data.chips["grass"]
    assert [key["value"] for key in grass.animations["sway"]["tracks"]["image"]] == [
        dict(element="leaf"), dict(chipImage="mud", element="mud_0")]
    assert grass.definition["deployAnimation"] == "sway" and grass.editor["palette"] == "woods"
    assert picture(data, 0)[3] == ["earth"] * 6


@pytest.mark.parametrize("item, count", [
    (dict(op="DeleteAttribute", id="soil"), 8), (dict(op="DeleteChipImage", id="soil"), 2),
    (dict(op="DeleteElement", element="soil/soil_0"), 2), (dict(op="DeleteElement", element="grass/grass_1"), 1),
    (dict(op="DeleteAnimation", chipImage="grass", id="wave"), 1), (dict(op="DeletePalette", id="forest"), 1)])
def test_referenced_items_are_not_deleted(sandbox, item, count):
    found = refuse(sandbox, item)
    assert found["code"] == "REFERENCE_IN_USE" and found["value"]["count"] == count


def test_delete_after_removing_references(sandbox):
    apply(sandbox, dict(op="FillRect", layer=0, rect=[0, 0, 6, 4], attribute=None), dict(op="DeleteAttribute", id="soil"),
          dict(op="DeleteAttribute", id="grass"), dict(op="SetChipImage", id="grass", deployAnimation=None, palette=None),
          dict(op="DeleteAnimation", chipImage="grass", id="wave"), dict(op="DeleteElement", element="grass/grass_1"),
          dict(op="DeletePalette", id="forest"), dict(op="DeleteChipImage", id="soil"), dict(op="DeleteChipImage", id="grass"))
    data = load(sandbox)
    assert not data.attributes and not data.chips and not data.palettes
    assert sorted(data.files) == ["GridMaps/Layer_0.json", "GridMaps/Layer_1.json", "Map.json"]


def test_duplicate_and_detach(sandbox):
    apply(sandbox, dict(op="DuplicateChipImage", id="grass", to="copy"),
          dict(op="DuplicateChipImage", id="grass", to="shared", shareImages=True),
          dict(op="DuplicateAttribute", id="grass", to="copy"), dict(op="DuplicatePalette", id="forest", to="copy"),
          dict(op="DuplicateAnimation", chipImage="grass", id="wave", to="wave2"),
          dict(op="CreateElement", element="soil/soil_1", copyFrom="grass/grass_0"), dict(op="CreateElement", element="soil/blank"))
    data = load(sandbox)
    assert set(data.chips["copy"].elements) == {"grass_0", "grass_1"} and not data.chips["shared"].elements
    assert data.chips["copy"].definition == data.chips["grass"].definition
    assert data.chips["shared"].definition["image"] == dict(chipImage="grass", element="grass_0")
    assert data.attributes["copy"] == data.attributes["grass"] | dict(index=3) and not data.chips["soil"].elements["blank"].any()
    assert np.array_equal(data.chips["soil"].elements["soil_1"], data.chips["grass"].elements["grass_0"])
    apply(sandbox, dict(op="DetachImage", id="shared"), dict(op="DetachImage", id="soil"))
    data = load(sandbox)
    shared = data.chips["shared"]
    assert shared.definition["image"] == dict(element="shared_0") and set(shared.elements) == {"shared_0", "shared_1", "shared_2"}
    assert "chipImage" not in str(shared.animations)
    assert np.array_equal(shared.elements["shared_2"], data.chips["soil"].elements["soil_0"])


def test_letter_case(sandbox):
    """Windows ではファイルを区別できないため、大文字小文字だけの変更は保存前に止める。"""
    assert refuse(sandbox, dict(op="RenameAttribute", id="soil", to="Soil"))["code"] == "DUPLICATE_ID"
    for kind, items in (("Attribute", {}), ("ChipImage", {}), ("Palette", {})):
        name = "forest" if kind == "Palette" else "soil"
        found = refuse(sandbox, dict(op=f"Rename{kind}", id=name, to="temp"), dict(op=f"Rename{kind}", id="temp", to=name.upper()))
        assert found["code"] == "DUPLICATE_ID"
    apply(sandbox, dict(op="RenameAttribute", id="soil", to="temp"), dict(op="RenameAttribute", id="temp", to="soil"))


def test_unknown_files_block_folder_removal(sandbox):
    sandbox.put("ChipImages/soil/memo.txt", b"memo")
    found = refuse(sandbox, dict(op="RenameChipImage", id="soil", to="mud"))
    assert found["code"] == "INVALID_VALUE" and found["value"]["files"] == ["ChipImages/soil/memo.txt"]


# ---- 画素


def image(sandbox, name="soil/soil_0"):
    chip, element = name.split("/")
    return load(sandbox).chips[chip].elements[element]


def draw(sandbox, rows, *items, legend=None, at="soil/soil_0"):
    legend = {".": "#00000000", "r": "#FF0000", "g": "#00FF00", "h": "#800000FF"} if legend is None else legend
    apply(sandbox, dict(op="SetPixelMap", element=at, legend=legend, rows=rows), *items)
    names = {tuple(rgba(v).tolist()): k for k, v in legend.items()}
    return ["".join(names.get(tuple(p), "?") for p in row) for row in image(sandbox, at).tolist()]


EMPTY = ["........"] * 8


def test_draw_shapes(sandbox):
    def shape(**item):
        return draw(sandbox, EMPTY, dict(element="soil/soil_0", color="#F00") | item | dict(color="#FF0000"))
    assert shape(op="DrawLine", **{"from": [0, 0], "to": [7, 3]}) == [
        "rr......", "..rr....", "....rr..", "......rr", *EMPTY[4:]]
    assert shape(op="DrawLine", **{"from": [3, 3], "to": [3, 3]}, size=3)[2:5] == ["..rrr..."] * 3
    assert shape(op="DrawRect", rect=[1, 1, 5, 4])[:6] == [
        "........", ".rrrrr..", ".r...r..", ".r...r..", ".rrrrr..", "........"]
    assert shape(op="DrawRect", rect=[-2, -2, 5, 5], filled=True)[:4] == ["rrr.....", "rrr.....", "rrr.....", "........"]
    assert shape(op="DrawEllipse", rect=[0, 0, 8, 8]) == [
        "..rrrr..", ".r....r.", "r......r", "r......r", "r......r", "r......r", ".r....r.", "..rrrr.."]
    assert shape(op="DrawEllipse", rect=[2, 2, 3, 3], filled=True)[2:5] == ["..rrr..."] * 3


def test_edit_pixels(sandbox):
    start = ["rg......", "r.......", *EMPTY[2:]]
    name = dict(element="soil/soil_0")
    assert draw(sandbox, start, dict(op="FlipPixels", axis="X", **name))[:2] == ["......gr", ".......r"]
    assert draw(sandbox, start, dict(op="FlipPixels", axis="Y", rect=[0, 0, 2, 2], **name))[:2] == ["r.......", "rg......"]
    # 時計回り 90 度。左上の赤は右上へ、その右の緑は右下へ動く。
    assert draw(sandbox, start, dict(op="RotatePixels", degrees=90, rect=[0, 0, 2, 2], **name))[:2] == ["rr......", ".g......"]
    assert draw(sandbox, start, dict(op="RotatePixels", degrees=90, **name))[:2] == ["......rr", ".......g"]
    assert draw(sandbox, ["rrr.....", *EMPTY[1:]], dict(op="RotatePixels", degrees=270, rect=[0, 0, 3, 1], **name))[:4] == [
        "r.......", "r.......", "r.......", "........"]
    assert draw(sandbox, start, dict(op="CopyPixels", rect=[0, 0, 2, 2], to=[1, 1], cut=True, **name))[:3] == [
        "........", ".rg.....", ".r......"]
    assert draw(sandbox, start, dict(op="CopyPixels", rect=[0, 0, 2, 2], to=[7, 7], **name))[7] == ".......r"
    assert draw(sandbox, start, dict(op="FillPixels", at=[7, 7], color="#00FF00", **name))[:2] == ["rggggggg", "rggggggg"]
    assert draw(sandbox, start, dict(op="ErasePixels", rect=[-3, 0, 4, 1], **name))[0] == ".g......"
    assert draw(sandbox, start, dict(op="ReplaceColor", rect=[0, 1, 8, 1], to="#00FF00", **{"from": "#FF0000"}, **name))[:2] == [
        "rg......", "g......."]
    assert draw(sandbox, start, dict(op="SetPixels", pixels=[[0, 0, "#00FF00"], [0, 0, "#FF0000"], [9, 0, "#FF0000"]], **name))[0] == "rg......"
    for item in (dict(op="FlipPixels", axis="X", rect=[7, 0, 2, 1]), dict(op="CopyPixels", rect=[0, 0, 9, 1], to=[0, 0]),
                 dict(op="FillPixels", at=[8, 0], color="#FF0000"), dict(op="DrawRect", rect=[0, 0, 0, 1], color="#FF0000")):
        assert refuse(sandbox, item | name)["code"] == "OUT_OF_RANGE"


def test_blend_once_per_stroke(sandbox):
    """太い線で同じ画素を何度通っても、合成は 1 回だけ。"""
    apply(sandbox, dict(op="DrawRect", element="soil/soil_0", rect=[0, 0, 8, 8], color="#000000", filled=True),
          dict(op="DrawLine", element="soil/soil_0", to=[7, 7], color="#80FFFFFF", size=3, blend=True, **{"from": [0, 0]}))
    assert set(map(tuple, image(sandbox).reshape(-1, 4).tolist())) == {(0, 0, 0, 255), (128, 128, 128, 255)}


def test_nearest_palette_applies_to_drawing(sandbox):
    apply(sandbox, dict(op="SetChipImage", id="grass", paletteMode="Nearest"),
          dict(op="DrawRect", element="grass/grass_0", rect=[0, 0, 8, 8], color="#10E010", filled=True))
    assert colors(image(sandbox, "grass/grass_0")) == [("#FF00FF00", 64)]


def test_reduce_colors(sandbox):
    pixels = [[x, y, f"#{y * 8 + x + 1:02X}{x * 30:02X}{y * 30:02X}{(x + y) * 15:02X}"] for x in range(8) for y in range(8)]
    pixels[0][2] = "#00000000"
    make = dict(op="SetPixels", element="soil/soil_0", pixels=pixels)
    for method in painting.DITHERINGS:
        apply(sandbox, make, dict(op="ReduceColors", elements=["soil/soil_0"], maxColors=4, dithering=method))
        result = image(sandbox)
        assert len(colors(result)) <= 4 and not result[0, 0].any() and (result[..., 3] == 0).sum() == 1
    found = refuse(sandbox, make, dict(op="ReduceColors", elements=["soil/soil_0"], maxColors=1))
    assert found["code"] == "COLOR_LIMIT_EXCEEDED" and found["operation"] == 1
    assert refuse(sandbox, dict(op="ReduceColors", elements=["soil/soil_0"], maxColors=1, palette="forest"))["code"] == "COLOR_LIMIT_EXCEEDED"
    apply(sandbox, make, dict(op="ReduceColors", elements=["soil/soil_0", "grass/grass_1"], maxColors=2, palette="forest"))
    assert {c for c, _ in colors(image(sandbox))} == {"#00000000", "#FF00FF00"}
    assert colors(image(sandbox, "grass/grass_1")) == [("#FF00FF00", 64)]


# ---- アニメーションとパレット


def test_animation_keys(sandbox):
    target = dict(chipImage="grass", id="wave")

    def frames(name):
        return [k["frame"] for k in load(sandbox).chips["grass"].animations["wave"]["tracks"].get(name, [])]
    apply(sandbox, dict(op="SetKeys", property="flipX", keys=[dict(frame=5, value=True), dict(frame=1, value=False)], **target),
          dict(op="SetKeys", property="flipX", keys=[dict(frame=3, value=True)], **target))
    assert frames("flipX") == [1, 3, 5]
    move = dict(op="MoveKeys", property="flipX", frames=[1, 3], delta=2, **target)
    found = refuse(sandbox, move)
    assert found["code"] == "CONFIRMATION_REQUIRED" and found["value"]["frames"] == [5]
    apply(sandbox, move | dict(overwrite=True))
    assert frames("flipX") == [3, 5]
    apply(sandbox, dict(op="MoveKeys", property="flipX", frames=[3], delta=10, copy=True, **target))
    assert frames("flipX") == [3, 5, 13]
    assert refuse(sandbox, dict(op="MoveKeys", property="flipX", frames=[3], delta=17, **target))["code"] == "OUT_OF_RANGE"
    assert refuse(sandbox, dict(op="DeleteKeys", property="flipX", frames=[4], **target))["code"] == "INVALID_VALUE"
    assert refuse(sandbox, dict(op="SetKeys", property="flipX", keys=[dict(frame=1, value=90)], **target))["code"] == "INVALID_VALUE"
    short = dict(op="SetAnimation", durationFrames=12, **target)
    assert refuse(sandbox, short)["value"]["keys"] == 2
    apply(sandbox, short | dict(allowTruncate=True))
    assert frames("flipX") == [3, 5] and frames("image") == [10]
    apply(sandbox, dict(op="DeleteKeys", property="image", frames=[10], **target),
          dict(op="CreateAnimation", chipImage="soil", id="new", tracks=dict(image=[dict(frame=0, value=dict(chipImage="soil", element="soil_0"))])))
    assert frames("image") == []
    made = load(sandbox).chips["soil"].animations["new"]
    assert (made["frameRate"], made["durationFrames"]) == (60, 60) and made["tracks"]["image"][0]["value"] == dict(element="soil_0")


def test_palettes(sandbox):
    apply(sandbox, dict(op="CreatePalette", id="used", maxColors=4, fromElements=["soil/soil_0", "grass/grass_0", "grass/grass_1"]),
          dict(op="CreatePalette", id="mixed", maxColors=16, colors=[dict(color="#111111"), dict(name="Color000", color="#222222"),
                                                                    dict(color="#333333")]))
    data = load(sandbox).palettes
    assert [c["color"] for c in data["used"]["colors"]] == ["#FF804020", "#FF00FF00", "#FF008000"]
    assert [c["name"] for c in data["mixed"]["colors"]] == ["Color001", "Color000", "Color002"]
    many = [dict(color=f"#0000{n:02X}") for n in range(5)]
    for item in (dict(op="SetPalette", id="forest", colors=many), dict(op="CreatePalette", id="a", maxColors=4, colors=many)):
        assert refuse(sandbox, item)["code"] == "COLOR_LIMIT_EXCEEDED"
    assert refuse(sandbox, dict(op="SetPalette", id="forest", colors=[dict(color="#00111111"), dict(color="#00000000")]))["code"] == "INVALID_VALUE"


# ---- 無作為な操作列


def random_operation(pick, data):
    """data の現在の ID を使った操作を 1 つ作る。失敗する指定も混ざる。"""
    number = lambda low, high: pick.randint(low, high)
    layer = lambda: number(0, len(data.layers) - (pick.random() < .95))
    attribute = lambda: pick.choice([*data.attributes, "none"])
    chip = lambda: pick.choice([*data.chips, "none"])
    elements = [f"{c}/{e}" for c, item in data.chips.items() for e in item.elements] + ["none/none"]
    element = lambda: pick.choice(elements)
    palette = lambda: pick.choice([*data.palettes, "none"])
    color = lambda: pick.choice(["#FF0000", "#00FF00", "#804020", "#00000000", "#80123456"])
    new = lambda: pick.choice("abcdefgh") + str(number(0, 3))
    rect = lambda: [number(0, 2), number(0, 1), number(1, 4), number(1, 3)]
    flag = lambda: pick.random() < .5
    animation = lambda: next(((dict(chipImage=c, id=pick.choice([*item.animations])))
                              for c, item in pick.sample([*data.chips.items()], len(data.chips)) if item.animations),
                             dict(chipImage="none", id="none"))
    kinds = [
        lambda: dict(op="AddLayer", index=number(0, 3), width=number(1, 9), height=number(1, 9)),
        lambda: dict(op="DeleteLayer", layer=layer()), lambda: dict(op="MoveLayer", layer=layer(), to=layer()),
        lambda: dict(op="SetBaseLayer", layer=layer()),
        lambda: dict(op="ResizeLayer", layer=layer(), width=number(1, 9), height=number(1, 9)),
        lambda: dict(op="SetLayer", layer=layer(), mode=pick.choice(["Static", "Auto", "Follow"]), name=new()),
        lambda: dict(op="FillRect", layer=layer(), rect=rect(), attribute=attribute()),
        lambda: dict(op="FloodFill", layer=layer(), at=[number(0, 4), number(0, 4)], attribute=pick.choice([attribute(), None])),
        lambda: dict(op="CopyRect", layer=layer(), rect=rect(), to=[number(-2, 5), number(-2, 5)], toLayer=layer(),
                     allowClip=flag(), cut=flag(), skipEmpty=flag()),
        lambda: dict(op="CreateAttribute", id=new(), chipImage=chip()),
        lambda: dict(op="DuplicateAttribute", id=attribute(), to=new()), lambda: dict(op="RenameAttribute", id=attribute(), to=new()),
        lambda: dict(op="DeleteAttribute", id=attribute()), lambda: dict(op="CreateChipImage", id=new()),
        lambda: dict(op="DuplicateChipImage", id=chip(), to=new(), shareImages=flag()),
        lambda: dict(op="RenameChipImage", id=chip(), to=new()), lambda: dict(op="DeleteChipImage", id=chip()),
        lambda: dict(op="DetachImage", id=chip()), lambda: dict(op="CreateElement", element=f"{chip()}/{new()}", copyFrom=element()),
        lambda: dict(op="RenameElement", element=element(), to=new()), lambda: dict(op="DeleteElement", element=element()),
        lambda: dict(op="DrawEllipse", element=element(), rect=rect(), color=color(), filled=flag(), size=3),
        lambda: dict(op="RotatePixels", element=element(), degrees=90), lambda: dict(op="FillPixels", element=element(), at=[1, 1], color=color()),
        lambda: dict(op="CopyPixels", element=element(), toElement=element(), rect=[1, 1, 3, 4], to=[number(-2, 7), 2], blend=flag()),
        lambda: dict(op="ReduceColors", elements=[element()], maxColors=number(1, 3)),
        lambda: dict(op="CreateAnimation", chipImage=chip(), id=new(), durationFrames=20),
        lambda: dict(op="SetKeys", **animation(), property="image", keys=[dict(
            frame=number(0, 12), value=dict(zip(("chipImage", "element"), element().split("/"))))]),
        lambda: dict(op="MoveKeys", **animation(), property="image", frames=[10], delta=number(-10, 5), copy=flag()),
        lambda: dict(op="SetAnimation", **animation(), durationFrames=number(5, 20)),
        lambda: dict(op="RenameAnimation", **animation(), to=new()), lambda: dict(op="DeleteAnimation", **animation()),
        lambda: dict(op="SetChipImage", id=chip(), palette=palette(), paletteMode=pick.choice(["Free", "Warn", "Nearest"])),
        lambda: dict(op="CreatePalette", id=new(), maxColors=4, fromElements=[element()]),
        lambda: dict(op="RenamePalette", id=palette(), to=new()), lambda: dict(op="DeletePalette", id=palette()),
    ]
    return pick.choice(kinds)()


@pytest.mark.parametrize("seed", range(6))
def test_random_operations_keep_data_valid(sandbox, seed):
    """どの操作列でも、成功すれば正しいデータになり、履歴でバイト単位に戻せる。失敗すれば何も変わらない。"""
    pick = random.Random(seed)
    states = [tree(sandbox.map)]
    root = ["--project", str(sandbox.root)]
    while len(states) < 25:
        data = load(sandbox)
        kept = copy.deepcopy((data.definition, {n: (v.definition, v.grid) for n, v in data.layers.items()}))
        items = [random_operation(pick, data) for _ in range(pick.choice([1, 1, 2, 3]))]
        before = tree(sandbox.root)
        try:
            result = apply(sandbox, *items, confirm=True)
        except (Problem, Problems) as exc:
            found = exc.items if isinstance(exc, Problems) else [exc]
            assert all(p.code != "INTERNAL_ERROR" for p in found) and tree(sandbox.root) == before, items
            continue
        after = load(sandbox)
        assert after.revision == result["revision"], items
        assert not [w for w in after.warnings if w.code == "UNKNOWN_FILE"], items
        assert kept[0] == data.definition and all(np.array_equal(v.grid, kept[1][n][1]) for n, v in data.layers.items())
        assert result["changed"] == (tree(sandbox.map) != states[-1]), items
        if result["changed"]:
            states.append(tree(sandbox.map))
    for expected in reversed(states[:-1]):
        assert execute(["undo", "Demo", *root])["success"]
        assert tree(sandbox.map) == expected
    for expected in states[1:]:
        assert execute(["redo", "Demo", *root])["success"]
        assert tree(sandbox.map) == expected
    assert execute(["redo", "Demo", *root])["exitCode"] == 3
