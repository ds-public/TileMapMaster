"""チップ画像、要素画像、画素、パレットの操作。"""

import numpy as np

from ...adapters import json_io
from ...core import painting, validation
from ...core.colors import rgba
from ...core.ids import check_id
from ...core.images import colors
from ...core.model import Chip, image_uses
from ...core.painting import nearest, outside, over
from ...core.problem import Problem, Problems
from .. import queries
from ..editing import head
from .base import characters, merged, operation, region


# ---- チップ画像


@operation
def CreateChipImage(edit, op):
    name = check_id(op["id"], "chip")
    edit.check_new("chipImage", name, edit.data.chips)
    chip = Chip(None, head("ChipImageEditor"))
    image = op.get("image")
    if image is None:
        size = edit.data.definition["chipSize"]
        # ID の上限が 64 文字なので、長いチップ画像 ID では末尾を削って収める。
        element = f"{name[:62]}_0"
        chip.elements[element] = np.zeros((size, size, 4), np.uint8)
        image = dict(element=element)
    edit.data.chips[name] = chip
    edit.put_chip(name, merged(head("ChipImage", image=image), op, ("name", "memo", "pose")))


@operation
def SetChipImage(edit, op):
    name = op["id"]
    chip = edit.chip(name)
    edit.put_chip(name, merged(chip.definition, op, (
        "name", "memo", "image", "pose", "representativeColor", "deployAnimation")))
    if op.get("palette") is not None:
        edit.find("palette", op["palette"])
    chip.editor = json_io.checked("ChipImageEditor", merged(chip.editor, op, ("palette", "paletteMode")))


def map_images(chip, change):
    """定義とアニメーションにある画像参照を、すべて change の結果に置き換える。"""
    chip.definition = chip.definition | dict(image=change(chip.definition["image"]))
    for name, animation in chip.animations.items():
        if "image" in animation["tracks"]:
            keys = [key | dict(value=change(key["value"])) for key in animation["tracks"]["image"]]
            chip.animations[name] = animation | dict(tracks=animation["tracks"] | dict(image=keys))


def replace_references(edit, old, new):
    """画像参照 (所有者, 要素画像) を書き換える。要素画像が None なら、所有者だけを変える。"""
    for name, chip in list(edit.data.chips.items()):
        if not any(owner == old[0] and old[1] in (None, element) for owner, element, _ in image_uses(name, chip)):
            continue

        def change(image):
            owner, element = image.get("chipImage", name), image["element"]
            if owner == old[0] and old[1] in (None, element):
                owner, element = new[0], new[1] or element
            return dict(element=element) if owner == name else dict(chipImage=owner, element=element)
        map_images(edit.chip(name), change)


@operation
def DuplicateChipImage(edit, op):
    source, name = op["id"], check_id(op["to"], "chip")
    chip = edit.find("chipImage", source)
    edit.check_new("chipImage", name, edit.data.chips)
    shared = op.get("shareImages", False)
    copy = Chip(chip.definition, chip.editor, {} if shared else dict(chip.elements), dict(chip.animations))
    if shared:
        map_images(copy, lambda image: dict(chipImage=source) | image)
    edit.data.chips[name] = copy


@operation
def RenameChipImage(edit, op):
    old, name = op["id"], check_id(op["to"], "chip")
    edit.find("chipImage", old)
    edit.check_new("chipImage", name, edit.data.chips)
    data = edit.data
    data.chips = {name if key == old else key: chip for key, chip in data.chips.items()}
    # 自分の要素画像への参照は所有者を省略しているため、変更しなくてよい。
    replace_references(edit, (old, None), (name, None))
    for key, attribute in data.attributes.items():
        if attribute["chipImage"] == old:
            data.attributes[key] = attribute | dict(chipImage=name)


@operation
def DeleteChipImage(edit, op):
    edit.check_unused("chipImage", op["id"], queries.chip_uses(edit.data, op["id"]))
    del edit.data.chips[op["id"]]


