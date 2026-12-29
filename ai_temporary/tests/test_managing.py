"""マップの管理、保存履歴、取り込み、自動復旧。"""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import struct
import zlib

import numpy as np
from PIL import Image, PngImagePlugin
import pytest

from tile_map_master.adapters import autosaves, history, png_io
from tile_map_master.adapters.project import Project
from tile_map_master.application import managing, operations as ops
from tile_map_master.application.editing import Edit
from tile_map_master.cli import execute
from tile_map_master.core.images import colors

from test_saving import ROOT, WORKERS, operations, start, tree

PAINT = dict(op="DrawRect", element="soil/soil_0", rect=[0, 0, 4, 4], color="#123456", filled=True)


@pytest.fixture
def run(sandbox, tmp_path):
    def call(command, *args, code=0):
        result = execute([command, *map(str, args), "--project", str(sandbox.root)])
        assert result["exitCode"] == code, (result["errors"], result["warnings"])
        return result
    return call


@pytest.fixture
def send(run, tmp_path):
    def call(*items, options=(), code=0):
        file = tmp_path / "Operations.json"
        file.write_bytes(operations(items))
        return run("apply", "Demo", "--input", file, *options, code=code)
    return call


def warned(result):
    return [w["code"] for w in result["warnings"]]


# ---- マップ


def test_duplicate(sandbox, run):
    run("deploy", "Demo")
    sandbox.put("memo.txt", b"memo")
    result = run("duplicate", "Demo", "--to", "Copy")
    assert result["data"]["revision"] == run("info", "Demo")["data"]["revision"]
    copied = tree(sandbox.root / "Maps/Copy")
    assert copied == {k: v for k, v in tree(sandbox.map).items()
                      if not k.startswith("Output/") and k not in ("memo.txt", ".TileMapMaster/Deploy.json")}
    for name in ("Copy", "demo", "nul"):
        assert run("duplicate", "Demo", "--to", name, code=3)["errors"][0]["code"] in ("DUPLICATE_ID", "INVALID_ID")


def test_rename(sandbox, run, send):
    run("deploy", "Demo")
    send(PAINT)
    sandbox.put("memo.txt", b"memo")
    before = tree(sandbox.map)
    dry = run("rename", "Demo", "--to", "New", "--dry-run")
    assert warned(dry) == ["HISTORY_DISCARDED"] and tree(sandbox.map) == before
    run("rename", "Demo", "--to", "New", "--strict", code=3)
    revision = run("info", "Demo")["data"]["revision"]
    assert run("rename", "Demo", "--to", "New")["data"]["revision"] == revision
    assert not sandbox.map.exists()
    after = tree(sandbox.root / "Maps/New")
    record = json.loads(after.pop(".TileMapMaster/Deploy.json"))
    before.pop(".TileMapMaster/Deploy.json")
    assert after == {k.replace("Output/Demo/", "Output/New/"): v for k, v in before.items()} and record["source"] == ""
    assert run("info", "New")["data"]["output"] == dict(exists=True, upToDate=False)
    assert run("history", "New")["data"]["count"] == 0
    # 以前の出力は管理対象のままなので、確認なしで置き換えられる。
    run("deploy", "New", "--verify")
    assert json.loads((sandbox.root / "Maps/New/Output/New/Map.json").read_bytes())["id"] == "New"
    assert run("rename", "New", "--to", "NEW", code=3)["errors"][0]["code"] == "DUPLICATE_ID"


def test_delete(sandbox, run, send):
    send(PAINT)
    before = tree(sandbox.root)
    (sandbox.map / "Empty/Folder").mkdir(parents=True)
    found = run("delete", "Demo", code=7)["errors"][0]
    assert found["value"]["generations"] == 1
    assert "CONFIRMATION_REQUIRED" in warned(run("delete", "Demo", "--dry-run"))
    assert tree(sandbox.root) == before
    run("delete", "Demo", "--confirm")
    assert not sandbox.map.exists() and not (sandbox.root / history.FOLDER / "Demo").exists()
    assert run("list")["data"]["count"] == 0
    # 同じ ID で作り直しても、以前の履歴は現れない。
    run("create", "Demo", "--width", 2, "--height", 2, "--colors", 4)
    assert run("history", "Demo")["data"]["count"] == 0


