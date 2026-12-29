"""1 ファイル内の意味の検査と、ファイル間の整合性の検査。問題は report に渡す。"""

from .ids import clashes
from .images import TRANSPARENT, colors
from .model import image_uses
from .problem import Problem

SHAPES = {"None": set(), "Rectangle": {"x", "y", "width", "height"}, "Polygon": {"points"}}
# 属性の番号の上限。0 は空セルを表す。
INDEX_LIMIT = 65535
LABELS = dict(attribute="属性", chipImage="チップ画像", element="要素画像", animation="アニメーション", palette="パレット")


def normalize_collision(collision, size, report):
    """形状を検査し、多角形を画面上の時計回りに揃えて返す。"""
    def fail(message):
        report(Problem("INVALID_VALUE", f"collision: {message}"))
        return collision

    shape = collision["shape"]
    if collision.keys() - {"shape"} != SHAPES[shape]:
        return fail(f"{shape} の項目は {', '.join(sorted(SHAPES[shape])) or 'shape だけ'} にしてください。")
    if shape == "Rectangle" and max(collision["x"] + collision["width"], collision["y"] + collision["height"]) > size:
        return fail("矩形がチップの範囲外です。")
    if shape != "Polygon":
        return collision
    points = collision["points"]
    if any(max(p) > size for p in points):
        return fail("頂点がチップの範囲外です。")
    sides = set()
    count = len(points)
    for i in range(count):
        # どの辺から見ても、残りの頂点がすべて同じ側にあれば凸。自己交差と重複も除ける。
        a, b = points[i], points[(i + 1) % count]
        for j in range(count):
            if j not in (i, (i + 1) % count):
                p = points[j]
                cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
                sides.add((cross > 0) - (cross < 0))
    if sides == {-1}:
        return dict(collision, points=points[:1] + points[:0:-1])
    return collision if sides == {1} else fail("頂点は凸多角形になるように並べてください。")


def check_chip(definition, report):
    color = definition.get("representativeColor")
    if color and color != TRANSPARENT and not color.startswith("#FF"):
        report(Problem("INVALID_VALUE", "代表色は不透明な色か #00000000 で指定してください。", value=color))


def spare_index(used, last):
    """新しい属性の番号。last は使った最大の番号。なるべく、削除した番号を使い回さない。"""
    return last + 1 if last < INDEX_LIMIT else next(n for n in range(1, INDEX_LIMIT + 1) if n not in used)


def check_indexes(attributes, reporter):
    """属性の番号の重複を調べ、番号のない属性の ID と、付ける番号の対応を返す。"""
    owners, missing = {}, []
    for name, definition in sorted(attributes.items()):
        index = definition.get("index")
        if index is None:
            missing.append(name)
        elif index in owners:
            reporter(f"Attributes/{name}.json")(Problem(
                "INVALID_VALUE", f"番号 {index} は、属性 {owners[index]} と重複しています。"
                "片方のファイルから index の行を消すと、新しい番号を付けます。", value=index))
        else:
            owners[index] = name
    found, last = {}, max(owners, default=0)
    if len(attributes) > INDEX_LIMIT:
        return found
    for name in missing:
        found[name] = index = spare_index(owners, last)
        owners[index] = name
        last = max(last, index)
    return found


def check_animation(definition, report):
    duration = definition["durationFrames"]
    for name, keys in definition["tracks"].items():
        frames = [k["frame"] for k in keys]
        if any(a >= b for a, b in zip(frames, frames[1:])):
            report(Problem("INVALID_VALUE", f"{name} のキーが重複しているか、昇順に並んでいません。"))
        if frames and max(frames) >= duration:
            report(Problem("OUT_OF_RANGE", f"{name} のキーは {duration} フレーム未満に置いてください。",
                           value=dict(property=name, frame=max(frames))))


def check_palette(definition, report):
    entries = definition["colors"]
    if len(entries) > definition["maxColors"]:
        report(Problem("COLOR_LIMIT_EXCEEDED",
                       f"登録色 {len(entries)} 色が上限 {definition['maxColors']} 色を超えています。"))
    names = set()
    seen = set()
    for entry in entries:
        # 完全透明は RGB が違っても同じ色とみなす。
        color = TRANSPARENT if entry["color"].startswith("#00") else entry["color"]
        if entry["name"] in names:
            report(Problem("INVALID_VALUE", f"色名 {entry['name']} が重複しています。", value=entry["name"]))
        if color in seen:
            report(Problem("INVALID_VALUE", f"色 {entry['color']} が重複しています。", value=entry["color"]))
        names.add(entry["name"])
        seen.add(color)


def check_map(data, project, report):
    """Map.json とプロジェクト・レイヤーの一致。"""
    definition = data.definition
    if definition["chipSize"] != project["chipSize"]:
        report(Problem("INVALID_VALUE", "chipSize が、プロジェクトのチップ寸法と一致しません。"))
    numbers = definition["layers"]
    if numbers != list(range(len(numbers))):
        report(Problem("INVALID_VALUE", "layers は 0 からの連番で指定してください。", value=numbers))
    base = definition["baseLayer"]
    if base["number"] not in numbers:
        report(Problem("UNKNOWN_ID", f"基準レイヤー {base['number']} は layers にありません。",
                       value=dict(kind="layer", id=base["number"])))
    elif base["number"] in data.layers:
        layer = data.layers[base["number"]].definition
        if any(base[k] != layer[k] for k in ("width", "height")):
            report(Problem("INVALID_VALUE", "baseLayer の寸法がレイヤーと一致しません。"))


def check_references(data, known, report):
    """属性以降の参照。known は、内容が壊れたものも含めて存在する ID の集合。

    壊れたファイルへの参照を、存在しないものとして二重に報告しないために使う。
    """
    def require(kind, name, file):
        if name not in known[kind]:
            report(Problem("UNKNOWN_ID", f"{LABELS[kind]} {name} は存在しません。", file=file,
                           value=dict(kind=kind, id=name)))

    for name, attribute in data.attributes.items():
        require("chipImage", attribute["chipImage"], f"Attributes/{name}.json")
    for name, chip in data.chips.items():
        folder = f"ChipImages/{name}"
        uses = {(f"{owner}/{element}", animation) for owner, element, animation in image_uses(name, chip)}
        for element, animation in sorted(uses, key=lambda u: (u[1] or "", u[0])):
            require("element", element, f"{folder}/{name}.json" if animation is None
                    else f"{folder}/Animations/{animation}.json")
        if "deployAnimation" in chip.definition:
            require("animation", f"{name}/{chip.definition['deployAnimation']}", f"{folder}/{name}.json")
        if "palette" in chip.editor:
            require("palette", chip.editor["palette"], f"{folder}/.TileMapMaster/Editor.json")


def check_clashes(names, folder, report):
    for group in clashes(names):
        report(Problem("DUPLICATE_ID", f"大文字小文字だけが異なる ID です。{', '.join(group)}", file=folder, value=group))


def check_colors(data, warn, known={}):
    """known は、数え直さなくてよいチップ画像と、その警告。"""
    limit = data.definition["maxColors"]
    for chip, item in data.chips.items():
        if chip in known:
            for warning in known[chip]:
                warn(warning)
            continue
        for element, pixels in item.elements.items():
            count = len(colors(pixels))
            if count > limit:
                warn(Problem("COLOR_LIMIT_EXCEEDED", f"{count} 色を使っています。上限は {limit} 色です。",
                             file=f"ChipImages/{chip}/Elements/{element}.png", value=dict(count=count, limit=limit)))
