"""色数の数え方と代表色。"""

import numpy as np

from .colors import hex_color

TRANSPARENT = "#00000000"


def colors(pixels):
    """(色, 画素数) を画素数の多い順に返す。完全透明は RGB によらず 1 色とする。"""
    flat = pixels.reshape(-1, 4).copy()
    flat[flat[:, 3] == 0] = 0
    values, first, counts = np.unique(flat, axis=0, return_index=True, return_counts=True)
    # 同数なら左上から行優先で先に現れた色を前にする。
    order = np.lexsort((first, -counts))
    return [(hex_color(values[i]), int(counts[i])) for i in order]


def representative(pixels):
    """RGB ごとのアルファ合計が最大の色。同点は RGB の整数値が小さいほう。"""
    flat = pixels.reshape(-1, 4).astype(np.int64)
    flat = flat[flat[:, 3] > 0]
    if not len(flat):
        return TRANSPARENT
    keys, inverse = np.unique(flat[:, 0] << 16 | flat[:, 1] << 8 | flat[:, 2], return_inverse=True)
    totals = np.zeros(len(keys), np.int64)
    np.add.at(totals, inverse, flat[:, 3])
    return f"#FF{int(keys[np.argmax(totals)]):06X}"