def test_broken_map_can_be_renamed(sandbox, run):
    sandbox.put("Map.json", b"{")
    run("rename", "Demo", "--to", "Broken")
    assert (sandbox.root / "Maps/Broken/Map.json").read_bytes() == b"{"


# ---- 保存履歴


def test_undo_and_redo(sandbox, run, send):
    first = tree(sandbox.map)
    send(PAINT, options=["--message", "色を変更"])
    second = tree(sandbox.map)
    result = send(dict(op="RenameChipImage", id="soil", to="mud"), dict(op="DeleteLayer", layer=1))["data"]
    third = tree(sandbox.map)
    listed = run("history", "Demo")["data"]
    assert (listed["count"], listed["undoCount"], listed["redoCount"]) == (2, 2, 0)
    assert listed["generations"][1]["message"] == "色を変更" and listed["generations"][0]["command"] == "apply"
    dry = run("undo", "Demo", "--dry-run")["data"]
    assert tree(sandbox.map) == third and dry["committed"] is False
    done = run("undo", "Demo", "--expect-revision", result["revision"])["data"]
    assert tree(sandbox.map) == second and done == dry | dict(committed=True)
    assert not (sandbox.map / "ChipImages/mud").exists()
    assert run("undo", "Demo")["data"]["generation"]["message"] == "色を変更"
    assert tree(sandbox.map) == first
    run("undo", "Demo", code=3)
    run("redo", "Demo")
    assert tree(sandbox.map) == second
    # 新しい保存を行うと、やり直し用の世代を破棄する。
    send(dict(op="SetMap", displayName="分岐"))
    run("redo", "Demo", code=3)
    assert run("history", "Demo")["data"]["count"] == 2
    folders = [p for p in (sandbox.root / history.FOLDER / "Demo").iterdir() if p.is_dir()]
    assert len(folders) == 2


def test_undo_counts_cells(send, run):
    assert send(dict(op="FillRect", layer=1, rect=[0, 0, 3, 2], attribute="soil"))["data"]["changedCells"] == 6
    assert run("undo", "Demo")["data"]["changedCells"] == 6


def test_undo_refuses_external_changes(sandbox, run, send):
    send(PAINT)
    sandbox.change("Attributes/grass.json", name="外部")
    before = tree(sandbox.root)
    run("undo", "Demo", code=6)
    assert tree(sandbox.root) == before
    sandbox.change("Attributes/grass.json", name="草")
    # 元の内容に戻せば、取り消せる。
    run("undo", "Demo")


def test_history_is_limited(sandbox, run, send, monkeypatch):
    monkeypatch.setattr(history, "GENERATIONS", 3)
    states = [tree(sandbox.map)]
    for number in range(5):
        send(dict(op="SetMap", displayName=f"{number}"))
        states.append(tree(sandbox.map))
    assert run("history", "Demo")["data"]["count"] == 3
    for expected in states[-2:1:-1]:
        run("undo", "Demo")
        assert tree(sandbox.map) == expected
    run("undo", "Demo", code=3)


