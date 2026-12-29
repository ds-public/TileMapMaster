"""読み込んだマップへの変更と、変更されたファイルの書き出し内容の作成。"""

import copy

import numpy as np

from ..adapters import json_io, png_io
from ..core import progress, validation
from ..core.forms import encode
from ..core.images import colors
from ..core.layers import format_rows
from ..core.model import Chip, Layer, MapData
from ..core.problem import Problem, Problems

LABELS = validation.LABELS | dict(layer="レイヤー")


def head(kind, **items):
    return {"type": kind, "formatVersion": 1} | items


class Edit:
    """元のデータを残したまま編集する。変更するものだけを複製する。

    data.names は末尾に追加するだけとし、配置済みの索引の意味を変えない。
    """

    def __init__(self, before: MapData, open_map=None):
        self.before = before
        self.open_map = open_map
        self.maps = {}
        # 番号や ID が変わっても、元のデータかどうかを見分けるための一覧。
        self.original = {id(item) for item in (*before.layers.values(), *before.chips.values())}
        self.data = data = copy.copy(before)
        for name in ("layers", "attributes", "chips", "palettes"):
            setattr(data, name, dict(getattr(before, name)))
        self.warnings = []
        # 利用者の承認が必要な影響。
        self.needs = []
        self.index = {name: i for i, name in enumerate(data.names, 1)}
        # この編集で使った最大の属性の番号。必要になったときに調べる。
        self.last = None

    # ---- 対象の取得

    def find(self, kind, name):
        store = dict(layer=self.data.layers, attribute=self.data.attributes, chipImage=self.data.chips,
                     palette=self.data.palettes)[kind]
        if name not in store:
            raise self.missing(kind, name)
        return store[name]

    def missing(self, kind, name):
        return Problem("UNKNOWN_ID", f"{LABELS[kind]} {name} は存在しません。", value=dict(kind=kind, id=name))

    def check_new(self, kind, name, store):
        """大文字小文字だけが異なる ID も、同じ ID とみなす。"""
        for other in store:
            if other.casefold() == name.casefold():
                raise Problem("DUPLICATE_ID", f"{LABELS[kind]} {other} はすでに存在します。",
                              value=dict(kind=kind, id=other))

    def layer(self, number):
        """書き換えてよいレイヤー。"""
        layer = self.find("layer", number)
        if id(layer) in self.original:
            layer = self.data.layers[number] = Layer(layer.definition, layer.grid.copy(), layer)
        return layer

    def origin(self, layer):
        """読み込み時のレイヤー。新しく作ったものなら None。"""
        return layer if id(layer) in self.original else layer.origin

    def stack(self):
        """奥から順に並べたレイヤーの一覧と、基準レイヤー。"""
        layers = self.data.layers
        return [layers[n] for n in sorted(layers)], layers[self.data.definition["baseLayer"]["number"]]

    def restack(self, layers, base):
        """番号を 0 から振り直し、基準レイヤーの番号と寸法を合わせる。"""
        data = self.data
        data.layers = dict(enumerate(layers))
        number = next(n for n, layer in data.layers.items() if layer is base)
        data.definition = data.definition | dict(
            layers=list(data.layers),
            baseLayer=dict(number=number, width=base.definition["width"], height=base.definition["height"]))

    def other_map(self, name):
        """貼り付け元にする、保存済みの他のマップ。"""
        if name not in self.maps:
            self.maps[name] = self.open_map(name)
        return self.maps[name]

    def chip(self, name):
        """書き換えてよいチップ画像。"""
        chip = self.find("chipImage", name)
        if id(chip) in self.original:
            chip = self.data.chips[name] = Chip(
                chip.definition, chip.editor, dict(chip.elements), dict(chip.animations))
        return chip

    def cell_value(self, attribute):
        """配置に使う索引。None は空セル。"""
        if attribute is None:
            return 0
        self.find("attribute", attribute)
        return self.index[attribute]

    def check_unused(self, kind, name, uses):
        if uses["count"]:
            raise Problem("REFERENCE_IN_USE", f"{LABELS[kind]} {name} は {uses['count']} か所から参照されています。",
                          value=uses)

    def check_image(self, owner, image):
        """要素画像への参照を確かめ、自分自身への参照は省略した形に揃える。"""
        source = image.get("chipImage", owner)
        if image["element"] not in self.find("chipImage", source).elements:
            raise self.missing("element", f"{source}/{image['element']}")
        return {"element": image["element"]} if source == owner else image

    # ---- 定義の変更

    def new_index(self):
        """新しい属性の番号。"""
        used = {item["index"] for item in self.data.attributes.values()} if self.last in (None, validation.INDEX_LIMIT) else ()
        self.last = max(used, default=0) if self.last is None else self.last
        index = validation.spare_index(used, self.last)
        self.last = max(self.last, index)
        return index

    def put_attribute(self, name, definition):
        """番号は、すでにある属性では変えず、新しい属性では空いているものを付ける。"""
        known = self.data.attributes.get(name)
        if known is None and len(self.data.names) == validation.INDEX_LIMIT:
            raise Problem("OUT_OF_RANGE", "属性は 65,535 件までです。")
        definition = json_io.checked("TileAttribute", definition | dict(index=known["index"] if known else self.new_index()))
        problems = []
        if "collision" in definition:
            definition["collision"] = validation.normalize_collision(
                definition["collision"], self.data.definition["chipSize"], problems.append)
        if problems:
            raise Problems(problems)
        self.find("chipImage", definition["chipImage"])
        if name not in self.index:
            self.data.names += (name,)
            self.index[name] = len(self.data.names)
        self.data.attributes[name] = definition

    def rename_attribute(self, old, new):
        """属性の ID を変える。new が None なら削除する。セルは索引で参照しているため、書き換えなくてよい。"""
        data = self.data
        number = self.index.pop(old)
        data.names = (*data.names[:number - 1], new or "", *data.names[number:])
        data.attributes = {new if key == old else key: item for key, item in data.attributes.items()
                           if new or key != old}
        if new:
            self.index[new] = number

    def put_chip(self, name, definition):
        definition = json_io.checked("ChipImage", definition)
        problems = []
        validation.check_chip(definition, problems.append)
        if problems:
            raise Problems(problems)
        definition["image"] = self.check_image(name, definition["image"])
        animation = definition.get("deployAnimation")
        chip = self.chip(name)
        if animation is not None and animation not in chip.animations:
            raise self.missing("animation", f"{name}/{animation}")
        chip.definition = definition

    # ---- 結果

    def finish(self):
        """全体の整合性を確かめ、警告を集める。"""
        data = self.data
        problems = []

        def reporter(file):
            def report(problem):
                problem.place.setdefault("file", file)
                problems.append(problem)
            return report

        known = dict(
            attribute=data.attributes, chipImage=data.chips, palette=data.palettes,
            element={f"{c}/{e}" for c, chip in data.chips.items() for e in chip.elements},
            animation={f"{c}/{a}" for c, chip in data.chips.items() for a in chip.animations})
        validation.check_map(data, data.definition, reporter("Map.json"))
        validation.check_references(data, known, reporter(""))
        validation.check_clashes(data.attributes, "Attributes", reporter("Attributes"))
        validation.check_clashes(data.chips, "ChipImages", reporter("ChipImages"))
        self.check_files(problems.append)
        if problems:
            raise Problems(problems)
        before = self.before
        if unchanged(data.chips, before.chips) and data.definition["maxColors"] == before.definition["maxColors"]:
            self.warnings += before.warnings
            return
        self.warnings += [w for w in before.warnings if w.code != "COLOR_LIMIT_EXCEEDED"]
        # 変わっていないチップ画像は数え直さない。
        known = {name: [] for name, chip in data.chips.items() if chip is before.chips.get(name)} \
            if data.definition["maxColors"] == before.definition["maxColors"] else {}
        for warning in before.warnings:
            if warning.code == "COLOR_LIMIT_EXCEEDED" and (name := warning.place["file"].split("/")[1]) in known:
                known[name].append(warning)
        validation.check_colors(data, self.warnings.append, known)

    def check_files(self, report):
        """ファイルの追加と削除だけでは表せない変更を調べる。"""
        old = {file.casefold(): file for file in self.before.files}
        for file in sorted(self.files()):
            other = old.get(file.casefold(), file)
            if other != file:
                report(Problem("DUPLICATE_ID", f"{other} とは大文字小文字だけが異なります。別の ID で一度保存してから変更してください。",
                               file=file))
        for name in sorted(self.before.chips.keys() - self.data.chips.keys()):
            folder = f"ChipImages/{name}/"
            extra = [w.place["file"] for w in self.before.warnings
                     if w.code == "UNKNOWN_FILE" and w.place["file"].startswith(folder)]
            if extra:
                report(Problem("INVALID_VALUE", f"{folder} に仕様にないファイルがあるため、ID の変更と削除ができません。"
                               "先に移動してください。", file=extra[0], value=dict(files=extra)))

    def files(self):
        """編集後のマップが持てる制作ファイル。省略できる編集設定も含む。"""
        data = self.data
        names = {"Map.json", ".TileMapMaster/Editor.json", *(f"GridMaps/Layer_{n}.json" for n in data.layers),
                 *(f"Attributes/{n}.json" for n in data.attributes),
                 *(f"ChipImages/Palettes/{n}.json" for n in data.palettes)}
        for name, chip in data.chips.items():
            folder = f"ChipImages/{name}"
            names |= {f"{folder}/{name}.json", f"{folder}/.TileMapMaster/Editor.json",
                      *(f"{folder}/Elements/{n}.png" for n in chip.elements),
                      *(f"{folder}/Animations/{n}.json" for n in chip.animations)}
        return names

    def confirmations(self):
        """利用者の承認が必要な影響。"""
        return self.needs + self.color_limit()

    def color_limit(self):
        before, after = (d.definition["maxColors"] for d in (self.before, self.data))
        if after >= before:
            return []
        over = [f"{c}/{e}" for c, chip in self.data.chips.items() for e, pixels in chip.elements.items()
                if len(colors(pixels)) > after]
        return [Problem("CONFIRMATION_REQUIRED",
                        f"色数上限を {before} 色から {after} 色へ下げると、{len(over)} 枚の要素画像が上限を超えます。",
                        value=dict(elements=over))] if over else []

    def changed_cells(self):
        """内容が変わったセルの数。レイヤーの追加と削除では、配置済みのセルを数える。"""
        count = 0
        rest = {id(layer): layer for layer in self.before.layers.values()}
        for layer in self.data.layers.values():
            before = self.origin(layer)
            if before is not None:
                rest.pop(id(before))
            if before is not layer:
                count += difference(layer.grid, np.zeros((1, 1), np.uint16) if before is None else before.grid)
        return count + sum(int((layer.grid > 0).sum()) for layer in rest.values())

    def changes(self):
        """内容が変わったファイルの、マップフォルダからの相対パスと変更後のバイト列。削除は None。"""
        result = {}
        for file, make in self.differences():
            progress.check()
            result[file] = None if make is None else make()
        # 一部の属性だけに書くと、残りの番号が次の読み込みで変わり得るため、必ず全部を書く。
        for name in self.before.unnumbered & self.data.attributes.keys() if result else ():
            result.setdefault(f"Attributes/{name}.json", encode(self.data.attributes[name]))
        return result

    def numbering(self):
        """読み込むときに付けた属性の番号を書き込むための変更。"""
        return {f"Attributes/{name}.json": encode(self.before.attributes[name]) for name in sorted(self.before.unnumbered)}

    def differences(self):
        """内容が変わったファイルと、変更後のバイト列を作る関数を順に返す。"""
        old, new = self.before, self.data
        # ID が変わった属性の索引。これを使うレイヤーは、配置が同じでも書き直す。
        renamed = [n for n, (a, b) in enumerate(zip(old.names, new.names), 1) if a != b]

        def document(file, before, after):
            if after != before:
                yield file, lambda: encode(after)

        yield from document("Map.json", old.definition, new.definition)
        yield from document(".TileMapMaster/Editor.json", old.editor, new.editor)
        for number, layer in new.layers.items():
            before = old.layers.get(number)
            if before is None or layer.definition != before.definition \
                    or layer is not before and not np.array_equal(layer.grid, before.grid) \
                    or renamed and np.isin(layer.grid, renamed).any():
                yield f"GridMaps/Layer_{number}.json", lambda layer=layer: encode_layer(layer, new.names)
        for name, definition in new.attributes.items():
            yield from document(f"Attributes/{name}.json", old.attributes.get(name), definition)
        for name, definition in new.palettes.items():
            yield from document(f"ChipImages/Palettes/{name}.json", old.palettes.get(name), definition)
        for name, chip in new.chips.items():
            before = old.chips.get(name) or Chip(None, head("ChipImageEditor"))
            if chip is before:
                continue
            folder = f"ChipImages/{name}"
            yield from document(f"{folder}/{name}.json", before.definition, chip.definition)
            yield from document(f"{folder}/.TileMapMaster/Editor.json", before.editor, chip.editor)
            for element, pixels in chip.elements.items():
                if element not in before.elements or not np.array_equal(pixels, before.elements[element]):
                    yield f"{folder}/Elements/{element}.png", lambda pixels=pixels: png_io.encode(pixels)
            for animation, definition in chip.animations.items():
                yield from document(f"{folder}/Animations/{animation}.json", before.animations.get(animation), definition)
        for file in sorted(old.files.keys() - self.files()):
            yield file, None


def unchanged(one, other):
    """2 つの一覧が、同じものを同じ順に持つかどうか。中身は比べない。"""
    return len(one) == len(other) and all(
        a == b and one[a] is other[b] for a, b in zip(one, other))


def difference(one, other):
    """2 枚の配列で異なるセルの数。片方にしかない範囲は、もう片方を空とみなす。"""
    height, width = np.minimum(one.shape, other.shape)
    shared = slice(height), slice(width)
    return int((one[shared] != other[shared]).sum()
               + sum((grid > 0).sum() - (grid[shared] > 0).sum() for grid in (one, other)))


def encode_layer(layer, names):
    text = encode(layer.definition | dict(rows=[]))
    tail = b"[]\n}\n"
    return text.removesuffix(tail) + format_rows(layer.grid, names, "\t").encode() + tail[2:]
