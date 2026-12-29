"""読み込んだマップの内部表現。定義はすべて正式書式の辞書で持つ。"""

from dataclasses import dataclass, field

import numpy as np

from .images import representative


@dataclass(eq=False)
class Layer:
    """definition は rows を除いた定義。grid は属性の索引（0 は空）。"""

    definition: dict
    grid: np.ndarray
    # 編集のために複製した場合の、読み込み時のレイヤー。番号が変わっても変更量を数えられる。
    origin: "Layer" = None


@dataclass
class Chip:
    definition: dict
    editor: dict
    elements: dict = field(default_factory=dict)
    animations: dict = field(default_factory=dict)


@dataclass
class MapData:
    id: str
    definition: dict = None
    editor: dict = None
    # 索引 1 から順に対応する属性 ID。
    names: tuple = ()
    layers: dict = field(default_factory=dict)
    attributes: dict = field(default_factory=dict)
    chips: dict = field(default_factory=dict)
    palettes: dict = field(default_factory=dict)
    # 制作ファイルの相対パスと SHA-256。
    files: dict = field(default_factory=dict)
    revision: str = ""
    problems: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    # ファイルに番号がなく、読み込むときに付けた属性。次の保存で、すべてまとめて書き込む。
    unnumbered: frozenset = frozenset()

    def pixels(self, chip, image):
        """チップ画像 chip の定義またはキーにある image の参照先。"""
        return self.chips[image.get("chipImage", chip)].elements[image["element"]]

    def representative(self, chip):
        definition = self.chips[chip].definition
        return definition.get("representativeColor") or representative(self.pixels(chip, definition["image"]))


def image_uses(chip_id, chip):
    """参照する要素画像を (所有者, 要素画像, アニメーション ID または None) で列挙する。"""
    image = chip.definition["image"]
    yield image.get("chipImage", chip_id), image["element"], None
    for name, animation in chip.animations.items():
        for key in animation["tracks"].get("image", []):
            yield key["value"].get("chipImage", chip_id), key["value"]["element"], name