def test_history_capacity(sandbox, run, send, monkeypatch):
    """全マップの合計で古い世代から除き、残せない保存では警告する。"""
    run("duplicate", "Demo", "--to", "Other")
    send(dict(op="SetMap", displayName="1"))
    send(dict(op="SetMap", displayName="2"))
    size = run("history", "Demo")["data"]["generations"][0]["size"]
    monkeypatch.setattr(history, "CAPACITY", size * 2 + 50)
    sandbox.map = sandbox.root / "Maps/Other"
    run("import", "Other", "--palette-file", sandbox.put("../../small.json", sandbox.head("TilePalette", maxColors=4, colors=[])),
        "--palette", "p")
    assert run("history", "Other")["data"]["count"] == 1 and run("history", "Demo")["data"]["count"] < 2
    monkeypatch.setattr(history, "CAPACITY", 10)
    result = send(dict(op="SetMap", displayName="3"), options=["--strict"], code=3)
    assert "HISTORY_NOT_KEPT" in warned(result) and run("info", "Demo")["data"]["displayName"] == "2"
    assert "HISTORY_NOT_KEPT" in warned(send(dict(op="SetMap", displayName="3")))
    assert run("history", "Demo")["data"]["count"] == 0


def test_broken_history_is_ignored(sandbox, run, send):
    send(PAINT)
    (sandbox.root / history.index_path("Demo")).write_bytes(b"{")
    assert run("history", "Demo")["data"]["count"] == 0
    send(dict(op="SetMap", displayName="1"))
    assert run("history", "Demo")["data"]["count"] == 1


def consistent(root):
    """一覧にある世代の内容がすべて揃っていること。"""
    for folder in (root / history.FOLDER).iterdir() if (root / history.FOLDER).is_dir() else ():
        for item in history.read(root, folder.name)["generations"]:
            for part in ("Original", "Modified"):
                history.contents(root, folder.name, item["id"], part)


@pytest.mark.parametrize("command", [
    ["undo", "Demo"], ["rename", "Demo", "--to", "New"], ["delete", "Demo", "--confirm"], ["recover"], ["apply"]])
def test_kill_at_every_file_change(sandbox, tmp_path, send, run, command):
    """マップの管理と履歴の操作も、どこで止まっても前後どちらかの状態に戻る。"""
    send(dict(op="RenameChipImage", id="soil", to="mud"), dict(op="FillRect", layer=1, rect=[0, 0, 1, 1], attribute="soil"))
    if command == ["recover"]:
        token = save_unsaved(sandbox, dict(op="DeleteLayer", layer=1))
        command = ["recover", "Demo", "--id", token]
    elif command == ["apply"]:
        command = ["apply", "Demo", "--input", tmp_path / "More.json"]
        (tmp_path / "More.json").write_bytes(operations([dict(op="RenameAttribute", id="soil", to="earth")]))

    def attempt(number):
        root = tmp_path / f"run{number}"
        shutil.copytree(sandbox.root, root)
        process = start([ROOT / "ai_temporary/tests/killer.py"], number, *command, "--project", root)
        _, errors = process.communicate()
        # 復旧を行う書き込みコマンドとして、別のマップを作って消す。
        for args in (["create", "Temp", "--width", "1", "--height", "1", "--colors", "4"], ["delete", "Temp", "--confirm"]):
            assert execute([*args, "--project", str(root)])["success"], number
        consistent(root)
        return process.returncode, errors, tree(root / "Maps")

    sandbox.age()
    before = tree(sandbox.root / "Maps")
    status, errors, after = attempt(0)
    assert status == 0 and after != before
    count = int(errors.split()[-1])
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(attempt, range(1, count + 1)))
    print(f"kill points: {command[0]} {count}")
    assert {status for status, _, _ in results} == {99}
    assert [n for n, (_, _, final) in enumerate(results, 1) if final not in (before, after)] == []
    assert {final == after for _, _, final in results} == {False, True}


# ---- PNG とパレット


def png(path, pixels, mode=None, **options):
    picture = Image.fromarray(np.asarray(pixels, np.uint8))
    (picture.convert(mode) if mode else picture).save(path, "PNG", **options)
    return path


def element(run, name):
    data = run("pixels", "Demo", "--element", name)["data"]
    return [[data["colors"][i] for i in row] for row in data["rows"]]


