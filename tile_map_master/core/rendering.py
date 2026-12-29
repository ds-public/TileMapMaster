"""マップの描画。08-PreviewRendering.md の計算に従う。

制作データと出力データのどちらからも Scene を作り、以後は同じ処理で描く。
画素は RGBA の 4 バイトを 32 ビット整数 1 個とみなして扱い、完全透明は 0 に揃える。
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from functools import cache
from math import floor
import os

import numpy as np

from .animation import POSE, evaluate, frame_at, posed
from .colors import rgba
from .model import MapData

ZOOMS = (25, 50, 100, 200, 400)
GRID = "#FF0F4C5C"
BACKGROUND = "#FF000000"
# 合成の作業領域が CPU のキャッシュに収まるよう、画像をこの行数の帯に分けて処理する。
BAND = 64


@cache
def _pool():
    return ThreadPoolExecutor(min(os.cpu_count() or 1, 8), "render")


@dataclass
class Look:
    """チップ画像 1 件の見た目。images は state の image から要素画像を引く関数。"""

    initial: dict
    images: object
    representative: str
    animation: dict = None


@dataclass
class Scene:
    """looks[0] と names[0] が属性の索引 1 に対応する。同じチップ画像には同じ Look を共有する。

    looks の None は、使われていない索引を表す。
    """

    size: int
    base: int
    layers: dict
    looks: list
    names: tuple = ()


def scene_from_map(data: MapData, trial=None):
    """制作データから作る。trial は、代わりに再生する (チップ画像 ID, アニメーション ID)。"""
    looks = {}
    for name, chip in data.chips.items():
        definition = chip.definition
        animation = definition.get("deployAnimation")
        if trial and trial[0] == name:
            animation = trial[1]
        looks[name] = Look(POSE | definition.get("pose", {}) | dict(image=definition["image"]),
                           lambda image, name=name: data.pixels(name, image), data.representative(name),
                           None if animation is None else chip.animations[animation])
    # 編集中に削除した属性は、索引をずらさないよう空の名前で残っている。
    return Scene(data.definition["chipSize"], data.definition["baseLayer"]["number"], data.layers,
                 [looks[data.attributes[name]["chipImage"]] if name else None for name in data.names], data.names)


def packed(pixels):
    """RGBA 配列を 32 ビット整数の配列へ直し、完全透明を 0 に揃える。"""
    values = np.ascontiguousarray(pixels).view(np.uint32)[..., 0].copy()
    values[pixels[..., 3] == 0] = 0
    return values


def _color(text):
    return packed(rgba(text)[None])[0]


def repeats(scroll):
    """軸ごとの繰り返しの有無。指定がなければ、自動で動く軸だけを繰り返す。"""
    return {axis: scroll.get("repeat", {}).get(axis, scroll["mode"] == "Auto" and scroll["velocity"][axis] != 0) for axis in "xy"}


def placement(layer, is_base, size, viewport, camera, time):
    """レイヤー左上の論理座標と、軸ごとの繰り返しの有無。有理数で計算し、最後に 1 回だけ丸める。"""
    definition = layer.definition
    scroll = definition["scroll"]
    if is_base:
        scroll = dict(mode="Follow", factor=dict(x=1, y=1), offset=dict(x=0, y=0), repeat=dict(x=False, y=False))
    result, repeat = [], repeats(scroll)
    for axis, view, length, position in zip("xy", viewport, (definition["width"], definition["height"]), camera):
        move = Fraction(0)
        if scroll["mode"] == "Auto":
            move = Fraction(scroll["velocity"][axis]) * time / 1_000_000
        elif scroll["mode"] == "Follow":
            move = -Fraction(scroll["factor"][axis]) * position
        pivot = Fraction(definition["pivot"][axis])
        move += scroll["offset"][axis]
        if axis == "y":
            # ピボットと移動量は上が正なので、ここでだけ向きを変える。
            pivot = 1 - pivot
            move = -move
        start = floor(view // 2 + move - pivot * length * size + Fraction(1, 2))
        result.append((start, repeat[axis]))
    return result


def arrangement(scene):
    """カメラが原点、時刻が 0 のときの、基準レイヤーの左上から見た各レイヤーの左上と、繰り返しの有無。"""
    places = {n: placement(layer, n == scene.base, scene.size, (0, 0), (0, 0), 0) for n, layer in scene.layers.items()}
    corner = [start for start, _ in places[scene.base]]
    return {n: [(start - zero, repeat) for (start, repeat), zero in zip(place, corner)] for n, place in places.items()}


def camera_range(scene, viewport):
    """viewport が基準レイヤーからはみ出さないカメラの範囲。軸ごとに (最小, 最大) で返す。

    レイヤーのほうが狭い軸では動かさない。レイヤー全体が入る位置のうち、原点に最も近いところに固定する。
    """
    base = scene.layers[scene.base]
    result = []
    for axis, (start, _), view, count in zip("xy", placement(base, True, scene.size, viewport, (0, 0), 0), viewport,
                                             (base.definition["width"], base.definition["height"])):
        ends = start, start + count * scene.size - view
        if axis == "y":
            # カメラの Y は上が正。
            ends = -ends[1], -ends[0]
        if ends[0] > ends[1]:
            ends = (min(max(0, ends[1]), ends[0]),) * 2
        result.append(ends)
    return result


def _cells(origin, step, count, start, length, repeat, size):
    """1 軸分の標本位置を、セル番号・有効なセル・チップ内の開始位置へ直す。見えなければ None。

    標本の間隔はチップ寸法の約数なので、どのチップでも同じ位置の画素を読む。
    """
    cell, inside = divmod(origin - start, size)
    skip, phase = divmod(inside, step)
    number = -(-(skip + count) // (size // step))
    if repeat:
        return np.arange(cell % length, cell % length + number) % length, slice(None), skip, phase
    if cell >= length or cell + number <= 0:
        return None
    first, last = max(cell, 0), min(cell + number, length)
    return np.arange(first, last), slice(first - cell, last - cell), skip, phase


class Renderer:
    """Scene の描画。姿勢を適用したチップを保持し、変わったものだけを作り直す。"""

    def __init__(self, scene: Scene):
        self.scene = scene
        self.looks = list({id(look): look for look in scene.looks if look}.values())
        order = {id(look): number for number, look in enumerate(self.looks, 1)}
        # 属性の索引から Look の番号へ。どちらも 0 は空。
        self.lookup = np.array([0, *(order.get(id(look), 0) for look in scene.looks)], np.intp)
        count = len(self.looks) + 1
        self.tiles = np.zeros((count, scene.size, scene.size), np.uint32)
        self.partial = np.zeros(count, bool)
        self.frames = {}
        for number, look in enumerate(self.looks, 1):
            if look.animation is None:
                self._set(number, look.initial)
        self.animated = [(n, look) for n, look in enumerate(self.looks, 1) if look.animation is not None]

    def _set(self, number, state):
        if state["visible"]:
            pixels = posed(self.looks[number - 1].images(state["image"]), state)
            self.tiles[number] = packed(pixels)
            self.partial[number] = ((pixels[..., 3] > 0) & (pixels[..., 3] < 255)).any()
        else:
            self.tiles[number] = 0
            self.partial[number] = False

    def _advance(self, time):
        for number, look in self.animated:
            frame = frame_at(look.animation, time)
            if self.frames.get(number) != frame:
                self.frames[number] = frame
                self._set(number, evaluate(look.initial, look.animation, frame))

    def tiles_at(self, time, names):
        """names の属性の順に並べた、時刻 time のチップの画素。描画結果の比較に使う。"""
        self._advance(time)
        index = {name: number for number, name in enumerate(self.scene.names, 1)}
        return self.tiles[self.lookup[[index[name] for name in names]]]

    def draw(self, viewport, camera=(0, 0), time=0, zoom=100, layers=None, grid=False, grid_color=GRID):
        """論理範囲 viewport を描き、倍率を適用した RGBA を返す。layers は表示するレイヤー番号。"""
        self._advance(time)
        scale, step = max(zoom // 100, 1), max(100 // zoom, 1)
        width, height = (-(-length // step) for length in viewport)
        shown = [(n, layer) for n, layer in sorted(self.scene.layers.items()) if layers is None or n in layers]
        places = {n: placement(layer, n == self.scene.base, self.scene.size, viewport, camera, time)
                  for n, layer in shown}
        image = np.full((height, width), _color(BACKGROUND), np.uint32)
        if not grid:
            self._compose(image, shown, places, step)
            return _unpacked(_enlarge(image, scale))
        base = self.scene.layers[self.scene.base]
        starts = placement(base, True, self.scene.size, viewport, camera, time)
        lines = [self._lines(length * scale, start, scale, step)
                 for length, (start, _) in zip((width, height), starts)]
        if scale == 1:
            image[:, lines[0]] = image[lines[1]] = _color(grid_color)
            self._compose(image, shown, places, step)
            return _unpacked(image)
        # 線は論理 1 画素より細い。背景だけが違う 2 枚を論理座標で合成し、線の位置だけを差し替える。
        colored = np.full_like(image, _color(grid_color))
        self._compose(image, shown, places, step)
        self._compose(colored, shown, places, step)
        image, colored = _enlarge(image, scale), _enlarge(colored, scale)
        image[:, lines[0]] = colored[:, lines[0]]
        image[lines[1]] = colored[lines[1]]
        return _unpacked(image)

    def cells(self, shape, origin, zoom, layer, others=(), fade=96, above=None):
        """編集用に、スクロール設定を使わずに左上を揃えて描く。shape は出力の高さと幅、origin は左上の論理座標。

        others は奥に薄く重ねるレイヤー。fade / 255 の濃さにする。
        above は、同じ配置を別の絵柄で重ねて描く Renderer。
        """
        self._advance(0)
        scale, step = max(zoom // 100, 1), max(100 // zoom, 1)
        image = np.full([-(-side // scale) for side in shape], _color(BACKGROUND), np.uint32)
        place = [(-n, False) for n in origin]
        if others:
            self._compose(image, list(enumerate(others)), [place] * len(others), step)
            values = image.view(np.uint8).reshape(*image.shape, 4)
            values[..., :3] = values[..., :3].astype(np.uint16) * fade // 255
        self._compose(image, [(0, layer)], [place], step)
        if above:
            above._compose(image, [(0, layer)], [place], step)
        return _unpacked(_enlarge(image, scale))[:shape[0], :shape[1]]

    def overview(self, shape, origin, zoom, layers=None, above=None):
        """カメラが原点、時刻が 0 のときの位置で、レイヤーを重ねて描く。表示する場所を動かしても、重なり方は変わらない。

        origin は、基準レイヤーの左上から測った、出力の左上の論理座標。layers は表示するレイヤー番号。
        above は、基準レイヤーの配置を別の絵柄で重ねて描く Renderer。
        """
        self._advance(0)
        scale, step = max(zoom // 100, 1), max(100 // zoom, 1)
        image = np.full([-(-side // scale) for side in shape], _color(BACKGROUND), np.uint32)
        places = {n: [(start - moved, repeat) for (start, repeat), moved in zip(place, origin)]
                  for n, place in arrangement(self.scene).items()}
        shown = [(n, layer) for n, layer in sorted(self.scene.layers.items()) if layers is None or n in layers]
        self._compose(image, shown, places, step)
        base = self.scene.base
        if above and (layers is None or base in layers):
            above._compose(image, [(base, self.scene.layers[base])], places, step)
        return _unpacked(_enlarge(image, scale))[:shape[0], :shape[1]]

    def _lines(self, count, start, scale, step):
        """グリッド線を引く出力画素。"""
        size = self.scene.size
        if step > 1:
            # 出力画素 i は論理座標 i * step から step 個分を受け持つ。
            first = start % size
            return np.arange(first, count * step, size) // step
        return np.arange(start % size * scale, count, size * scale)

    def _compose(self, image, shown, places, step):
        # 帯どうしは重ならないので並列に処理できる。NumPy の計算中は他のスレッドも動ける。
        def band(first):
            part = image[first:first + BAND]
            for number, layer in shown:
                block = self._block(part.shape, layer, places[number], step, first)
                if block is not None:
                    _blend(part, *block)

        firsts = range(0, image.shape[0], BAND)
        if image.size < 40_000:
            for first in firsts:
                band(first)
        else:
            list(_pool().map(band, firsts))

    def _block(self, shape, layer, place, step, first):
        """レイヤーの見える範囲の画素、出力先の範囲、半透明を含むかどうか。"""
        size = self.scene.size
        small = size // step
        axes = [_cells(origin * step + (step // 2 if step > 1 else 0), step, count, start, length, repeat, size)
                for origin, count, (start, repeat), length in zip(
                    (0, first), shape[::-1], place, layer.grid.shape[::-1])]
        if None in axes:
            return None
        (xs, across, skip_x, phase_x), (ys, down, skip_y, phase_y) = axes
        numbers = self.lookup[layer.grid[ys[:, None], xs]]
        if not numbers.any():
            return None
        tiles = self.tiles[:, phase_y::step, phase_x::step]
        pixels = tiles[numbers].transpose(0, 2, 1, 3).reshape(len(ys) * small, len(xs) * small)
        # 出力画像の座標へ直し、はみ出す部分を落とす。
        top = (down.start or 0) * small - skip_y
        left = (across.start or 0) * small - skip_x
        pixels = pixels[max(-top, 0):shape[0] - top, max(-left, 0):shape[1] - left]
        top, left = max(top, 0), max(left, 0)
        target = slice(top, top + pixels.shape[0]), slice(left, left + pixels.shape[1])
        return pixels, target, self.partial[numbers].any()

    def dots_size(self, layers=None):
        """1 ドット表示の幅と高さ。"""
        scene = self.scene
        shown = [layer for n, layer in scene.layers.items() if layers is None or n in layers] or [scene.layers[scene.base]]
        return tuple(max(layer.grid.shape[axis] for layer in shown) for axis in (1, 0))

    def dots(self, layers=None):
        """1 チップを 1 ドットで表す。時刻やスクロールによらない。"""
        scene = self.scene
        shown = [layer for n, layer in sorted(scene.layers.items()) if layers is None or n in layers]
        image = np.full(self.dots_size(layers)[::-1], _color(BACKGROUND), np.uint32)
        colors = self._colors()
        for layer in shown:
            height, width = layer.grid.shape
            _blend(image, colors[self.lookup[layer.grid]], (slice(height), slice(width)), False)
        return _unpacked(image)

    def miniature(self, layers=None):
        """基準レイヤーの範囲を、1 チップ 1 ドットの代表色で表す。

        基準レイヤーと同じ動きをするレイヤーだけを、実際の位置で重ねる。ほかのレイヤーは、スクロールで位置がずれるため除く。
        """
        scene, colors = self.scene, self._colors()
        shape = scene.layers[scene.base].grid.shape
        image = np.full(shape, _color(BACKGROUND), np.uint32)
        places = arrangement(scene)
        for number, layer in sorted(scene.layers.items()):
            scroll = layer.definition["scroll"]
            together = number == scene.base or scroll["mode"] == "Follow" and all(scroll["factor"][axis] == 1 for axis in "xy")
            if not together or layers is not None and number not in layers:
                continue
            lines, inside = [], []
            for count, length, (start, repeat) in zip(shape, layer.grid.shape, places[number][::-1]):
                # セルの中央に来るチップを使う。
                line = (np.arange(count) * scene.size + scene.size // 2 - start) // scene.size
                inside.append(np.full(count, True) if repeat else (line >= 0) & (line < length))
                lines.append(line % length)
            _blend(image, np.where(np.outer(*inside), colors[self.lookup[layer.grid[np.ix_(*lines)]]], 0).astype(np.uint32),
                   np.s_[:, :], False)
        return _unpacked(image)

    def _colors(self):
        """Look の番号ごとの代表色。空と、初期姿勢が非表示のものは 0。"""
        return np.array([0, *(_color(look.representative) if look.initial["visible"] else 0 for look in self.looks)], np.uint32)


def _enlarge(image, scale):
    return image if scale == 1 else image.repeat(scale, axis=0).repeat(scale, axis=1)


def _unpacked(image):
    return image.view(np.uint8).reshape(*image.shape, 4)


def _blend(image, pixels, place, partial):
    """Source Over。半透明がなければ、透明でない画素を写すだけで済む。"""
    target = image[place]
    if not partial:
        np.copyto(target, pixels, where=pixels != 0)
        return
    alpha = np.ascontiguousarray(pixels).view(np.uint8).reshape(*pixels.shape, 4)[..., 3]
    # 半透明の画素だけを抜き出して計算する。alpha - 1 は、透明のとき 255 になる。
    mixed = alpha - np.uint8(1) < 254
    count = np.count_nonzero(mixed)
    if not count:
        np.copyto(target, pixels, where=pixels != 0)
        return
    if count * 4 < pixels.size:
        target[mixed] = _mix(pixels[mixed], target[mixed])
        np.copyto(target, pixels, where=alpha == 255)
        return
    target[...] = _mix(pixels, target)


def _mix(pixels, target):
    source = np.ascontiguousarray(pixels).view(np.uint8).reshape(*pixels.shape, 4)
    below = np.ascontiguousarray(target).view(np.uint8).reshape(*target.shape, 4)
    alpha = source[..., 3:].astype(np.uint16)
    value = source * alpha
    value += below * (255 - alpha)
    value += 127
    # 16 ビットに収まる範囲で、255 による切り捨て除算と同じ結果になる。
    value += (value >> 8) + 1
    value >>= 8
    result = value.astype(np.uint8)
    result[..., 3] = 255
    return result.view(np.uint32)[..., 0]