@operation
def DetachImage(edit, op):
    """他のチップ画像の要素画像を自分のものとして複製し、定義とアニメーションの参照先を切り替える。"""
    name = op["id"]
    chip = edit.chip(name)
    copies = {}
    for owner, element, _ in list(image_uses(name, chip)):
        if owner != name and (owner, element) not in copies:
            used = {key.casefold() for key in chip.elements}
            number = next(n for n in range(len(used) + 1) if f"{name[:60]}_{n}".casefold() not in used)
            copies[owner, element] = new = f"{name[:60]}_{number}"
            chip.elements[new] = edit.data.chips[owner].elements[element]
    if copies:
        map_images(chip, lambda image: dict(element=copies[image["chipImage"], image["element"]])
                   if "chipImage" in image else image)


# ---- 要素画像


def pixels_of(edit, path):
    owner, element = path.split("/")
    elements = edit.find("chipImage", owner).elements
    if element not in elements:
        raise edit.missing("element", path)
    return elements[element]


def put_pixels(edit, path, pixels):
    owner, element = path.split("/")
    pixels.flags.writeable = False
    edit.chip(owner).elements[element] = pixels


@operation
def CreateElement(edit, op):
    owner, element = op["element"].split("/")
    edit.check_new("element", check_id(element), edit.find("chipImage", owner).elements)
    size = edit.data.definition["chipSize"]
    put_pixels(edit, op["element"], pixels_of(edit, op["copyFrom"]).copy() if "copyFrom" in op
               else np.zeros((size, size, 4), np.uint8))


@operation
def RenameElement(edit, op):
    pixels = pixels_of(edit, op["element"])
    owner, element = op["element"].split("/")
    edit.check_new("element", check_id(op["to"]), edit.find("chipImage", owner).elements)
    elements = edit.chip(owner).elements
    del elements[element]
    elements[op["to"]] = pixels
    replace_references(edit, (owner, element), (owner, op["to"]))


@operation
def DeleteElement(edit, op):
    pixels_of(edit, op["element"])
    edit.check_unused("element", op["element"], queries.element_uses(edit.data, op["element"]))
    owner, element = op["element"].split("/")
    del edit.chip(owner).elements[element]


# ---- 画素


def clipped(size, x, y, width, height):
    """画像の中に収まる部分の、画像側と入力側の範囲。"""
    left, top = min(max(x, 0), size), min(max(y, 0), size)
    right, bottom = max(min(x + width, size), left), max(min(y + height, size), top)
    return (slice(top, bottom), slice(left, right)), (slice(top - y, bottom - y), slice(left - x, right - x))


def paint(edit, path, place, values, mask, blend):
    """place の範囲のうち mask が真の画素だけを書き換え、パレットの設定を適用する。"""
    pixels = pixels_of(edit, path).copy()
    owner, element = path.split("/")
    chip = edit.find("chipImage", owner)
    target = pixels[place]
    new = over(values, target)[mask] if blend else values[mask]
    mode = chip.editor.get("paletteMode", "Free")
    if mode != "Free" and "palette" in chip.editor and len(new):
        table = palette_table(edit, chip.editor["palette"])
        if mode == "Nearest":
            new = nearest(new, table)
        count = int(outside(new, table).sum())
        if count:
            edit.warnings.append(Problem(
                "COLOR_NOT_IN_PALETTE", f"パレット {chip.editor['palette']} にない色で {count} 画素を描きました。",
                file=f"ChipImages/{owner}/Elements/{element}.png", value=dict(count=count)))
    target[mask] = new
    put_pixels(edit, path, pixels)


@operation
def SetPixelMap(edit, op):
    text = characters(op["rows"], op["legend"])
    values = np.zeros((*text.shape, 4), np.uint8)
    mask = np.zeros(text.shape, bool)
    for character, color in op["legend"].items():
        if color is not None:
            found = text == ord(character)
            values[found] = rgba(color)
            mask |= found
    size = edit.data.definition["chipSize"]
    x, y = op.get("at", (0, 0))
    # 画像の外へ出た部分は描かない。
    place, part = clipped(size, x, y, text.shape[1], text.shape[0])
    paint(edit, op["element"], place, values[part], mask[part], op.get("blend", False))


def stroke(edit, op, mask):
    """mask の画素を 1 色で描く。"""
    paint(edit, op["element"], np.s_[:, :], np.broadcast_to(rgba(op["color"]), (*mask.shape, 4)), mask,
          op.get("blend", False))