def test_import_image(sandbox, run, tmp_path):
    plain = np.full((8, 8, 4), [10, 20, 30, 255], np.uint8)
    plain[0, 0] = [200, 0, 0, 0]
    file = png(tmp_path / "a.png", plain)
    made = run("import", "Demo", "--image", file, "--element", "new/body", "--message", "追加")["data"]
    assert made["createdFiles"] == ["ChipImages/new/Elements/body.png", "ChipImages/new/new.json"]
    assert element(run, "new/body")[0][:2] == ["#00C80000", "#FF0A141E"]
    assert run("import", "Demo", "--image", file, "--element", "new/body")["data"]["changed"] is False
    run("import", "Demo", "--image", file, "--element", "soil/soil_0")
    assert element(run, "soil/soil_0")[1][1] == "#FF0A141E"
    assert run("history", "Demo")["data"]["generations"][1]["command"] == "import"
    for mode, expected in (("L", "#FF121212"), ("P", "#FF0A141E"), ("RGB", "#FF0A141E")):
        run("import", "Demo", "--image", png(tmp_path / "b.png", plain, mode), "--element", "new/b")
        assert element(run, "new/b")[4][4] == expected
    run("import", "Demo", "--image", file, "--element", "new/BODY", code=3)
    run("import", "Demo", "--image", file, "--element", "palettes/a", code=3)


def test_import_sizes(sandbox, run, tmp_path):
    """画素ごとに違う値にして、どの画素が使われたかを確かめる。"""
    def numbered(width, height):
        x, y = np.meshgrid(range(width), range(height))
        return np.stack([x, y, np.zeros_like(x), np.full_like(x, 255)], -1)

    def use(width, height, mode, align=None, code=0):
        file = png(tmp_path / "a.png", numbered(width, height))
        options = ["--align", align] if align else []
        return run("import", "Demo", "--image", file, "--element", "new/a", "--mode", mode, *options, code=code)
    sandbox.change("Map.json", maxColors=256)
    use(8, 9, "error", code=3)
    use(9, 8, "pad", code=3)
    use(7, 9, "crop", code=3)
    for align, x, y in ((None, 1, 1), ("left-top", 0, 0), ("right-center", 3, 1), ("center-bottom", 1, 3)):
        use(11, 11, "crop", align)
        assert element(run, "new/a")[0][0] == f"#FF{x:02X}{y:02X}00" and element(run, "new/a")[7][7] == f"#FF{x + 7:02X}{y + 7:02X}00"
        use(5, 5, "pad", align)
        found = element(run, "new/a")
        assert found[y][x] == "#FF000000" and found[y + 4][x + 4] == "#FF040400"
        assert sum(c != "#00000000" for row in found for c in row) == 25
    use(16, 4, "resize")
    assert element(run, "new/a")[0][:3] == ["#FF010000", "#FF030000", "#FF050000"] and element(run, "new/a")[7][7] == "#FF0F0300"


def test_import_colors(sandbox, run, tmp_path):
    pixels = np.zeros((8, 8, 4), np.uint8)
    pixels[..., 0] = np.arange(64).reshape(8, 8)
    pixels[..., 3] = 255
    file = png(tmp_path / "a.png", pixels)
    assert run("import", "Demo", "--image", file, "--element", "new/a", code=3)["errors"][0]["code"] == "COLOR_LIMIT_EXCEEDED"
    for method in ("none", "bayer-4x4", "floyd-steinberg"):
        run("import", "Demo", "--image", file, "--element", "new/a", "--reduce-colors", 3, "--dithering", method)
        assert run("colors", "Demo", "--element", "new/a")["data"]["elements"][0]["colorCount"] == 3


