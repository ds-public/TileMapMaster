"""出力データの読み込み。ランタイムと同じく、出力フォルダの中身だけを使う。"""

import json

import numpy as np

from ..core import validation
from ..core.model import Layer
from ..core.problem import Problem, Problems
from ..core.rendering import Look, Scene
from . import json_io, png_io
from .files import content, digest, is_link
from .project import read_bytes

RECORD = ".TileMapMaster/Deploy.json"
DOCUMENTS = {"Map.json": "RuntimeTileMap", "Attributes.json": "RuntimeAttributes",
             "ChipImages.json": "RuntimeChipImages", "Animations.json": "RuntimeAnimations"}
ATLAS = "ChipImages.png"
# マスの値。属性の番号で、0 は空。
CELL = "<u2"
# 出力の形式の版。変えると、以前の形式の出力を「古い」とみなす。2 から、マスを番号で持つ。
OUTPUT = 2


def files(folder, name):
    """出力フォルダにある全ファイルの、相対パスと内容。フォルダがなければ None。"""
    root = folder / "Output" / name
    if not root.is_dir():
        return None
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and not is_link(path):
            file = path.relative_to(root).as_posix()
            result[file] = read_bytes(path, f"Output/{name}/{file}")
    return result


def record(folder):
    """前回のデプロイ記録。ないか、読めなければ空の記録とみなし、出力ファイルを管理外として扱う。"""
    try:
        data = json.loads(content(folder / RECORD) or b"{}")
        if data["type"] == "DeployRecord" and data["formatVersion"] == 1 and isinstance(data["files"], dict):
            return dict(source=data["source"], output=data.get("output", 1), files=data["files"])
    except (ValueError, KeyError, TypeError, OSError):
        pass
    return dict(source=None, output=None, files={})


def status(folder, name, revision):
    """出力の有無と、制作データの現在の内容から、今の形式で作られたものかどうか。"""
    known = record(folder)
    exists = (folder / "Output" / name / "Map.json").is_file()
    return dict(exists=exists, upToDate=exists and known["source"] == revision and known["output"] == OUTPUT)