def check_rect(rect):
    if min(rect[2:]) < 1:
        raise Problem("OUT_OF_RANGE", "幅と高さは 1 以上にしてください。", value=rect)


@operation
def SetPixels(edit, op):
    """同じ座標を 2 回指定した場合は後の色を使う。画像の外は描かない。"""
    size = edit.data.definition["chipSize"]
    values = np.zeros((size, size, 4), np.uint8)
    mask = np.zeros((size, size), bool)
    for x, y, color in op["pixels"]:
        if 0 <= x < size and 0 <= y < size:
            values[y, x] = rgba(color)
            mask[y, x] = True
    paint(edit, op["element"], np.s_[:, :], values, mask, op.get("blend", False))


@operation
def DrawLine(edit, op):
    size = edit.data.definition["chipSize"]
    stroke(edit, op, painting.line((size, size), op["from"], op["to"], op.get("size", 1)))


def draw_figure(edit, op, ellipse):
    size = edit.data.definition["chipSize"]
    check_rect(op["rect"])
    stroke(edit, op, painting.figure((size, size), op["rect"], ellipse, op.get("filled", False), op.get("size", 1)))


@operation
def DrawRect(edit, op):
    draw_figure(edit, op, False)


@operation
def DrawEllipse(edit, op):
    draw_figure(edit, op, True)


@operation
def ErasePixels(edit, op):
    """パレットの設定によらず、常に #00000000 を書く。"""
    pixels = pixels_of(edit, op["element"]).copy()
    check_rect(op["rect"])
    pixels[clipped(len(pixels), *op["rect"])[0]] = 0
    put_pixels(edit, op["element"], pixels)


@operation
def FillPixels(edit, op):
    pixels = pixels_of(edit, op["element"])
    x, y = op["at"]
    region(pixels, x, y, 1, 1)
    stroke(edit, op, painting.flood(painting.same(pixels, pixels[y, x]), x, y))


@operation
def CopyPixels(edit, op):
    pixels = pixels_of(edit, op["element"])
    target = op.get("toElement", op["element"])
    pixels_of(edit, target)
    place = region(pixels, *op["rect"])
    block = pixels[place].copy()
    if op.get("cut"):
        rest = pixels.copy()
        rest[place] = 0
        put_pixels(edit, op["element"], rest)
    place, part = clipped(len(pixels), *op["to"], block.shape[1], block.shape[0])
    block = block[part]
    paint(edit, target, place, block, np.ones(block.shape[:2], bool), op.get("blend", False))


def whole(pixels):
    return 0, 0, pixels.shape[1], pixels.shape[0]


@operation
def FlipPixels(edit, op):
    pixels = pixels_of(edit, op["element"]).copy()
    place = region(pixels, *op.get("rect", whole(pixels)))
    pixels[place] = np.flip(pixels[place], 1 if op["axis"] == "X" else 0).copy()
    put_pixels(edit, op["element"], pixels)