def test_import_rejects_unusual_files(sandbox, run, tmp_path):
    plain = np.full((8, 8, 4), 255, np.uint8)
    frames = [Image.fromarray(plain), Image.fromarray(plain // 2)]
    frames[0].save(tmp_path / "apng.png", save_all=True, append_images=frames[1:])
    png(tmp_path / "large.png", np.zeros((1, 4097, 4), np.uint8))
    (tmp_path / "text.png").write_bytes(b"text")
    whole = png(tmp_path / "a.png", plain).read_bytes()
    (tmp_path / "short.png").write_bytes(whole[:-30])
    for name in ("apng", "large", "text", "short"):
        result = run("import", "Demo", "--image", tmp_path / f"{name}.png", "--element", "new/a", "--mode", "resize", code=3)
        assert result["errors"][0]["code"] == "INVALID_IMAGE"
    run("import", "Demo", "--image", tmp_path / "none.png", "--element", "new/a", code=4)
    info = PngImagePlugin.PngInfo()
    info.add(b"gAMA", struct.pack(">I", 45455))
    file = png(tmp_path / "gamma.png", plain, pnginfo=info, icc_profile=b"profile")
    assert warned(run("import", "Demo", "--image", file, "--element", "new/a")) == ["COLOR_PROFILE_IGNORED"] * 2


def test_sixteen_bit_png():
    """全フィルターと色形式で、四捨五入した値になる。"""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    random = np.random.default_rng(5)
    for kind, channels in ((0, 1), (2, 3), (4, 2), (6, 4)):
        values = random.integers(0, 65536, (8, 8, channels), np.uint16)
        raw = b"".join(b"\0" + row.astype(">u2").tobytes() for row in values)
        data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 16, kind, 0, 0, 0)) \
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
        expected = np.full((8, 8, 4), 255)
        scaled = np.floor(values / 257 + 0.5).astype(int)
        expected[..., :3] = scaled[..., :3] if channels > 2 else scaled[..., :1]
        if channels in (2, 4):
            expected[..., 3] = scaled[..., -1]
        assert np.array_equal(png_io.read_external(data)[0], expected)


def test_palette_files(sandbox, run, tmp_path):
    output = tmp_path / "Out.json"
    run("export-palette", "Demo", "--palette", "forest", "--output", output)
    exported = json.loads(output.read_bytes())
    assert exported["type"] == "TilePalette" and exported["colors"][1] == dict(name="葉", color="#FF00FF00")
    run("import", "Demo", "--palette-file", output, "--palette", "again")
    assert run("get", "Demo", "--palette", "again")["data"]["definition"] == exported
    assert run("import", "Demo", "--palette-file", output, "--palette", "forest", code=7)["errors"][0]["code"] == "CONFIRMATION_REQUIRED"
    run("import", "Demo", "--palette-file", output, "--palette", "forest", "--confirm")
    other = dict(type="Palette", formatVersion=2, name="絵", memo="説明", maxColors=4, colors=[dict(name="a", color="#80112233")])
    output.write_text(json.dumps(other), "utf-8")
    run("import", "Demo", "--palette-file", output, "--palette", "sprite")
    assert run("get", "Demo", "--palette", "sprite")["data"]["definition"] == other | dict(type="TilePalette", formatVersion=1)
    # 0.1.0 までに書き出したパレットも読める。
    former = {key: value for key, value in exported.items() if key != "name"} | dict(displayName="旧")
    output.write_text(json.dumps(former), "utf-8")
    run("import", "Demo", "--palette-file", output, "--palette", "former")
    assert run("get", "Demo", "--palette", "former")["data"]["definition"]["name"] == "旧"
    for change, code in ((dict(formatVersion=1), "UNSUPPORTED_VERSION"), (dict(type="TileMap"), "INVALID_VALUE"),
                         (dict(extra=1), "INVALID_VALUE")):
        output.write_text(json.dumps(other | change), "utf-8")
        assert run("import", "Demo", "--palette-file", output, "--palette", "x", code=3)["errors"][0]["code"] == code
    run("export-palette", "Demo", "--palette", "forest", "--output", sandbox.map / "Map.json", code=2)


