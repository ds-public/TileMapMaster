"""デプロイ。制作データからランタイム用データを作り、確かめてから公開する。"""

from contextlib import nullcontext
from itertools import product

import numpy as np

from ..adapters import json_io, png_io, runtime
from ..adapters.locking import access
from ..adapters.project import Project
from ..core import atlas, progress
from ..core.animation import POSE
from ..core.colors import canonical
from ..core.forms import encode
from ..core.images import colors
from ..core.model import MapData, image_uses
from ..core.problem import Problem, Problems
from ..core.rendering import ZOOMS, Renderer, repeats, scene_from_map
from . import queries
from .editing import Edit, head
from .saving import commit, reading, store, writing

SIZE_MODES = tuple(atlas.SIZE_MODES)
DRAW_TIMES = 24


def used(data: MapData):
    """セルで使われている属性（番号順）と、そこから参照されるチップ画像・要素画像（ID の文字コード順）。"""
    numbers = set().union(*(np.unique(layer.grid).tolist() for layer in data.layers.values())) - {0}
    attributes = sorted((data.names[n - 1] for n in numbers), key=lambda name: data.attributes[name]["index"])
    chips = sorted({data.attributes[a]["chipImage"] for a in attributes})
    elements = {f"{owner}/{element}" for name in chips for owner, element, animation in image_uses(name, data.chips[name])
                if animation is None or animation == data.chips[name].definition.get("deployAnimation")}
    return attributes, chips, sorted(elements)


def layer_files(data):
    """レイヤーの設定と、マスごとの属性の番号。番号は、左上から右へ、行ごとに並べた符号なし 16 ビット整数。"""
    table = np.zeros(len(data.names) + 1, runtime.CELL)
    table[1:] = [data.attributes[name]["index"] if name else 0 for name in data.names]
    files = {}
    for number, layer in data.layers.items():
        definition, scroll = layer.definition, layer.definition["scroll"]
        cells = f"Layer_{number}.bin"
        files[f"GridMaps/Layer_{number}.json"] = encode(head(
            "RuntimeTileMapLayer", name=definition.get("name", ""), width=definition["width"], height=definition["height"],
            pivot=definition["pivot"], scroll={key: scroll[key] for key in ("mode", "offset", "velocity", "factor")}
            | dict(repeat=repeats(scroll)), cells=cells))
        files[f"GridMaps/{cells}"] = table[layer.grid].tobytes()
    return files


def build(data: MapData, size_mode="MultipleOf8"):
    """出力ファイルの相対パスと内容を作る。"""
    attributes, chips, elements = used(data)
    size, limit = data.definition["chipSize"], data.definition["maxColors"]
    images = {name: data.pixels(None, dict(zip(("chipImage", "element"), name.split("/")))) for name in elements}
    problems = []
    for name, pixels in images.items():
        progress.check()
        count = len(colors(pixels))
        if count > limit:
            problems.append(Problem("COLOR_LIMIT_EXCEEDED", f"{count} 色を使っています。上限は {limit} 色です。",
                                    file="ChipImages/{}/Elements/{}.png".format(*name.split("/")),
                                    value=dict(count=count, limit=limit)))
    if problems:
        raise Problems(problems)

    files = layer_files(data)
    regions, sheet = [], None
    if images:
        layout = atlas.plan(len(images), size, size_mode)
        files[runtime.ATLAS] = png_io.encode(atlas.pack(list(images.values()), layout))
        sheet = dict(image=runtime.ATLAS, width=layout.width, height=layout.height, sizeMode=size_mode)
        for number, name in enumerate(images):
            x, y = layout.position(number)
            regions.append(dict(id=name, x=x, y=y, width=size, height=size))

    looks, animations = [], []
    for name in chips:
        chip = data.chips[name]
        definition = chip.definition
        active = definition.get("deployAnimation")

        def region(image):
            return f"{image.get('chipImage', name)}/{image['element']}"

        pose = POSE | definition.get("pose", {})
        looks.append(dict(id=name, name=definition.get("name", ""), region=region(definition["image"]),
                          pose={key: pose[key] for key in POSE}, representativeColor=canonical(data.representative(name)),
                          animation=active))
        if active is not None:
            animation = chip.animations[active]
            tracks = {key: [dict(frame=k["frame"], value=region(k["value"]) if key == "image" else k["value"])
                            for k in keys] for key, keys in animation["tracks"].items()}
            animations.append(dict(chipImage=name, id=active, name=animation.get("name", ""),
                                   frameRate=animation["frameRate"], durationFrames=animation["durationFrames"],
                                   tracks=tracks))
    definition = data.definition
    files["Map.json"] = encode(head("RuntimeTileMap", id=data.id, displayName=definition.get("displayName", ""), chipSize=size,
                                    maxColors=limit, baseLayer=definition["baseLayer"], layers=definition["layers"]))
    files["Attributes.json"] = encode(head("RuntimeAttributes", attributes=[
        dict(index=item["index"], id=name, name=item.get("name", ""), chipImage=item["chipImage"],
             collision=item.get("collision", {"shape": "None"}), strings=item.get("strings", []))
        for name, item in ((name, data.attributes[name]) for name in attributes)]))
    files["ChipImages.json"] = encode(head("RuntimeChipImages", atlas=sheet, regions=regions, chipImages=looks))
    files["Animations.json"] = encode(head("RuntimeAnimations", animations=animations))
    return files


