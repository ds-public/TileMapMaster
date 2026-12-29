"""チップ画像を縦横に並べて見るダイアログ。左上を 0（空）とし、属性の番号の位置に置く。番号は出力のマスの値になる。"""

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QRegion
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QScrollArea, QWidget, QVBoxLayout

from ..adapters import settings
from . import theme
from .tips import Dialog, live
from .widgets import checker, picture

# 横に並べる数の単位と、等倍での横幅の上限（px）。
UNIT, WIDTH = 16, 512
LINE = "#FFE0409A"


def columns_for(size, count):
    """横に並べる数。上限は 8 px で 64、16 px で 32、ほかは 16。

    枚数が少なければ、細長い帯にならないよう、縦が横より長くならない範囲で半分ずつ減らす。
    """
    columns = max(WIDTH // size // UNIT, 1) * UNIT
    while columns > UNIT and count <= (columns // 2) ** 2:
        columns //= 2
    return columns


def placed(numbered, rest, size):
    """(TIPS, RGBA) を並べる順の一覧と、横に並べる数。何も置かない場所の RGBA は None。

    numbered は番号ごとの辞書。左上から数えた位置が番号と一致するよう、0 と欠番の場所も空ける。
    番号のない rest は、番号と取り違えないよう、次の行の先頭から置く。
    """
    last = max(numbered, default=0)
    columns = columns_for(size, last + 1 + len(rest))
    cells = [("番号: 0\n空のマス", np.zeros((size, size, 4), np.uint8))]
    cells += [numbered.get(index) or (f"番号: {index}\n使われていません", None) for index in range(1, last + 1)]
    if rest:
        cells += [("", None)] * (-len(cells) % columns) + rest
    return cells, columns


def arranged(tiles, size, columns):
    """RGBA のチップを、左上から右へ、端まで来たら次の行へ並べた 1 枚の RGBA。余りと None は透明。"""
    rows = max(-(-len(tiles) // columns), 1)
    image = np.zeros((rows * size, columns * size, 4), np.uint8)
    for number, tile in enumerate(tiles):
        if tile is None:
            continue
        y, x = divmod(number, columns)
        image[y * size:(y + 1) * size, x * size:(x + 1) * size] = tile
    return image


class Sheet(QWidget):
    """並べた絵。1 画素を、画面の物理画素の整数倍で表示する。"""

    def __init__(self, cells, columns, size, grid_color):
        super().__init__()
        self.tips, tiles = zip(*cells)
        self.gaps = [number for number, tile in enumerate(tiles) if tile is None]
        self.size_, self.columns = size, columns
        self.image = picture(arranged(tiles, size, self.columns))
        self.scale, self.grid = 1, False
        self.grid_color = QColor(grid_color or LINE)
        self.ground = checker(8)
        self.setMouseTracking(True)
        live(self)

    def fit(self, width):
        """物理画素の幅に収まる、最大の整数倍にする。等倍より小さくはしない。"""
        self.scale = max(width // self.image.width(), 1)
        ratio = self.devicePixelRatioF()
        # 右端と下端の線の分を加える。
        self.setFixedSize(*(int(np.ceil((side * self.scale + 1) / ratio)) for side in (self.image.width(), self.image.height())))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        ratio = self.devicePixelRatioF()
        painter.scale(1 / ratio, 1 / ratio)
        width, height = self.image.width() * self.scale, self.image.height() * self.scale
        # 余りと欠番の場所は、透明なチップと見分けられるよう、何も描かない。
        step, (full, rest) = self.size_ * self.scale, divmod(len(self.tips), self.columns)
        painter.setClipRegion(QRegion(0, 0, width + 1, full * step + 1).united(QRegion(0, full * step, rest * step + 1, step + 1))
                              if full and rest else QRegion(0, 0, (rest or self.columns) * step + 1, max(full, 1) * step + 1))
        painter.drawTiledPixmap(0, 0, width, height, self.ground)
        for number in self.gaps:
            y, x = divmod(number, self.columns)
            painter.fillRect(x * step, y * step, step, step, theme.color("window"))
        painter.drawImage(QRectF(0, 0, width, height), self.image)
        if self.grid:
            for x in range(0, width + 1, step):
                painter.fillRect(x, 0, 1, height + 1, self.grid_color)
            for y in range(0, height + 1, step):
                painter.fillRect(0, y, width + 1, 1, self.grid_color)
        painter.end()

    def at(self, position):
        """その位置のチップの番号。なければ None。"""
        step = self.size_ * self.scale / self.devicePixelRatioF()
        x, y = int(position.x() // step), int(position.y() // step)
        number = y * self.columns + x
        return number if 0 <= x < self.columns and 0 <= number < len(self.tips) else None

    def mouseMoveEvent(self, event):
        number = self.at(event.position())
        self.setToolTip("" if number is None else self.tips[number])


class SheetDialog(Dialog):
    """numbered は、属性の番号から (TIPS, RGBA) への辞書。rest は、番号のないチップ画像の一覧。"""

    def __init__(self, parent, name, numbered, rest, size):
        super().__init__(parent)
        self.setWindowTitle(f"チップのプレビュー　{name}")
        layout = QVBoxLayout(self)
        self.sheet = Sheet(*placed(numbered, rest, size), size, settings.grid_color())
        self.area = QScrollArea(alignment=Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                                verticalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.area.setWidget(self.sheet)
        line = QHBoxLayout()
        self.grid = QCheckBox("グリッド")
        self.grid.setToolTip("チップの境目に線を表示します")
        self.grid.toggled.connect(self.show_grid)
        self.state = QLabel()
        close = QPushButton("閉じる", autoDefault=False)
        close.clicked.connect(self.reject)
        line.addWidget(self.grid)
        line.addWidget(self.state)
        line.addStretch(1)
        line.addWidget(close)
        layout.addLayout(line)
        layout.addWidget(self.area, 1)
        self.count = len(numbered) + len(rest)
        self.grid.setChecked(settings.chips_grid())
        self.resize(self.wanted().boundedTo(parent.screen().availableGeometry().size() * 0.9))

    def wanted(self):
        """等倍の 2 倍が、横にちょうど収まる広さ。"""
        size = self.sizeHint()
        size.setWidth(max(WIDTH * 2 + 60, 640))
        size.setHeight(720)
        return size

    def show_grid(self, on):
        self.sheet.grid = on
        settings.save(chipsGrid=on)
        self.sheet.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def showEvent(self, event):
        super().showEvent(event)
        self.fit()

    def fit(self):
        self.layout().activate()
        self.sheet.fit(int(self.area.viewport().width() * self.devicePixelRatioF()) - 1)
        self.state.setText(f"{self.count} 個　横 {self.sheet.columns} 個　{self.sheet.scale} 倍")