@operation
def RotatePixels(edit, op):
    """範囲の左上を合わせて回す。正方形でない範囲では、縦横の寸法が入れ替わる。"""
    pixels = pixels_of(edit, op["element"]).copy()
    x, y, width, height = op.get("rect", whole(pixels))
    place = region(pixels, x, y, width, height)
    block = np.rot90(pixels[place], -(op["degrees"] // 90)).copy()
    pixels[place] = 0
    place, part = clipped(len(pixels), x, y, block.shape[1], block.shape[0])
    pixels[place] = block[part]
    put_pixels(edit, op["element"], pixels)


@operation
def ReplaceColor(edit, op):
    pixels = pixels_of(edit, op["element"])
    mask = np.zeros(pixels.shape[:2], bool)
    place = region(pixels, *op.get("rect", whole(pixels)))
    mask[place] = painting.same(pixels[place], rgba(op["from"]))
    stroke(edit, dict(element=op["element"], color=op["to"]), mask)


def reduced(pixels, limit, table=None, dithering="None"):
    """1 枚を limit 色以内にする。table がなければ、画像から色を選ぶ。"""
    if table is None:
        if len(colors(pixels)) <= limit:
            return pixels
        table = painting.extract(pixels, limit)
    result = painting.reduce(pixels, table, dithering)
    count = len(colors(result))
    if count > limit:
        raise Problem("COLOR_LIMIT_EXCEEDED", f"変換先の色がない画素が残り、{count} 色になります。"
                      "変換先に、透明と不透明のうち足りないほうの色を加えてください。", value=dict(count=count, limit=limit))
    return result


def palette_table(edit, name):
    entries = edit.find("palette", name)["colors"]
    return np.array([rgba(entry["color"]) for entry in entries], np.uint8).reshape(-1, 4)


@operation
def ReduceColors(edit, op):
    limit = op["maxColors"]
    table = None
    if "palette" in op:
        table = palette_table(edit, op["palette"])
        if len(table) > limit:
            raise Problem("COLOR_LIMIT_EXCEEDED", f"パレット {op['palette']} の登録色 {len(table)} 色が {limit} 色を超えています。",
                          value=dict(count=len(table), limit=limit))
    for path in op["elements"]:
        put_pixels(edit, path, reduced(pixels_of(edit, path).copy(), limit, table, op.get("dithering", "None")))


# ---- パレット


def put_palette(edit, name, definition):
    definition = json_io.checked("TilePalette", definition)
    problems = []
    validation.check_palette(definition, problems.append)
    if problems:
        raise Problems(problems)
    if name not in edit.data.palettes and len(edit.data.palettes) == 256:
        raise Problem("OUT_OF_RANGE", "パレットは 256 セットまでです。", value=256)
    edit.data.palettes[name] = definition


def named(entries):
    """色名を省いた項目に、Color000 から順に空いている名前を付ける。"""
    used = {entry["name"] for entry in entries if "name" in entry}
    free = (name for name in (f"Color{n:03}" for n in range(1000)) if name not in used)
    return [dict(name=entry["name"] if "name" in entry else next(free), color=entry["color"]) for entry in entries]


@operation
def CreatePalette(edit, op):
    name = check_id(op["id"])
    edit.check_new("palette", name, edit.data.palettes)
    entries = op.get("colors", [])
    if "fromElements" in op:
        if "colors" in op:
            raise Problem("INVALID_VALUE", "colors と fromElements は一緒に指定できません。")
        pixels = np.concatenate([pixels_of(edit, path).reshape(-1, 4) for path in dict.fromkeys(op["fromElements"])])
        # 透明を先頭に置き、残りは画素数の多い順とする。
        found = sorted((color for color, _ in colors(pixels)), key=lambda color: not color.startswith("#00"))
        entries = [dict(color=color) for color in found]
        if len(entries) > op["maxColors"]:
            raise Problem("COLOR_LIMIT_EXCEEDED", f"使用色 {len(entries)} 色が上限 {op['maxColors']} 色を超えています。",
                          value=dict(count=len(entries), limit=op["maxColors"]))
    put_palette(edit, name, head("TilePalette", name=op.get("name", ""), memo=op.get("memo", ""),
                                 maxColors=op["maxColors"], colors=named(entries)))


@operation
def SetPalette(edit, op):
    definition = merged(edit.find("palette", op["id"]), op, ("name", "memo", "maxColors", "colors"))
    put_palette(edit, op["id"], definition | dict(colors=named(definition["colors"])))


@operation
def DuplicatePalette(edit, op):
    definition = edit.find("palette", op["id"])
    edit.check_new("palette", check_id(op["to"]), edit.data.palettes)
    put_palette(edit, op["to"], definition)


@operation
def RenamePalette(edit, op):
    definition = edit.find("palette", op["id"])
    edit.check_new("palette", check_id(op["to"]), edit.data.palettes)
    del edit.data.palettes[op["id"]]
    edit.data.palettes[op["to"]] = definition
    for name, chip in list(edit.data.chips.items()):
        if chip.editor.get("palette") == op["id"]:
            edit.chip(name).editor = chip.editor | dict(palette=op["to"])


@operation
def DeletePalette(edit, op):
    edit.check_unused("palette", op["id"], queries.palette_uses(edit.data, op["id"]))
    del edit.data.palettes[op["id"]]
