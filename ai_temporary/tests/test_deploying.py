"""デプロイ、出力データの読み込み、制作データとの描画の一致。"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
import struct
import time

import numpy as np
from PIL import Image
import pytest

from tile_map_master.adapters import json_io, runtime
from tile_map_master.application import deploying
from tile_map_master.cli import execute
from tile_map_master.core import atlas
from tile_map_master.core.forms import encode
from tile_map_master.core.model import Chip, Layer, MapData
from tile_map_master.core.problem import Problem, Problems
from tile_map_master.core.rendering import scene_from_map

from test_saving import ROOT, WORKERS, start, tree

DOCUMENTS = ROOT / "documents"
OUTPUT = "Output/Demo/"


def deploy(sandbox, *args):
    return execute(["deploy", "Demo", "--project", str(sandbox.root), *args])


def head(kind, **items):
    return dict(type=kind, formatVersion=1, **items)


def random_map(seed):
    """共有画像、姿勢、アニメーション、自動移動、未使用の素材を含むマップ。"""
    random = np.random.default_rng(seed)
    size = int(random.choice([8, 16, 24, 32]))
    names = [f"c{i}" for i in range(6)]
    colors = random.integers(0, 256, (12, 4), np.uint8)
    colors[:6, 3] = [0, 0, 255, 255, 255, 128]
    chips = {name: Chip(None, {}, {f"e{i}": colors[random.integers(0, 12, (size, size))] for i in range(3)}) for name in names}

    def image(name):
        owner = str(random.choice(names))
        return dict(element=f"e{random.integers(3)}") | ({} if owner == name else dict(chipImage=owner))

    def keys(value):
        frames = sorted(random.choice(9, int(random.integers(1, 4)), replace=False).tolist())
        return [dict(frame=f, value=value()) for f in frames]

    for name, chip in chips.items():
        pose = dict(rotation=int(random.choice([0, 90, 180, 270])), flipX=bool(random.integers(2)), color="#C0FF80FF")
        chip.definition = head("ChipImage", image=image(name), pose=pose)
        for number in range(2):
            chip.animations[f"a{number}"] = head(
                "ChipAnimation", frameRate=int(random.integers(1, 121)), durationFrames=9, tracks=dict(
                    image=keys(lambda: image(name)), flipY=keys(lambda: bool(random.integers(2))),
                    visible=keys(lambda: bool(random.integers(4)))))
        if random.integers(2):
            chip.definition["deployAnimation"] = "a1"
    attributes = {f"t{i}": head("TileAttribute", index=[7, 65535, 3, 1, 9][i], chipImage=str(random.choice(names))) for i in range(5)}
    layers = {}
    for number in range(3):
        height, width = random.integers(1, 9, 2).tolist()
        scroll = dict(mode=["Follow", "Auto", "Static"][number], offset=dict(x=int(random.integers(-9, 9)), y=2),
                      velocity=dict(x=Decimal("-7.25"), y=3), factor=dict(x=Decimal("0.5"), y=1))
        definition = head("TileMapLayer", width=width, height=height, pivot=dict(x=Decimal("0.5"), y=0), scroll=scroll)
        layers[number] = Layer(definition, random.integers(0, 5, (height, width)).astype(np.uint16))
    base = layers[0].definition
    return MapData(f"m{seed}", head("TileMap", chipSize=size, maxColors=16, layers=[0, 1, 2], baseLayer=dict(
        number=0, width=base["width"], height=base["height"])), head("MapEditor"), tuple(attributes), layers, attributes, chips)


def build(data, mode="MultipleOf8"):
    return deploying.build(data, mode)


@pytest.mark.parametrize("seed", range(25))
def test_output_draws_the_same(seed):
    data = random_map(seed)
    files = build(data, deploying.SIZE_MODES[seed % 2])
    assert files == build(data, deploying.SIZE_MODES[seed % 2])
    scene = deploying.check(data, files)
    # 1 ドット表示 4 枚、全チップの比較が時刻ごとに 1 回、全倍率と偶数・奇数で 10 枚、カメラ 4 か所以上。
    before = scene_from_map(data)
    assert deploying.compare(before, scene, (96, 54)) >= 18 + len(deploying.key_times(before))
    # 使っていない属性 t4 とアニメーション a0 は出力しない。
    used = {a["index"]: a["id"] for a in json.loads(files["Attributes.json"])["attributes"]}
    assert "t4" not in used.values() and list(used) == sorted(used)
    # マスは、属性の番号の 2 バイト値を、左上から行ごとに並べたもの。
    for number, layer in data.layers.items():
        cells = struct.unpack(f"<{layer.grid.size}H", files[f"GridMaps/Layer_{number}.bin"])
        assert [used.get(n) for n in cells] == [data.names[n - 1] if n else None for n in layer.grid.flat]
    assert all(a["id"] == "a1" for a in json.loads(files["Animations.json"])["animations"])
    assert re.search(rb'"(x|y|width|height)": \d', files["Map.json"])


def test_comparison_finds_differences():
    """比較が、画像・時刻・配置・姿勢のわずかな違いを見つける。"""
    data = random_map(1)
    files = build(data)
    document = json.loads(files["ChipImages.json"])
    look = next(c for c in document["chipImages"] if c["id"] == data.attributes[data.names[0]]["chipImage"])
    look["pose"]["rotation"] = (look["pose"]["rotation"] + 90) % 360
    animations = json.loads(files["Animations.json"])
    animations["animations"][0]["frameRate"] = animations["animations"][0]["frameRate"] % 120 + 1
    layer = json.loads(files["GridMaps/Layer_1.json"])
    layer["scroll"]["offset"]["x"] += 1
    for file, changed in (("ChipImages.json", document), ("Animations.json", animations), ("GridMaps/Layer_1.json", layer)):
        scene = runtime.load(files | {file: json.dumps(changed).encode()})
        with pytest.raises(Problem) as caught:
            deploying.compare(scene_from_map(data), scene, (96, 54))
        assert caught.value.code == "IMAGE_DIFFERENCE", file
    sheet = document["atlas"]
    pixels = np.array(Image.open(__import__("io").BytesIO(files["ChipImages.png"])))
    assert pixels.shape == (sheet["height"], sheet["width"], 4)
    pixels[0, 0, 0] ^= 1
    with pytest.raises(Problem):
        deploying.check(data, files | {"ChipImages.png": deploying.png_io.encode(pixels)})


@pytest.mark.parametrize("size, side", [(8, 204), (16, 113), (24, 78), (32, 60)])
@pytest.mark.parametrize("mode", deploying.SIZE_MODES)
def test_atlas_capacity(size, side, mode):
    count = side * side
    layout = atlas.plan(count, size, mode)
    assert (layout.width, layout.height, layout.columns) == (*[atlas.SIZE_MODES[mode](side * (size + 2))] * 2, side)
    with pytest.raises(Problem) as caught:
        atlas.plan(count + 1, size, mode)
    assert caught.value.code == "ATLAS_SIZE_EXCEEDED" and caught.value.place["value"]["capacity"] == count


@pytest.mark.parametrize("size, side", [(8, 204), (16, 113), (24, 78), (32, 60)])
def test_largest_output(size, side):
    """最大数の画像を使うマップを実際に出力し、読み直して全矩形を確かめる。"""
    count = side * side
    chips = {f"c{n:05}": Chip(head("ChipImage", image=dict(element="e")), {}, {
        "e": np.full((size, size, 4), [n & 255, n >> 8, size, 255], np.uint8)}) for n in range(count + 1)}
    attributes = {name: head("TileAttribute", index=n, chipImage=name) for n, name in enumerate(chips, 1)}
    width = 1024
    grid = np.zeros((count // width + 1, width), np.uint16)
    grid.flat[:count] = np.arange(1, count + 1)
    scroll = dict(mode="Follow", offset=dict(x=0, y=0), velocity=dict(x=0, y=0), factor=dict(x=1, y=1))
    layer = Layer(head("TileMapLayer", width=width, height=len(grid), pivot=dict(x=0, y=0), scroll=scroll), grid)
    data = MapData("large", head("TileMap", chipSize=size, maxColors=4, layers=[0], baseLayer=dict(
        number=0, width=width, height=len(grid))), {}, tuple(attributes), {0: layer}, attributes, chips)
    began = time.perf_counter()
    scene = deploying.check(data, build(data))
    print(f"{size}px {count}: {time.perf_counter() - began:.1f}s")
    assert len(scene.looks) == count
    grid.flat[count] = count + 1
    with pytest.raises(Problem) as caught:
        build(data)
    assert caught.value.code == "ATLAS_SIZE_EXCEEDED"


def test_atlas_layout():
    layout = atlas.plan(1000, 8, "MultipleOf8")
    assert (layout.width, layout.height, layout.columns) == (320, 320, 32)
    layout = atlas.plan(2, 16, "MultipleOf8")
    assert (layout.width, layout.height, layout.position(1)) == (40, 24, (19, 1))
    assert (lambda x: (x.width, x.height))(atlas.plan(2, 16, "PowerOfTwo")) == (64, 32)
    images = [np.arange(64 * 4, dtype=np.uint8).reshape(8, 8, 4)] * 3
    sheet = atlas.pack(images, atlas.plan(3, 8, "MultipleOf8"))
    assert np.array_equal(sheet[1:9, 1:9], images[0])
    assert sheet[0, 0].tolist() == images[0][0, 0].tolist() and sheet[9, 9].tolist() == images[0][7, 7].tolist()
    assert np.array_equal(sheet[0, 1:9], images[0][0]) and np.array_equal(sheet[1:9, 9], images[0][:, 7])


def test_document_examples():
    text = (DOCUMENTS / "09-Deployment.md").read_text("utf-8")
    kinds = []
    for source in re.findall(r"```json\n(.*?)```", text, re.S):
        data = json_io.parse(source.encode())
        problems = []
        assert json_io.load(source.encode(), data["type"], problems.append) == data, [p.message for p in problems]
        # 出力では何も省略しないので、例の文字列がそのまま出力の書式になる。
        assert encode(data).decode() == source
        kinds.append(data["type"])
    assert sorted(kinds) == [k for k in json_io.KINDS if k.startswith("Runtime")]


# ---- deploy コマンド


def test_deploy_command(sandbox):
    before = tree(sandbox.map)
    dry = deploy(sandbox, "--dry-run", "--verify")["data"]
    assert tree(sandbox.map) == before and dry["committed"] is False and dry["comparedImages"] > 40
    done = deploy(sandbox)
    assert done["success"] and done["data"] == {k: v for k, v in dry.items() if k != "comparedImages"} | dict(committed=True)
    assert done["data"]["atlas"] == dict(width=24, height=24, sizeMode="MultipleOf8", imageCount=3)
    after = tree(sandbox.map)
    assert after.keys() - before.keys() == set(done["data"]["outputFiles"]) | {runtime.RECORD}
    assert {k: after[k] for k in before} == before
    assert after[OUTPUT + "GridMaps/Layer_0.bin"] == struct.pack("<24H", *[0] * 12, 1, 1, 0, 0, 2, 0, *[1] * 6)
    # 制作データが同じなら、もう一度実行しても何も書かない。
    again = deploy(sandbox)["data"]
    assert again["changed"] is again["committed"] is False and tree(sandbox.map) == after

    def status():
        return execute(["info", "Demo", "--project", str(sandbox.root)])["data"]["output"]
    assert status() == dict(exists=True, upToDate=True)
    assert execute(["validate", "Demo", "--project", str(sandbox.root)])["warnings"] == []
    sandbox.change("Map.json", displayName="変更後")
    assert status() == dict(exists=True, upToDate=False)
    assert deploy(sandbox)["data"]["modifiedFiles"] == [OUTPUT + "Map.json"]
    assert deploy(sandbox, "--size-mode", "power-of-two")["data"]["atlas"]["width"] == 32


def test_empty_map(sandbox):
    """使わなくなった画像とレイヤーは、出力からも消える。"""
    assert deploy(sandbox)["success"]
    for number, size in ((0, (6, 4)), (1, (3, 2))):
        sandbox.put(f"GridMaps/Layer_{number}.json", sandbox.layer(*size, []))
    sandbox.change("Map.json", layers=[0])
    (sandbox.map / "GridMaps/Layer_1.json").unlink()
    done = deploy(sandbox, "--verify")["data"]
    assert done["atlas"] is None and done["deletedFiles"] == [OUTPUT + "ChipImages.png", OUTPUT + "GridMaps/Layer_1.bin", OUTPUT + "GridMaps/Layer_1.json"]
    assert not (sandbox.map / OUTPUT / "ChipImages.png").exists()
    assert json.loads((sandbox.map / OUTPUT / "ChipImages.json").read_bytes()) == head(
        "RuntimeChipImages", atlas=None, regions=[], chipImages=[])


def test_foreign_files(sandbox):
    assert deploy(sandbox)["success"]
    sandbox.put(OUTPUT + "memo/note.txt", b"memo")
    sandbox.put(OUTPUT + "Map.json", b"edited")
    before = tree(sandbox.root)
    result = deploy(sandbox)
    assert result["exitCode"] == 6 and result["errors"][0]["value"] == dict(files=[OUTPUT + "Map.json", OUTPUT + "memo/note.txt"])
    assert "EXTERNAL_MODIFICATION" in [w["code"] for w in deploy(sandbox, "--dry-run")["warnings"]]
    assert tree(sandbox.root) == before
    done = deploy(sandbox, "--confirm")["data"]
    assert done["deletedFiles"] == [OUTPUT + "memo/note.txt"] and done["modifiedFiles"] == [OUTPUT + "Map.json"]
    assert not (sandbox.map / OUTPUT / "memo").exists()
    # 記録が失われても、内容が同じ出力は書き換えられたとみなさない。
    (sandbox.map / runtime.RECORD).write_bytes(b"{")
    assert deploy(sandbox)["success"] and deploy(sandbox)["data"]["changed"] is False


def test_deploy_refusals(sandbox):
    from tile_map_master.adapters.png_io import encode as png
    assert deploy(sandbox)["success"]
    pixels = np.zeros((8, 8, 4), np.uint8)
    pixels[0, :5] = [[i, 0, 0, 255] for i in range(5)]
    before = None
    for file, data, code in (
            ("ChipImages/grass/Elements/grass_1.png", png(pixels), "COLOR_LIMIT_EXCEEDED"),
            ("Attributes/soil.json", b"{", "INVALID_JSON")):
        sandbox.put(file, data)
        before = tree(sandbox.root)
        result = deploy(sandbox)
        assert result["exitCode"] == 3 and code in [e["code"] for e in result["errors"]]
        assert tree(sandbox.root) == before
    assert deploy(sandbox, "--expect-revision", "x")["exitCode"] == 3


def test_unused_image_may_exceed_colors(sandbox):
    from tile_map_master.adapters.png_io import encode as png
    pixels = np.zeros((8, 8, 4), np.uint8)
    pixels[0, :5] = [[i, 0, 0, 255] for i in range(5)]
    sandbox.put("ChipImages/grass/Elements/unused.png", png(pixels))
    result = deploy(sandbox)
    assert result["success"] and [w["code"] for w in result["warnings"]] == ["COLOR_LIMIT_EXCEEDED"]
    assert deploy(sandbox, "--expect-revision", "x")["exitCode"] == 6


def test_kill_at_every_file_change(sandbox, tmp_path):
    """公開の途中で強制終了しても、前回か今回の出力のどちらかに揃う。"""
    assert deploy(sandbox)["success"]
    previous = tree(sandbox.root)
    sandbox.put("GridMaps/Layer_1.json", sandbox.layer(3, 2, [{"y": 0, "runs": [[0, 3, "soil"]]}]))
    sandbox.put("GridMaps/Layer_0.json", sandbox.layer(6, 4, []))
    before = tree(sandbox.root)
    sandbox.age()

    def attempt(number):
        root = tmp_path / f"run{number}"
        shutil.copytree(sandbox.root, root)
        process = start([ROOT / "ai_temporary/tests/killer.py"], number, "deploy", "Demo", "--project", root)
        _, errors = process.communicate()
        empty = tmp_path / f"empty{number}.json"
        empty.write_bytes(json.dumps(head("Operations", operations=[])).encode())
        assert execute(["apply", "Demo", "--input", str(empty), "--project", str(root)])["success"]
        return process.returncode, errors, tree(root)

    status, errors, after = attempt(0)
    assert status == 0 and after != before
    assert before["Maps/Demo/" + OUTPUT + "ChipImages.png"] == previous["Maps/Demo/" + OUTPUT + "ChipImages.png"]
    count = int(errors.split()[-1])
    print(f"kill points: {count}")
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(attempt, range(1, count + 1)))
    assert {status for status, _, _ in results} == {99}
    finals = [final == after for _, _, final in results]
    assert all(final in (before, after) for _, _, final in results) and set(finals) == {True, False}


def test_open_output_file_keeps_previous(sandbox):
    """ゲームが出力ファイルを開いていて置き換えられないときは、前回の出力を保つ。"""
    assert deploy(sandbox)["success"]
    sandbox.change("Map.json", displayName="変更後")
    sandbox.put("GridMaps/Layer_0.json", sandbox.layer(6, 4, []))
    before = tree(sandbox.root)
    with (sandbox.map / OUTPUT / "Map.json").open("rb"):
        result = deploy(sandbox)
    assert result["exitCode"] == 4 and result["errors"][0]["code"] == "WRITE_FAILED"
    assert tree(sandbox.root) == before
    assert deploy(sandbox)["success"]


@pytest.mark.parametrize("folder, name", [("Forest", "forest_01"), ("Ruins", "ruins_01")])
def test_sample(tmp_path, folder, name):
    """リポジトリの見本が、現在のツールでも同じ出力になる。"""
    root = tmp_path / folder
    shutil.copytree(ROOT / "Samples" / folder, root, ignore=shutil.ignore_patterns("History"))
    result = execute(["deploy", name, "--verify", "--strict", "--project", str(root)])
    assert result["success"], result["errors"]
    assert result["data"]["changed"] is False


def test_numbers_are_added_once(sandbox):
    """番号のない以前のデータには、ID の順で番号を付け、最初のデプロイで保存する。"""
    for name in ("grass", "soil"):
        sandbox.change(f"Attributes/{name}.json", index=None)
    before = tree(sandbox.map)
    dry = deploy(sandbox, "--dry-run")["data"]
    assert tree(sandbox.map) == before
    done = deploy(sandbox, "--verify")
    assert done["success"] and done["data"]["modifiedFiles"] == dry["modifiedFiles"] == ["Attributes/grass.json", "Attributes/soil.json"]
    assert [sandbox.read(f"Attributes/{name}.json")["index"] for name in ("grass", "soil")] == [1, 2]
    assert deploy(sandbox)["data"]["changed"] is False
    assert execute(["info", "Demo", "--project", str(sandbox.root)])["data"]["output"]["upToDate"]
    assert execute(["undo", "Demo", "--project", str(sandbox.root)])["success"]
    assert "index" not in sandbox.read("Attributes/soil.json")


def test_former_output_is_old(sandbox):
    """以前の形式の出力は、制作データが同じでも古いとみなし、確認なしに作り直す。"""
    assert deploy(sandbox)["success"]
    record = {k: v for k, v in sandbox.read(runtime.RECORD).items() if k != "output"}
    sandbox.put(runtime.RECORD, record)
    assert execute(["info", "Demo", "--project", str(sandbox.root)])["data"]["output"] == dict(exists=True, upToDate=False)
    assert deploy(sandbox)["data"]["changed"] and sandbox.read(runtime.RECORD)["output"] == 2


# ---- 出力データの読み込みと描画


def test_render_deployed(sandbox, tmp_path):
    def render(*args):
        output = tmp_path / "a.png"
        result = execute(["render", "Demo", "--output", str(output), "--project", str(sandbox.root), *args])
        return result, output.read_bytes() if result["success"] else None
    result, image = render("--source", "deployed")
    assert result["data"]["source"] == "authoring" and result["warnings"][0]["code"] == "OUTPUT_NOT_FOUND"
    assert render("--source", "deployed", "--strict")[0]["exitCode"] == 3
    assert deploy(sandbox)["success"]
    for args in ([], ["--time", "1.5", "--zoom", "200", "--camera", "3,-4", "--grid", "on"], ["--view", "dots"], ["--layers", "1"]):
        result, image = render("--source", "deployed", *args)
        assert result["data"]["source"] == "deployed" and result["warnings"] == [] and image == render(*args)[1]
    assert render("--source", "deployed", "--animation", "grass/wave")[0]["exitCode"] == 2
    # 出力からの描画は、制作データの内容に影響されない。
    image = render("--source", "deployed")[1]
    sandbox.put("Attributes/soil.json", b"{")
    assert render("--source", "deployed")[1] == image and render()[0]["exitCode"] == 3
    # 出力が壊れているときは、制作データに切り替えない。
    sandbox.put(OUTPUT + "Attributes.json", b"{")
    result = render("--source", "deployed")[0]
    assert result["exitCode"] == 3 and result["errors"][0]["file"] == OUTPUT + "Attributes.json"


@pytest.mark.parametrize("file, change, code", [
    ("Map.json", lambda d: d.update(layers=[0, 1, 2, 3]), "MISSING_FILE"),
    ("Map.json", lambda d: d["baseLayer"].update(width=99), "INVALID_VALUE"),
    ("Map.json", lambda d: d.update(type="TileMap"), "INVALID_VALUE"),
    ("Attributes.json", lambda d: d["attributes"].pop(), "UNKNOWN_ID"),
    ("Attributes.json", lambda d: d["attributes"].reverse(), "INVALID_VALUE"),
    ("Attributes.json", lambda d: d["attributes"][0].pop("strings"), "INVALID_VALUE"),
    ("Attributes.json", lambda d: d["attributes"][1].update(index=d["attributes"][0]["index"]), "INVALID_VALUE"),
    ("Attributes.json", lambda d: d["attributes"][0].update(index=2), "UNKNOWN_ID"),
    ("GridMaps/Layer_0.json", lambda d: d.update(width=d["width"] + 1), "INVALID_VALUE"),
    ("GridMaps/Layer_0.json", lambda d: d.update(type="TileMapLayer"), "INVALID_VALUE"),
    ("GridMaps/Layer_0.json", lambda d: d.update(cells="Layer_7.bin"), "MISSING_FILE"),
    ("ChipImages.json", lambda d: d["regions"].pop(), "UNKNOWN_ID"),
    ("ChipImages.json", lambda d: d["regions"][0].update(x=0), "OUT_OF_RANGE"),
    ("ChipImages.json", lambda d: d["regions"][0].update(x=d["atlas"]["width"] - 8), "OUT_OF_RANGE"),
    ("ChipImages.json", lambda d: d["atlas"].update(width=d["atlas"]["width"] + 8), "INVALID_IMAGE"),
    ("ChipImages.json", lambda d: d.update(atlas=None), "INVALID_VALUE"),
    ("Animations.json", lambda d: d["animations"].clear(), "UNKNOWN_ID"),
])
def test_broken_output(file, change, code):
    files = build(random_map(1))
    document = json.loads(files[file])
    change(document)
    with pytest.raises(Problems) as caught:
        runtime.load(files | {file: json.dumps(document).encode()})
    assert code in [p.code for p in caught.value.items]
    missing = dict(files)
    del missing[file]
    with pytest.raises(Problems):
        runtime.load(missing)