def check(data: MapData, files):
    """出力を読み直し、アトラスの各矩形と外周を元の画像と比べる。読み直した Scene を返す。"""
    scene = runtime.load(files)
    document = json_io.parse(files["ChipImages.json"])
    if document["atlas"]:
        sheet = png_io.read(files[runtime.ATLAS], document["atlas"]["width"], document["atlas"]["height"])
        size = scene.size
        for item in document["regions"]:
            progress.check()
            owner, element = item["id"].split("/")
            expected = np.pad(data.chips[owner].elements[element], ((1, 1), (1, 1), (0, 0)), "edge")
            x, y = item["x"] - 1, item["y"] - 1
            if not np.array_equal(sheet[y:y + size + 2, x:x + size + 2], expected):
                raise Problem("IMAGE_DIFFERENCE", f"アトラスの {item['id']} が元の画像と一致しません。", value=item["id"])
    return scene


def key_times(scene):
    """アニメーションのキー、その直前、ループの境界、自動移動で 1 周する時刻（マイクロ秒）。"""
    result = {0}
    for look in {id(look): look for look in scene.looks}.values():
        if look.animation:
            frames = {k["frame"] for keys in look.animation["tracks"].values() for k in keys}
            for frame in frames | {look.animation["durationFrames"]}:
                moment = -(-frame * 1_000_000 // look.animation["frameRate"])
                result |= {moment, max(moment - 1, 0)}
    for layer in scene.layers.values():
        scroll = layer.definition["scroll"]
        for axis, length in (("x", "width"), ("y", "height")):
            speed = abs(scroll["velocity"][axis])
            if scroll["mode"] == "Auto" and speed:
                moment = int(layer.definition[length] * scene.size * 1_000_000 / speed)
                result |= {moment, moment + 1}
    return sorted(result)


def compare(before, after, screen):
    """2 つの Scene を描き比べ、違いがあれば IMAGE_DIFFERENCE。比べた画像の枚数を返す。"""
    first, second = Renderer(before), Renderer(after)
    count = 0

    def same(one, other, **condition):
        nonlocal count
        progress.check()
        count += 1
        if not np.array_equal(one, other):
            raise Problem("IMAGE_DIFFERENCE", "制作データと出力データの描画結果が一致しません。", value=condition)

    for layers in (None, *([n] for n in before.layers)):
        same(first.dots(layers), second.dots(layers), view="dots", layers=layers)
    times = key_times(before)
    # 画面に入らないチップも含めて、出力した全属性を全時刻で比べる。制作データ側には未使用の属性もある。
    for moment in times if after.names else ():
        tiles = [renderer.tiles_at(moment, after.names) for renderer in (first, second)]
        same(*tiles, time=moment)
    base = before.layers[before.base]
    edge = [length * before.size // 2 for length in base.grid.shape[::-1]]
    cameras = [(0, 0), (edge[0], -edge[1]), (-edge[0] - 3, edge[1] + 5), (7, -11)]
    step = -(-len(times) // DRAW_TIMES)
    conditions = [(0, (0, 0), zoom, odd) for zoom, odd in product(ZOOMS, (0, 1))]
    conditions += [(moment, camera, ZOOMS[n % 5], n % 2)
                   for n, (moment, camera) in enumerate(product(times[::step], cameras))]
    for moment, camera, zoom, odd in conditions:
        viewport = [max(side * 100 // zoom, 2) // 2 * 2 - odd for side in screen]
        same(*(renderer.draw(viewport, camera, moment, zoom) for renderer in (first, second)),
             time=moment, camera=list(camera), zoom=zoom, viewport=viewport)
    return count


def deploy(project: Project, name, warnings, size_mode="MultipleOf8", verify=False, dry_run=False, confirm=False,
           strict=False, expected=None, checkpoint=lambda phase: None, held=False):
    """held は、呼び出し側がすでに編集権を持っているかどうか。"""
    root = project.root
    prefix = f"Output/{name}/"
    with (reading(root) if dry_run else nullcontext() if held else writing(root, checkpoint=checkpoint)):
        with access(root):
            data, record, current = _read(project, name)
        if expected is not None and expected != data.revision:
            raise Problem("EXTERNAL_MODIFICATION", "照合値が一致しません。最新の内容を取得してからやり直してください。",
                          value=dict(expected=expected, actual=data.revision))
        files = build(data, size_mode)
        scene = check(data, files)
        warnings += data.warnings
        compared = None
        if verify:
            size = queries.screen(data.editor)
            compared = compare(scene_from_map(data), scene, (size["width"], size["height"]))
        hashes = runtime.hashes(files)
        # 前回の出力とも今回の出力とも違うファイルは、利用者が置いたか書き換えたもの。
        foreign = sorted(file for file, value in current.items()
                         if value != record["files"].get(file) and value != hashes.get(file))
        if foreign and not confirm:
            problem = Problem(
                "EXTERNAL_MODIFICATION", f"出力フォルダに、記録のないファイルか変更されたファイルが {len(foreign)} 件あります。"
                "--confirm を付けると、置き換えるか削除します。", file=prefix + foreign[0],
                value=dict(files=[prefix + file for file in foreign]))
            if not dry_run:
                raise problem
            warnings.append(problem)
        if strict and warnings:
            raise Problem("STRICT_WARNING", "警告があるため中止しました。")
        numbered = Edit(data).numbering()
        if numbered and not dry_run:
            # 出力した番号が後で変わらないよう、先に制作データへ書き込む。番号は同じなので、出力の内容は変わらない。
            store(project, name, data.files, numbered, checkpoint, dict(command="deploy", message="属性に番号を付けた"),
                  warnings, strict)
            with access(root):
                data = queries.opened(project, name)
        changes = {prefix + file: content for file, content in files.items() if hashes[file] != current.get(file)}
        removed = sorted(current.keys() - files.keys())
        new_record = dict(source=data.revision, output=runtime.OUTPUT, files=dict(sorted(hashes.items())))
        changed = bool(numbered or changes or removed or new_record != record)
        if changed and not dry_run:
            known = data.files | {prefix + file: value for file, value in current.items()}
            commit(root, name, known, changes | {prefix + file: None for file in removed}
                   | {runtime.RECORD: encode(head("DeployRecord", **new_record))}, {}, checkpoint, {runtime.RECORD})
        document = json_io.parse(files["ChipImages.json"])
        sheet = document["atlas"]
        result = dict(
            committed=changed and not dry_run, changed=changed, revision=data.revision,
            createdFiles=sorted(prefix + f for f in files.keys() - current.keys()),
            modifiedFiles=sorted(numbered) + sorted(prefix + f for f in files.keys() & current.keys() if hashes[f] != current[f]),
            deletedFiles=[prefix + file for file in removed], changedCells=0,
            outputFiles=sorted(prefix + file for file in files),
            counts=dict(layers=len(data.layers), attributes=len(json_io.parse(files["Attributes.json"])["attributes"]),
                        chipImages=len(document["chipImages"]), elements=len(document["regions"]),
                        animations=len(json_io.parse(files["Animations.json"])["animations"])),
            atlas=sheet and dict(width=sheet["width"], height=sheet["height"], sizeMode=size_mode,
                                 imageCount=len(document["regions"])))
        return result | (dict(comparedImages=compared) if verify else {})


def _read(project, name):
    data = queries.opened(project, name)
    folder = project.folder(name)
    return data, runtime.record(folder), runtime.hashes(runtime.files(folder, name) or {})
