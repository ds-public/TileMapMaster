"""外部の PNG とパレットの取り込み、パレットの書き出し。"""

import numpy as np

from ..adapters import json_io, png_io
from ..adapters.files import replace
from ..adapters.project import Project
from ..core import painting
from ..core.forms import encode
from ..core.ids import check_id
from ..core.images import colors
from ..core.model import Chip
from ..core.problem import Problem, Problems
from . import queries
from .editing import head
from .operations.images import put_palette, put_pixels, reduced
from .previewing import output_path

MODES = ("error", "pad", "crop", "resize")
ALIGNS = ("left-top", "center-top", "right-top", "left-center", "center", "right-center", "left-bottom",
          "center-bottom", "right-bottom")


def fit(pixels, size, mode, align):
    """チップ寸法に合わせる。align は「左右-上下」。"""
    height, width = pixels.shape[:2]
    if (width, height) == (size, size):
        return pixels
    if mode == "resize":
        # 出力画素の中心に対応する入力画素を選ぶ。
        rows, columns = ((2 * np.arange(size) + 1) * side // (2 * size) for side in (height, width))
        return pixels[rows[:, None], columns]
    short, long = min(width, height) < size, max(width, height) > size
    if mode == "error" or mode == "pad" and long or mode == "crop" and short:
        text = {"error": "--mode で変換方法を指定してください。", "pad": "pad では大きい画像を切り落とせません。",
                "crop": "crop では足りない部分を補えません。"}[mode]
        raise Problem("INVALID_IMAGE", f"寸法 {width}×{height} がチップ寸法 {size}×{size} と一致しません。{text}",
                      value=dict(width=width, height=height))
    parts = (align.split("-") * 2)[:2]
    shares = {"left": 0, "top": 0, "center": 1, "right": 2, "bottom": 2}
    # 余りが奇数なら、中央では右と下を 1 px 多くする。
    left, top = (abs(side - size) * shares[part] // 2 for side, part in zip((width, height), parts))
    if mode == "crop":
        return pixels[top:top + size, left:left + size]
    result = np.zeros((size, size, 4), np.uint8)
    result[top:top + height, left:left + width] = pixels
    return result


def import_image(raw, path, mode="error", align="center", limit=None, dithering="None"):
    """PNG を要素画像にする操作を返す。対象のチップ画像がなければ作る。"""
    owner, element = queries.split_pair(path, "CHIP/ELEMENT")
    check_id(owner, "chip")
    check_id(element)
    source, notes = png_io.read_external(raw)

    def action(edit):
        definition = edit.data.definition
        pixels = fit(source, definition["chipSize"], mode, align)
        if limit is not None:
            pixels = reduced(pixels, limit, None, dithering)
        count = len(colors(pixels))
        if count > definition["maxColors"]:
            raise Problem("COLOR_LIMIT_EXCEEDED", f"{count} 色を使っています。上限は {definition['maxColors']} 色です。"
                          "--reduce-colors で減色できます。", value=dict(count=count, limit=definition["maxColors"]))
        edit.warnings += [Problem("COLOR_PROFILE_IGNORED", f"PNG の {note} は反映しません。", value=note) for note in notes]
        chips = edit.data.chips
        if owner not in chips:
            edit.check_new("chipImage", owner, chips)
            chips[owner] = Chip(None, head("ChipImageEditor"), {element: pixels})
            edit.put_chip(owner, head("ChipImage", image=dict(element=element)))
        elif element not in chips[owner].elements:
            edit.check_new("element", element, chips[owner].elements)
        put_pixels(edit, path, np.array(pixels))
    return action


def read_palette(raw):
    """TilePalette、または SpriteMaster の Palette 版 2。"""
    try:
        data = json_io.parse(raw)
    except (ValueError, RecursionError) as exc:
        raise Problem("INVALID_JSON", f"JSON を読み取れません。{exc}") from exc
    if not isinstance(data, dict) or data.get("type") not in ("TilePalette", "Palette"):
        raise Problem("INVALID_VALUE", "type が TilePalette または Palette ではありません。")
    expected = 1 if data["type"] == "TilePalette" else 2
    if data.get("formatVersion") != expected:
        hint = "SpriteMaster の migrate で変換してから読み込んでください。" if data["type"] == "Palette" else ""
        raise Problem("UNSUPPORTED_VERSION", f"{data['type']} の formatVersion {data.get('formatVersion')} には対応していません。{hint}",
                      value=data.get("formatVersion"))
    return json_io.modern("TilePalette", data | dict(type="TilePalette", formatVersion=1))


def import_palette(raw, name):
    check_id(name)
    definition = read_palette(raw)

    def action(edit):
        if name in edit.data.palettes:
            edit.needs.append(Problem("CONFIRMATION_REQUIRED", f"パレット {name} を置き換えます。",
                                      value=dict(kind="palette", id=name)))
        else:
            edit.check_new("palette", name, edit.data.palettes)
        put_palette(edit, name, definition)
    return action


def export_palette(project: Project, name, palette, output):
    return write_palette(project, palette, queries.get_palettes(project, name, palette)["definition"], output)


def write_palette(project, palette, definition, output):
    path = output_path(project, output, ".json")
    try:
        replace(path, encode(definition))
    except OSError as exc:
        raise Problem("WRITE_FAILED", f"{path} に書き込めません。{exc.strerror}") from exc
    return dict(output=str(path), id=palette, colorCount=len(definition["colors"]))
