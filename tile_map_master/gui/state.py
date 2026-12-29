"""タブごとの表示状態と、作業スレッド。"""

from dataclasses import dataclass, field

from PySide6.QtCore import QThread

from ..application.session import Session
from ..core import progress


@dataclass(eq=False)
class Tab:
    """開いているマップの表示状態。制作データと編集中の履歴には含めない。"""

    session: Session
    layer: int = 0
    hidden: set = field(default_factory=set)
    attribute: str = None
    zoom: int = 200
    # マップモードで、全レイヤーをまとめて表示しているか。その間は origin を基準レイヤーの左上から測る。
    whole: bool = False
    # 初めて表示するときに、全体が入るように決める。
    origin: list = None
    selection: tuple = None
    camera: list = field(default_factory=lambda: [0, 0])
    remainder: list = field(default_factory=lambda: [0, 0])
    time: int = 0
    # プレビューの入力元。output は、読み込んだ時点の印、Scene、読み込めない理由。
    source: str = "authoring"
    output: tuple = None
    dots: bool = False
    dots_offset: list = field(default_factory=lambda: [0, 0])
    # 画像モード。element は「チップ画像/要素画像」で、共有している他のチップ画像の画像も選べる。
    chip: str = None
    element: str = None
    marquee: tuple = None
    # 初めて表示するときに、全体が入るように決める。
    image_zoom: int = None
    image_offset: list = field(default_factory=lambda: [0, 0])
    animation: str = None
    frame: int = 0

    def choose_chip(self, name):
        """編集するチップ画像を変え、静止画像とランタイムのアニメーションを選ぶ。"""
        self.chip, self.element, self.animation, self.frame = name, None, None, 0
        self.fit()
        if name:
            self.animation = self.session.data.chips[name].definition.get("deployAnimation")

    def follow(self, moves):
        """レイヤーの番号が変わっても、同じレイヤーの選択と表示設定を保つ。"""
        self.hidden = {moves[n] for n in self.hidden if n in moves}
        if self.layer in moves:
            self.layer = moves[self.layer]
        else:
            self.selection = None
        self.fit()

    def fit(self):
        """なくなったレイヤー、属性、セルを指さないようにする。"""
        data = self.session.data
        self.layer = min(self.layer, len(data.layers) - 1)
        self.hidden &= data.layers.keys()
        if self.attribute not in data.attributes:
            self.attribute = None
        if self.chip not in data.chips:
            used = data.attributes[self.attribute]["chipImage"] if self.attribute else min(data.chips, default=None)
            self.chip, self.element, self.animation = used, None, None
        chip = data.chips.get(self.chip)
        owner, _, element = (self.element or "/").partition("/")
        if owner not in data.chips or element not in data.chips[owner].elements:
            image = chip.definition["image"] if chip else None
            self.element = image and f"{image.get('chipImage', self.chip)}/{image['element']}"
            self.marquee = None
        if not chip or self.animation not in chip.animations:
            self.animation = None
        self.frame = min(self.frame, chip.animations[self.animation]["durationFrames"] - 1) if self.animation else 0
        if self.selection:
            rows, columns = data.layers[self.layer].grid.shape
            x, y, width, height = self.selection
            width, height = min(width, columns - x), min(height, rows - y)
            self.selection = (x, y, width, height) if width > 0 and height > 0 else None


class Job(QThread):
    """1 件の処理を別スレッドで実行し、結果か例外を残す。"""

    def __init__(self, parent, action):
        super().__init__(parent)
        self.action = action
        self.task = progress.Task()
        self.result = self.error = None

    def run(self):
        try:
            with progress.running(self.task):
                self.result = self.action()
        except BaseException as exc:
            self.error = exc


def describe(problem):
    """利用者に示す文。対象のファイルとセルを添える。"""
    place = problem.place
    parts = [place.get("map"), place.get("file"), "セル ({}, {})".format(*place["cell"]) if "cell" in place else None]
    parts = [part for part in parts if part]
    return problem.message + (f"\n　{'  '.join(parts)}" if parts else "")
