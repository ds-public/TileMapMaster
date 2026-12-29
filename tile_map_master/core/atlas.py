"""同じ寸法の画像だけを扱う、格子状のアトラス。09-Deployment.md 第 4 章。"""

from dataclasses import dataclass

import numpy as np

from .problem import Problem

LIMIT = 2048


def multiple_of_8(length):
    return -(-length // 8) * 8


def power_of_two(length):
    return 1 << (length - 1).bit_length()


SIZE_MODES = {"MultipleOf8": multiple_of_8, "PowerOfTwo": power_of_two}


@dataclass
class Layout:
    width: int
    height: int
    columns: int
    # 外周を含む 1 マスの一辺。
    pitch: int

    def position(self, number):
        """外周を除いた画像の左上。"""
        row, column = divmod(number, self.columns)
        return column * self.pitch + 1, row * self.pitch + 1


def plan(count, size, mode):
    """長辺、面積、列数の順に比べて、最もよい列数を選ぶ。"""
    pitch = size + 2
    fit = SIZE_MODES[mode]
    best = None
    for columns in range(1, min(count, LIMIT // pitch) + 1):
        width, height = fit(columns * pitch), fit(-(-count // columns) * pitch)
        if max(width, height) <= LIMIT:
            key = max(width, height), width * height, -columns
            if best is None or key < best[0]:
                best = key, Layout(width, height, columns, pitch)
    if best is None:
        capacity = (LIMIT // pitch) ** 2
        raise Problem("ATLAS_SIZE_EXCEEDED",
                      f"画像 {count} 枚がアトラスに収まりません。{size}×{size} px の画像は {capacity} 枚までです。",
                      value=dict(count=count, chipSize=size, capacity=capacity, limit=LIMIT))
    return best[1]


def pack(images, layout):
    """画像を並べ、周囲 1 px に端の画素を複製する。空きマスと余白は完全透明とする。"""
    pitch, columns = layout.pitch, layout.columns
    rows = -(-len(images) // columns)
    cells = np.zeros((rows * columns, pitch, pitch, 4), np.uint8)
    cells[:len(images)] = np.pad(np.stack(images), ((0, 0), (1, 1), (1, 1), (0, 0)), "edge")
    result = np.zeros((layout.height, layout.width, 4), np.uint8)
    result[:rows * pitch, :columns * pitch] = (
        cells.reshape(rows, columns, pitch, pitch, 4).transpose(0, 2, 1, 3, 4).reshape(rows * pitch, -1, 4))
    return result
