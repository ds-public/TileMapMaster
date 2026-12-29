"""マップ、レイヤー、セル、属性の操作。"""

import numpy as np

from ...adapters import json_io
from ...core.ids import check_id
from ...core.layers import read_rows
from ...core.model import Layer
from ...core.painting import flood
from ...core.problem import Problem, Problems
from .. import queries
from ..editing import head
from .base import characters, merged, operation, region


# ---- マップ


@operation
def SetMap(edit, op):
    data = edit.data
    data.definition = json_io.checked("TileMap", merged(data.definition, op, ("displayName", "maxColors")))
    data.editor = json_io.checked("MapEditor", merged(data.editor, op, ("screen",)))


# ---- レイヤー


def make_layer(definition, grid, origin=None):
    definition = json_io.checked("TileMapLayer", definition | dict(rows=[]))
    del definition["rows"]
    return Layer(definition, grid, origin)


@operation
def AddLayer(edit, op):
    layers, base = edit.stack()
    index = op.get("index", len(layers))
    if len(layers) == 8:
        raise Problem("OUT_OF_RANGE", "レイヤーは 8 枚までです。", value=8)
    if not 0 <= index <= len(layers):
        raise Problem("OUT_OF_RANGE", f"index は 0～{len(layers)} で指定してください。", value=index)
    width, height = (op.get(key, base.definition[key]) for key in ("width", "height"))
    layers.insert(index, make_layer(
        head("TileMapLayer", name=op.get("name", ""), memo=op.get("memo", ""), width=width, height=height),
        np.zeros((height, width), np.uint16)))
    edit.restack(layers, base)


@operation
def DeleteLayer(edit, op):
    removed = edit.find("layer", op["layer"])
    layers, base = edit.stack()
    if len(layers) == 1:
        raise Problem("INVALID_VALUE", "最後のレイヤーは削除できません。", value=op["layer"])
    count = int((removed.grid > 0).sum())
    if count:
        edit.needs.append(Problem(
            "CONFIRMATION_REQUIRED", f"削除するレイヤー {op['layer']} には、配置済みのセルが {count} 個あります。",
            value=dict(layer=op["layer"], cells=count)))
    del layers[op["layer"]]
    if removed is base:
        # 寸法が最も近いレイヤーを選ぶ。同点なら、min は番号の小さいほうを返す。
        base = min(layers, key=lambda layer: sum(
            abs(layer.definition[key] - removed.definition[key]) for key in ("width", "height")))
    edit.restack(layers, base)


@operation
def MoveLayer(edit, op):
    edit.find("layer", op["layer"])
    edit.find("layer", op["to"])
    layers, base = edit.stack()
    layers.insert(op["to"], layers.pop(op["layer"]))
    edit.restack(layers, base)


@operation
def SetBaseLayer(edit, op):
    edit.restack(edit.stack()[0], edit.find("layer", op["layer"]))


@operation
def ResizeLayer(edit, op):
    number, width, height = op["layer"], op["width"], op["height"]
    old = edit.find("layer", number)
    lost = old.grid > 0
    lost[:height, :width] = False
    count = int(lost.sum())
    if count and not op.get("allowTruncate"):
        rows, columns = (np.flatnonzero(lost.any(axis=axis)) for axis in (1, 0))
        rect = [int(n) for n in (columns[0], rows[0], columns[-1] - columns[0] + 1, rows[-1] - rows[0] + 1)]
        edit.needs.append(Problem("CONFIRMATION_REQUIRED", f"縮小すると、配置済みのセルが {count} 個失われます。",
                                  value=dict(layer=number, cells=count, rect=rect)))
    layers, base = edit.stack()
    grid = np.zeros((height, width), np.uint16)
    kept = old.grid[:height, :width]
    grid[:kept.shape[0], :kept.shape[1]] = kept
    layers[number] = make_layer(old.definition | dict(width=width, height=height), grid, edit.origin(old))
    edit.restack(layers, layers[number] if old is base else base)


@operation
def SetLayer(edit, op):
    layer = edit.layer(op["layer"])
    definition = merged(layer.definition, op, ("name", "memo", "pivot"))
    scroll = merged(definition["scroll"], op, ("mode", "offset", "velocity", "factor"))
    if "repeat" in op:
        scroll["repeat"] = merged(scroll.get("repeat", {}), op["repeat"], ("x", "y"))
    layer.definition = make_layer(definition | dict(scroll=scroll), None).definition


# ---- セル


