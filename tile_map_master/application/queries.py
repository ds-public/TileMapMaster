"""保存済みデータの取得と検証。結果は JSON にできる辞書で返す。"""

from ..adapters import json_io, runtime
from ..adapters.project import Project
from ..core import images
from ..core.layers import write_rows
from ..core.model import image_uses
from ..core.problem import Problem, Problems

CELL_LIMIT = 100


def opened(project, name):
    """問題のないマップだけを返す。"""
    data = project.load(name)
    if data.problems:
        raise Problems(data.problems)
    return data


def missing(kind, label, name):
    return Problem("UNKNOWN_ID", f"{label} {name} は存在しません。", value=dict(kind=kind, id=name))


def pick(store, kind, label, name):
    if name not in store:
        raise missing(kind, label, name)
    return store[name]


def split_pair(text, form):
    """チップ画像と、それが所有するものの ID を / で分ける。"""
    chip, mark, item = text.partition("/")
    if not (chip and mark and item) or "/" in item:
        raise Problem("INVALID_ARGUMENT", f"{form} の形式で指定してください。{text}", value=text)
    return chip, item


def screen(editor):
    """プレビューの画面寸法。"""
    return json_io.filled("MapEditor", editor)["screen"]


def element_pixels(data, text):
    chip, element = split_pair(text, "CHIP/ELEMENT")
    return pick(pick(data.chips, "chipImage", "チップ画像", chip).elements, "element", "要素画像", element)


def list_maps(project: Project, warnings):
    items = []
    for name in project.maps(warnings.append):
        definition, problems = project.summary(name)
        item = dict(id=name, displayName=(definition or {}).get("displayName", ""), valid=not problems)
        if problems:
            item["reason"] = problems[0].message
        items.append(item)
    return dict(project=str(project.root), displayName=project.definition.get("displayName", ""),
                memo=project.definition.get("memo", ""), savedAt=project.definition.get("savedAt", ""),
                chipSize=project.definition["chipSize"], count=len(items), maps=items)


def info(project, name):
    data = opened(project, name)
    base = data.definition["baseLayer"]["number"]
    layers = []
    for number, layer in data.layers.items():
        scroll = layer.definition["scroll"]
        layers.append(dict(number=number, name=layer.definition.get("name", ""), memo=layer.definition.get("memo", ""),
                           isBase=number == base, width=layer.definition["width"], height=layer.definition["height"], mode=scroll["mode"],
                           filledCells=int((layer.grid > 0).sum())))
    return dict(id=name, displayName=data.definition.get("displayName", ""), chipSize=data.definition["chipSize"],
                maxColors=data.definition["maxColors"], screen=screen(data.editor),
                baseLayer=data.definition["baseLayer"], layers=layers,
                counts=dict(attributes=len(data.attributes), chipImages=len(data.chips),
                            elements=sum(len(c.elements) for c in data.chips.values()),
                            animations=sum(len(c.animations) for c in data.chips.values()),
                            palettes=len(data.palettes)),
                revision=data.revision, warningCount=len(data.warnings),
                output=runtime.status(project.folder(name), name, data.revision))


def get_layer(project, name, number, rect=None):
    data = opened(project, name)
    layer = pick(data.layers, "layer", "レイヤー", number)
    height, width = layer.grid.shape
    x, y, w, h = rect or (0, 0, width, height)
    if min(x, y) < 0 or min(w, h) < 1 or x + w > width or y + h > height:
        raise Problem("OUT_OF_RANGE", f"範囲はレイヤーの {width}×{height} に収めてください。", value=[x, y, w, h])
    rows = write_rows(layer.grid[y:y + h, x:x + w], data.names, x, y)
    return dict(layer=number, isBase=number == data.definition["baseLayer"]["number"], rect=[x, y, w, h],
                definition=layer.definition | dict(rows=rows))


def get_attributes(project, name, item=None):
    data = opened(project, name)
    if item is not None:
        return dict(id=item, definition=pick(data.attributes, "attribute", "属性", item))
    return dict(attributes=[dict(id=k, definition=v) for k, v in data.attributes.items()])