def load(source, prefix=""):
    """相対パスと内容の辞書から Scene を作る。形式と参照の誤りは、まとめて送出する。"""
    problems = []

    def reporter(file):
        def report(problem):
            problem.place.setdefault("file", prefix + file)
            problems.append(problem)
        return report

    def stop():
        if problems:
            raise Problems(problems)

    def read(file, kind):
        if file not in source:
            reporter(file)(Problem("MISSING_FILE", "必要なファイルがありません。"))
            return None
        return json_io.load(source[file], kind, reporter(file))

    documents = {file: read(file, kind) for file, kind in DOCUMENTS.items()}
    stop()
    tile_map, attributes, chips, animations = documents.values()
    size = tile_map["chipSize"]

    def table(file, items, key=lambda item: item["id"]):
        result = {key(item): item for item in items}
        if list(result) != sorted(map(key, items)):
            reporter(file)(Problem("INVALID_VALUE", "ID が重複しているか、文字コード順に並んでいません。"))
        return result

    items = attributes["attributes"]
    attributes = {item["id"]: item for item in items}
    numbers = [item["index"] for item in items]
    if len(attributes) < len(items) or numbers != sorted(set(numbers)):
        reporter("Attributes.json")(Problem("INVALID_VALUE", "ID か番号が重複しているか、番号の順に並んでいません。"))
    regions = table("ChipImages.json", chips["regions"])
    looks = table("ChipImages.json", chips["chipImages"])
    animations = table("Animations.json", animations["animations"], lambda a: (a["chipImage"], a["id"]))

    def require(found, file, kind, name):
        if not found:
            reporter(file)(Problem("UNKNOWN_ID", f"{validation.LABELS[kind]} {name} は出力に含まれていません。",
                                   value=dict(kind=kind, id=name)))

    for name, item in attributes.items():
        require(item["chipImage"] in looks, "Attributes.json", "chipImage", item["chipImage"])
        if validation.normalize_collision(item["collision"], size, reporter("Attributes.json")) != item["collision"]:
            reporter("Attributes.json")(Problem("INVALID_VALUE", f"{name} の頂点が時計回りに並んでいません。"))
    for name, item in looks.items():
        require(item["region"] in regions, "ChipImages.json", "element", item["region"])
        if item["animation"] is not None:
            require((name, item["animation"]) in animations, "ChipImages.json", "animation", f"{name}/{item['animation']}")
    for item in animations.values():
        validation.check_animation(item, reporter("Animations.json"))
        for key in item["tracks"].get("image", []):
            require(key["value"] in regions, "Animations.json", "element", key["value"])

    atlas = chips["atlas"]
    if (atlas is None) != (not regions) or (atlas is None) != (ATLAS not in source):
        reporter("ChipImages.json")(Problem("INVALID_VALUE", "atlas、regions、ChipImages.png の有無が一致しません。"))
        stop()
    for name, item in regions.items():
        # 外周の 1 px を含めて、アトラスの内側にあること。
        if (item["width"], item["height"]) != (size, size) or min(item["x"], item["y"]) < 1 \
                or item["x"] + size >= atlas["width"] or item["y"] + size >= atlas["height"]:
            reporter("ChipImages.json")(Problem("OUT_OF_RANGE", f"矩形 {name} の位置か寸法が正しくありません。"))

    # 番号から、Scene での並び順への対応。
    order = np.zeros(1 << 16, np.uint16)
    order[numbers] = np.arange(1, len(numbers) + 1)

    def read_cells(file, width, height):
        if file not in source:
            return reporter(file)(Problem("MISSING_FILE", "必要なファイルがありません。"))
        size = width * height * 2
        if len(source[file]) != size:
            return reporter(file)(Problem("INVALID_VALUE", f"大きさが {size} バイトではありません。", value=len(source[file])))
        cells = np.frombuffer(source[file], CELL).reshape(height, width)
        grid = order[cells]
        for y, x in np.argwhere((grid == 0) & (cells > 0))[:1].tolist():
            index = int(cells[y, x])
            reporter(file)(Problem("UNKNOWN_ID", f"番号 {index} の属性は、出力に含まれていません。", cell=[x, y],
                                   value=dict(kind="attribute", id=index)))
        return grid

    layers = {}
    for number in tile_map["layers"]:
        file = f"GridMaps/Layer_{number}.json"
        definition = read(file, "RuntimeTileMapLayer")
        if definition:
            grid = read_cells(f"GridMaps/{definition.pop('cells')}", definition["width"], definition["height"])
            if grid is not None:
                layers[number] = Layer(definition, grid)
    base = tile_map["baseLayer"]
    if tile_map["layers"] != list(range(len(tile_map["layers"]))) or base["number"] not in tile_map["layers"]:
        reporter("Map.json")(Problem("INVALID_VALUE", "layers と baseLayer の指定が正しくありません。"))
    elif base["number"] in layers and any(
            base[k] != layers[base["number"]].definition[k] for k in ("width", "height")):
        reporter("Map.json")(Problem("INVALID_VALUE", "baseLayer の寸法がレイヤーと一致しません。"))
    pixels = None
    if atlas:
        try:
            pixels = png_io.read(source[ATLAS], atlas["width"], atlas["height"])
        except Problem as problem:
            reporter(ATLAS)(problem)
    stop()

    def image(region):
        place = regions[region]
        return pixels[place["y"]:place["y"] + size, place["x"]:place["x"] + size]

    looks = {name: Look(item["pose"] | dict(image=item["region"]), image, item["representativeColor"],
                        animations.get((name, item["animation"]))) for name, item in looks.items()}
    return Scene(size, base["number"], layers, [looks[item["chipImage"]] for item in attributes.values()],
                 tuple(attributes))


def hashes(source):
    return {file: digest(data) for file, data in source.items()}