@pytest.mark.parametrize("args", [
    [], ["--image", "a.png"], ["--image", "a.png", "--palette-file", "b.json"], ["--palette-file", "b.json"],
    ["--palette-file", "b.json", "--palette", "a", "--mode", "pad"], ["--image", "a.png", "--element", "a/a", "--align", "center"],
    ["--image", "a.png", "--element", "a/a", "--dithering", "none"], ["--image", "a.png", "--element", "a/a", "--reduce-colors", "0"]])
def test_import_arguments(run, args):
    run("import", "Demo", *args, code=2)


# ---- 自動復旧


def save_unsaved(sandbox, *items):
    """GUI の自動復旧と同じ方法で、保存していない変更を退避する。"""
    project = Project(sandbox.root)
    data = project.load("Demo")
    edit = Edit(data)
    ops.apply(edit, items)
    edit.finish()
    return managing.capture(project, data, edit.changes())


def test_recover(sandbox, run, send):
    before = tree(sandbox.map)
    token = save_unsaved(sandbox, PAINT, dict(op="DeleteLayer", layer=1))
    assert tree(sandbox.map) == before
    listed = run("autosaves")["data"]["autosaves"]
    assert [(i["map"], i["id"], i["baseChanged"]) for i in listed] == [("Demo", token, False)]
    dry = run("recover", "Demo", "--id", token, "--dry-run")["data"]
    result = run("recover", "Demo", "--id", token, "--message", "復旧")["data"]
    assert result == dry | dict(committed=True) and result["deletedFiles"] == ["GridMaps/Layer_1.json"]
    assert run("autosaves")["data"]["count"] == 0 and run("validate", "Demo")["success"]
    assert run("history", "Demo")["data"]["generations"][0]["message"] == "復旧"
    run("undo", "Demo")
    assert tree(sandbox.map) == before


def test_recover_over_newer_data(sandbox, run, send):
    token = save_unsaved(sandbox, PAINT)
    send(dict(op="SetMap", displayName="後の保存"))
    assert run("autosaves")["data"]["autosaves"][0]["baseChanged"] is True
    run("recover", "Demo", "--id", token, code=7)
    run("recover", "Demo", "--id", token, "--confirm")
    assert run("info", "Demo")["data"]["displayName"] == "見本"


def test_autosave_generations(sandbox, run):
    tokens = [save_unsaved(sandbox, dict(op="SetMap", displayName=str(n))) for n in range(5)]
    assert [i["id"] for i in run("autosaves")["data"]["autosaves"]] == tokens[:1:-1]
    run("rename", "Demo", "--to", "New")
    assert {i["map"] for i in run("autosaves")["data"]["autosaves"]} == {"New"}
    run("discard-autosave", "New", "--id", tokens[3])
    run("discard-autosave", "New", "--id", tokens[3], code=3)
    run("discard-autosave", "New", "--id", "../x", code=2)
    (sandbox.root / autosaves.path_of("New", tokens[2])).write_bytes(b"broken")
    result = run("autosaves")
    assert result["data"]["count"] == 1 and warned(result) == ["READ_FAILED"]
    run("recover", "New", "--id", tokens[2], code=4)
    run("delete", "New", "--confirm")
    assert run("autosaves")["data"]["count"] == 0


def test_damaged_autosave_is_not_saved(sandbox, run):
    """退避の内容も、保存前に通常の読み込みで検証する。"""
    files = {k: v for k, v in tree(sandbox.map).items()} | {"Map.json": b"{"}
    token = autosaves.write(sandbox.root, "Demo", files, "")
    before = tree(sandbox.root)
    assert run("recover", "Demo", "--id", token, "--confirm", code=3)["errors"][0]["code"] == "INVALID_JSON"
    assert tree(sandbox.root) == before
    token = autosaves.write(sandbox.root, "Demo", {"../../../x.json": b"{}"}, "")
    run("recover", "Demo", "--id", token, "--confirm", code=3)