@operation
def SetCells(edit, op):
    grid = edit.layer(op["layer"]).grid
    value = edit.cell_value(op["attribute"])
    height, width = grid.shape
    for x, y in op["cells"]:
        if not (0 <= x < width and 0 <= y < height):
            raise Problem("OUT_OF_RANGE", f"セルが {width}×{height} のレイヤーの範囲外です。", cell=[x, y])
        grid[y, x] = value


@operation
def SetRuns(edit, op):
    grid = edit.layer(op["layer"]).grid
    height, width = grid.shape
    problems = []
    values = read_rows(op["rows"], width, height, edit.index, problems.append)
    if problems:
        raise Problems(problems)
    np.copyto(grid, values, where=values > 0)


@operation
def SetGrid(edit, op):
    grid = edit.layer(op["layer"]).grid
    text = characters(op["rows"], op["legend"])
    place = region(grid, *op["at"], text.shape[1], text.shape[0])
    for character, attribute in op["legend"].items():
        grid[place][text == ord(character)] = edit.cell_value(attribute)


@operation
def FillRect(edit, op):
    grid = edit.layer(op["layer"]).grid
    grid[region(grid, *op["rect"])] = edit.cell_value(op["attribute"])


@operation
def FloodFill(edit, op):
    grid = edit.layer(op["layer"]).grid
    x, y = op["at"]
    region(grid, x, y, 1, 1)
    grid[flood(grid == grid[y, x], x, y)] = edit.cell_value(op["attribute"])


@operation
def CopyRect(edit, op):
    """複製元をすべて読み取ってから書くので、範囲が重なっていてもよい。"""
    other = op.get("fromMap", edit.data.id)
    if "fromMap" in op and op.get("cut"):
        raise Problem("INVALID_VALUE", "fromMap と cut は一緒に指定できません。")
    if other == edit.data.id:
        source = (edit.layer if op.get("cut") else lambda n: edit.find("layer", n))(op["layer"]).grid
        place = region(source, *op["rect"])
        block = source[place].copy()
        if op.get("cut"):
            source[place] = 0
    else:
        data = edit.other_map(other)
        source = queries.pick(data.layers, "layer", f"マップ {other} のレイヤー", op["layer"]).grid
        block = source[region(source, *op["rect"])]
        used = [int(n) for n in np.unique(block) if n]
        lost = [data.names[n - 1] for n in used if data.names[n - 1] not in edit.index]
        if lost:
            raise Problem("UNKNOWN_ID", f"貼り付け先にない属性です。{', '.join(lost)}",
                          value=dict(kind="attribute", ids=lost))
        table = np.zeros(len(data.names) + 1, np.uint16)
        table[used] = [edit.index[data.names[n - 1]] for n in used]
        block = table[block]
    grid = edit.layer(op.get("toLayer", op["layer"])).grid
    x, y = op["to"]
    height, width = block.shape
    if op.get("allowClip"):
        left, top = max(x, 0), max(y, 0)
        right, bottom = min(x + width, grid.shape[1]), min(y + height, grid.shape[0])
        if right <= left or bottom <= top:
            return
        block = block[top - y:bottom - y, left - x:right - x]
        place = slice(top, bottom), slice(left, right)
    else:
        place = region(grid, x, y, width, height)
    np.copyto(grid[place], block, where=block > 0 if op.get("skipEmpty") else True)


# ---- 属性


@operation
def CreateAttribute(edit, op):
    name = check_id(op["id"])
    edit.check_new("attribute", name, edit.data.attributes)
    edit.put_attribute(name, head("TileAttribute") | {k: v for k, v in op.items() if k not in ("op", "id")})


@operation
def SetAttribute(edit, op):
    before = edit.find("attribute", op["id"])
    edit.put_attribute(op["id"], merged(before, op, ("name", "memo", "chipImage", "collision", "strings")))


@operation
def DuplicateAttribute(edit, op):
    definition = edit.find("attribute", op["id"])
    name = check_id(op["to"])
    edit.check_new("attribute", name, edit.data.attributes)
    edit.put_attribute(name, definition)


@operation
def RenameAttribute(edit, op):
    edit.find("attribute", op["id"])
    name = check_id(op["to"])
    edit.check_new("attribute", name, edit.data.attributes)
    edit.rename_attribute(op["id"], name)


@operation
def DeleteAttribute(edit, op):
    edit.check_unused("attribute", op["id"], queries.attribute_uses(edit.data, op["id"]))
    edit.rename_attribute(op["id"], None)