def _chip(data, item):
    chip = pick(data.chips, "chipImage", "チップ画像", item)
    return dict(id=item, definition=chip.definition, editor=chip.editor, elements=list(chip.elements),
                animations=list(chip.animations), representativeColor=data.representative(item))


def get_chips(project, name, item=None):
    data = opened(project, name)
    return _chip(data, item) if item is not None else dict(chipImages=[_chip(data, k) for k in data.chips])


def get_animation(project, name, chip, item):
    store = pick(opened(project, name).chips, "chipImage", "チップ画像", chip).animations
    return dict(chipImage=chip, id=item, definition=pick(store, "animation", "アニメーション", item))


def get_palettes(project, name, item=None):
    data = opened(project, name)
    if item is not None:
        return dict(id=item, definition=pick(data.palettes, "palette", "パレット", item))
    return dict(palettes=[dict(id=k, definition=v) for k, v in data.palettes.items()])


def attribute_uses(data, item):
    pick(data.attributes, "attribute", "属性", item)
    index = data.names.index(item) + 1
    cells = []
    total = 0
    for number, layer in data.layers.items():
        found = (layer.grid == index).nonzero()
        total += len(found[0])
        cells += [dict(layer=number, cell=[int(x), int(y)])
                  for y, x in zip(*(part[:CELL_LIMIT - len(cells)] for part in found))]
    return dict(kind="attribute", id=item, count=total, cells=cells)


def _image_refs(data, wanted):
    """wanted(所有者, 要素画像) に当たる参照元。自分のチップ画像からの参照も含める。"""
    result = {}
    for name, chip in data.chips.items():
        for owner, element, animation in image_uses(name, chip):
            if wanted(owner, element):
                item = dict(chipImage=name, animation=animation, element=f"{owner}/{element}")
                result[tuple(item.values())] = item
    return list(result.values())


def chip_uses(data, item):
    pick(data.chips, "chipImage", "チップ画像", item)
    attributes = [k for k, v in data.attributes.items() if v["chipImage"] == item]
    shared = [r for r in _image_refs(data, lambda owner, _: owner == item) if r["chipImage"] != item]
    return dict(kind="chipImage", id=item, count=len(attributes) + len(shared), attributes=attributes,
                imageUses=shared)


def element_uses(data, text):
    element_pixels(data, text)
    uses = _image_refs(data, lambda owner, element: f"{owner}/{element}" == text)
    return dict(kind="element", id=text, count=len(uses), imageUses=uses)


def palette_uses(data, item):
    pick(data.palettes, "palette", "パレット", item)
    chips = [k for k, v in data.chips.items() if v.editor.get("palette") == item]
    return dict(kind="palette", id=item, count=len(chips), chipImages=chips)


def pixels(project, name, text):
    """色の表と、その番号を並べた行列。完全透明の RGB も区別する。"""
    array = element_pixels(opened(project, name), text)
    table = {}
    rows = [[table.setdefault(images.hex_color(p), len(table)) for p in line] for line in array.tolist()]
    return dict(element=text, width=array.shape[1], height=array.shape[0], colors=list(table), rows=rows)


def colors(project, name, text=None):
    data = opened(project, name)
    limit = data.definition["maxColors"]
    if text is not None:
        element_pixels(data, text)
    items = []
    for chip, entry in data.chips.items():
        for element, array in entry.elements.items():
            if text in (None, f"{chip}/{element}"):
                found = images.colors(array)
                items.append(dict(element=f"{chip}/{element}", colorCount=len(found), withinLimit=len(found) <= limit,
                                  representativeColor=images.representative(array),
                                  colors=[dict(color=c, count=n) for c, n in found]))
    return dict(maxColors=limit, elements=items)


def validate(project, names, warnings, everything=False):
    """全件を調べ、問題があれば件数の一覧を添えてまとめて返す。"""
    problems = []
    result = []
    for name in names:
        data = project.load(name)
        result.append(dict(id=name, errorCount=len(data.problems), warningCount=len(data.warnings)))
        for problem in data.problems + data.warnings:
            if everything:
                problem.place["map"] = name
        problems += data.problems
        warnings += data.warnings
    if problems:
        raise Problems(problems, dict(maps=result))
    return dict(maps=result)
