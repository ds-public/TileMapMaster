"""画素の合成と、パレットによる色の制限。

コピー元: SpriteMaster sprite_master/core/painting.py、sprite_master/core/palettes.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: 文書の型への依存を除き、画素と登録色の配列だけを扱う関数にした。
"""

import numpy as np

from .colors import rgba
from .images import colors

# RGBA 順の色差の重み。06-ChipImageEditing.md 第 5 章。
WEIGHTS = np.array([2, 4, 1, 4])


def over(source, target):
    """Source Over。整数で計算し、四捨五入する。"""
    s, t = source.astype(np.int64), target.astype(np.int64)
    a = s[..., 3:] * 255
    b = t[..., 3:] * (255 - s[..., 3:])
    total = a + b
    rgb = (s[..., :3] * a + t[..., :3] * b + total // 2) // np.maximum(total, 1)
    return np.concatenate((rgb, (total + 127) // 255), axis=-1).astype(np.uint8)


def outside(pixels, table):
    """N×4 の画素のうち、登録色にないものを真とする配列。完全透明は RGB によらず同じ色。"""
    def keys(colors):
        found = colors.astype(np.uint32) @ np.array([1 << 24, 1 << 16, 1 << 8, 1], np.uint32)
        return np.where(colors[:, 3] == 0, 0, found)
    return ~np.isin(keys(pixels), keys(table.reshape(-1, 4)))


def nearest(pixels, table):
    """N×4 の画素を最も近い登録色に変える。完全透明とそれ以外は互いに変換しない。"""
    result = pixels.copy()
    clear = pixels[:, 3] == 0
    for chosen, colors in ((clear, table[table[:, 3] == 0]), (~clear, table[table[:, 3] != 0])):
        if chosen.any() and len(colors):
            difference = pixels[chosen][:, None].astype(np.int64) - colors.astype(np.int64)
            result[chosen] = colors[(difference ** 2 @ WEIGHTS).argmin(axis=1)]
    return result


# ---- 図形。結果は、塗る画素を真とする配列。


def _segment(a, b, width, height):
    """2 点を結ぶ画素。画像の近くだけを列挙し、遠い座標を指定されても時間をかけない。"""
    x, y = a
    u, v = b
    swap = abs(v - y) > abs(u - x)
    if swap:
        x, y, u, v, width = y, x, v, u, height
    if x > u:
        x, y, u, v = u, v, x, y
    length = max(1, u - x)
    for i in range(max(-3, x), min(width + 2, u) + 1):
        offset = y * length + (i - x) * (v - y)
        j = (1 if offset >= 0 else -1) * ((2 * abs(offset) + length) // (2 * length))
        yield (j, i) if swap else (i, j)


def line(shape, start, end, size):
    mask = np.zeros(shape, bool)
    radius = size // 2
    for x, y in _segment(start, end, shape[1], shape[0]):
        if x + radius >= 0 and y + radius >= 0:
            mask[max(0, y - radius):y + radius + 1, max(0, x - radius):x + radius + 1] = True
    return mask


def figure(shape, rect, ellipse, filled, size):
    """矩形または楕円。枠線は、図形の内側の縁を size px 四方のペンでなぞる。"""
    height, width = shape
    left, top, dx, dy = rect
    radius = size // 2
    rows, columns = np.ogrid[-radius:height + radius, -radius:width + radius]

    def inside(x, y):
        if ellipse:
            return ((2 * (x - left) + 1 - dx) / dx) ** 2 + ((2 * (y - top) + 1 - dy) / dy) ** 2 <= 1
        return (x >= left) & (x < left + dx) & (y >= top) & (y < top + dy)

    area = inside(columns, rows)
    if filled:
        return area[radius:radius + height, radius:radius + width]
    area &= ~(inside(columns - 1, rows) & inside(columns + 1, rows) & inside(columns, rows - 1)
              & inside(columns, rows + 1))
    mask = np.zeros(shape, bool)
    for y, x in np.ndindex(size, size):
        mask |= area[y:y + height, x:x + width]
    return mask


def same(pixels, color):
    """色が同じ画素。完全透明は RGB によらず同じ色。"""
    return pixels[..., 3] == 0 if not color[3] else (pixels == color).all(axis=-1)


def flood(free, x, y):
    """free が真の範囲のうち、(x, y) から上下左右につながる部分。"""
    height, width = free.shape
    result = np.zeros(free.shape, bool)
    if not free[y, x]:
        return result
    # 行ごとの連続区間に分け、上下で重なる区間をたどる。行末に 1 列足して、行をまたぐ区間を防ぐ。
    stride = width + 1
    flat = np.zeros(height * stride + 1, np.int8)
    flat[1:].reshape(height, stride)[:, :width] = free
    change = np.diff(flat, append=0)
    starts = np.flatnonzero(change == 1)
    ends = np.flatnonzero(change == -1)
    ranges = []
    for shift in (-stride, stride):
        ranges += [np.searchsorted(ends, starts + shift, "right").tolist(),
                   np.searchsorted(starts, ends + shift, "left").tolist()]
    above, above_end, below, below_end = ranges
    first = int(np.searchsorted(starts, y * stride + x, "right")) - 1
    found = bytearray(len(starts))
    found[first] = 1
    stack = [first]
    while stack:
        item = stack.pop()
        for other in (*range(above[item], above_end[item]), *range(below[item], below_end[item])):
            if not found[other]:
                found[other] = 1
                stack.append(other)
    chosen = np.frombuffer(found, np.uint8).astype(bool)
    marks = np.zeros(height * stride + 1, np.int8)
    marks[starts[chosen]] = 1
    marks[ends[chosen]] = -1
    return marks[:-1].cumsum(dtype=np.int8).reshape(height, stride)[:, :width].astype(bool)


# ---- 減色


DITHERINGS = ("None", "Bayer2x2", "Bayer4x4", "Bayer8x8", "FloydSteinberg")


def extract(pixels, limit):
    """画像から変換先の色を選ぶ。完全透明があれば先頭に置き、残りは画素数の多い順とする。"""
    found = [rgba(color) for color, _ in colors(pixels)]
    found.sort(key=lambda color: color[3] != 0)
    return np.array(found[:limit], np.uint8).reshape(-1, 4)


def reduce(pixels, table, dithering="None"):
    """登録色だけを使った画像に変える。変換先のない画素は元のまま残す。"""
    flat = pixels.reshape(-1, 4)
    result = nearest(flat, table)
    clear = flat[:, 3] == 0
    table = table[table[:, 3] != 0].astype(float)
    if dithering != "None" and len(table) and not clear.all():
        if dithering == "FloydSteinberg":
            _diffuse(flat.reshape(pixels.shape), table, result.reshape(pixels.shape))
        elif len(table) > 1:
            chosen = np.flatnonzero(~clear)
            result[chosen] = _ordered(flat[chosen].astype(float), table, chosen, pixels.shape[1], int(dithering[5]))
    return result.reshape(pixels.shape)


def _ordered(values, table, places, width, side):
    ranks = np.array([[0]])
    while len(ranks) < side:
        ranks = np.tile(ranks * 4, (2, 2)) + np.kron([[0, 2], [3, 1]], np.ones_like(ranks))
    distances = (values[:, None] - table) ** 2 @ WEIGHTS
    # 最も近い 2 色を登録順に並べ、その間のどこに位置するかをしきい値と比べる。
    pair = np.sort(distances.argsort(axis=1, kind="stable")[:, :2], axis=1)
    a, b = table[pair[:, 0]], table[pair[:, 1]]
    ratio = ((values - a) * (b - a) @ WEIGHTS) / ((b - a) ** 2 @ WEIGHTS)
    y, x = divmod(places, width)
    threshold = (ranks[y % side, x % side] + .5) / ranks.size
    return np.where((ratio > threshold)[:, None], b, a).astype(np.uint8)


def _diffuse(pixels, table, result):
    work = pixels.astype(float)
    height, width = pixels.shape[:2]
    for y, x in np.ndindex(height, width):
        if not pixels[y, x, 3]:
            continue
        value = work[y, x]
        color = table[np.argmin((table - value) ** 2 @ WEIGHTS)]
        result[y, x] = color
        for dx, dy, weight in ((1, 0, 7), (-1, 1, 3), (0, 1, 5), (1, 1, 1)):
            if 0 <= x + dx < width and y + dy < height and pixels[y + dy, x + dx, 3]:
                work[y + dy, x + dx] += (value - color) * (weight / 16)
