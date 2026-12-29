"""プレビューモード。通常プレビューと 1 ドット表示。"""

from math import trunc
import time

import numpy as np
from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton

from ..application.queries import screen
from ..core.rendering import GRID, ZOOMS, Renderer, scene_from_map
from . import theme
from .surface import Surface
from .widgets import Flow, Number, quiet

# 1 コマの間隔の目標。描画が間に合わなければコマを飛ばす。
INTERVAL = 1000 / 60
SIZES = ((256, 224), (320, 180), (384, 216), (480, 270), (640, 360))


class Preview(Surface):
    """カメラ、時刻、倍率は tab が持つ。"""

    moved = Signal()
    drawn = Signal()

    def __init__(self):
        super().__init__()
        self.grid = self.frame = True
        self.hide_outside = False
        self.grid_color = GRID
        self.playing = False
        self.renderer = self.key = None
        self.started = 0
        # 直前の描画にかかったミリ秒。
        self.cost = 0
        self.timer = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.update)

    @property
    def zoom(self):
        return self.tab.preview_zoom

    def set_grid_color(self, color):
        """None なら既定の色。"""
        self.grid_color = color or GRID
        self.update()

    # ---- 時刻

    def now(self):
        """0 以上の整数マイクロ秒。描画の遅れによらず、実時間で進む。"""
        if self.playing:
            return self.tab.time + (time.perf_counter_ns() - self.started) // 1000
        return self.tab.time

    def play(self, on):
        if on == self.playing:
            return
        if on:
            self.started = time.perf_counter_ns()
        else:
            self.tab.time = self.now()
            self.timer.stop()
        self.playing = on
        self.update()

    def reset(self):
        self.tab.time = 0
        self.started = time.perf_counter_ns()
        self.update()

    def state(self):
        return "カメラ ({}, {})   {:.2f} 秒".format(*self.tab.camera, self.now() / 1_000_000)

    # ---- 描画

    def prepare(self):
        """編集中のデータに合わせる。絵柄が変わっていなければ、配置だけを差し替える。"""
        data = self.tab.session.data
        output = self.tab.output[1] if self.tab.source == "deployed" and self.tab.output else None
        # 出力データがなければ、制作データを表示する。
        key = (output,) if output else (data.attributes, data.chips, data.names)
        if not self.key or len(self.key) != len(key) or any(a is not b for a, b in zip(self.key, key)):
            self.renderer = Renderer(output or scene_from_map(data))
            self.key = key
        if output:
            return
        self.renderer.scene.layers = data.layers
        self.renderer.scene.base = data.definition["baseLayer"]["number"]

    def shown(self):
        return [n for n in self.renderer.scene.layers if n not in self.tab.hidden]

    def render(self, width, height):
        self.prepare()
        if self.tab.dots:
            image = np.full((height, width, 4), (27, 35, 48, 255), np.uint8)
            dots = self.renderer.dots(self.shown())
            self.dots_box = self.centered(dots.shape[1], dots.shape[0], width, height, self.tab.dots_offset)
            area = self.dots_box & QRect(0, 0, width, height)
            if not area.isEmpty():
                y, x = area.top() - self.dots_box.top(), area.left() - self.dots_box.left()
                image[area.top():area.bottom() + 1, area.left():area.right() + 1] = \
                    dots[y:y + area.height(), x:x + area.width()]
            return image
        self.viewport = [-(-side * 100 // self.zoom) for side in (width, height)]
        image = self.renderer.draw(self.viewport, self.tab.camera, self.now(), self.zoom, self.shown(), self.grid,
                                   self.grid_color)
        return np.ascontiguousarray(image[:height, :width])

    @staticmethod
    def centered(width, height, outer_width, outer_height, offset=(0, 0)):
        return QRect(outer_width // 2 - width // 2 + offset[0], outer_height // 2 - height // 2 + offset[1], width, height)

    def screen_box(self):
        """ゲーム画面の範囲。物理画素で返す。"""
        size = screen(self.tab.session.data.editor)
        box = self.centered(size["width"], size["height"], *self.viewport)
        return QRect(*(n * self.zoom // 100 for n in (box.left(), box.top(), box.width(), box.height())))

    def decorate(self, painter):
        if self.tab.dots:
            painter.setPen(QColor("#5D7590"))
            painter.drawRect(self.dots_box.adjusted(-1, -1, 0, 0))
        else:
            box = self.screen_box()
            width, height = self.extent()
            if self.hide_outside:
                for rect in (QRect(0, 0, width, box.top()), QRect(0, box.bottom() + 1, width, height),
                             QRect(0, 0, box.left(), height), QRect(box.right() + 1, 0, width, height)):
                    painter.fillRect(rect & self.view(), theme.color("outside"))
            if self.frame:
                painter.setPen(QColor("#FFCE65"))
                painter.drawRect(box.adjusted(-1, -1, 0, 0))

    def view(self):
        return QRect(0, 0, *self.extent())

    def paintEvent(self, event):
        started = time.perf_counter()
        super().paintEvent(event)
        if self.tab is not None:
            self.cost = (time.perf_counter() - started) * 1000
            self.drawn.emit()
        if self.playing:
            # 描画が重くても、入力を処理する時間を必ず残す。
            self.timer.start(max(2, round(INTERVAL - self.cost)))

    # ---- 操作

    def pan(self, x, y):
        tab = self.tab
        if tab.dots:
            tab.dots_offset = [n + round(move) for n, move in zip(tab.dots_offset, (x, y))]
            return
        # 表示はドラッグした方向へ動くので、カメラは逆へ動く。Y は上が正。端数は次の移動へ繰り越す。
        for axis, move in ((0, -x), (1, y)):
            tab.remainder[axis] += move * 100 / self.zoom
            whole = trunc(tab.remainder[axis])
            tab.camera[axis] += whole
            tab.remainder[axis] -= whole
        self.moved.emit()

    def home(self):
        self.tab.camera, self.tab.remainder, self.tab.dots_offset = [0, 0], [0, 0], [0, 0]
        self.moved.emit()
        self.update()

    def set_zoom(self, zoom, anchor=None):
        """カメラは変えないので、中央の表示位置は保たれる。"""
        if not self.tab.dots:
            self.tab.preview_zoom = zoom
            self.moved.emit()
            self.update()


class PreviewBar(Flow):
    """プレビューの表示条件。"""

    def __init__(self, window, preview):
        super().__init__()
        self.window_, self.preview = window, preview
        self.source = QComboBox()
        for text, value in (("制作データ", "authoring"), ("出力データ", "deployed")):
            self.source.addItem(text, value)
        self.source.setToolTip("制作データには未保存の変更も反映します。出力データは、前回のデプロイの結果です")
        self.source.activated.connect(lambda: window.guard(lambda: window.set_source(self.source.currentData())))
        self.view = QComboBox()
        self.view.addItems(["通常", "1 ドット"])
        self.view.activated.connect(self.change_view)
        self.zoom = QComboBox()
        self.zoom.addItems([f"{zoom}%" for zoom in ZOOMS])
        self.zoom.activated.connect(lambda place: preview.set_zoom(ZOOMS[place]))
        self.play = QPushButton("再生", checkable=True)
        self.play.toggled.connect(self.toggle)
        reset = QPushButton("時刻を 0 に")
        reset.clicked.connect(preview.reset)
        home = QPushButton("原点へ戻る")
        home.clicked.connect(preview.home)
        self.sizes = QComboBox()
        self.sizes.addItems(["画面の解像度", *(f"{w}×{h}" for w, h in SIZES)])
        self.sizes.activated.connect(self.preset)
        self.width_, self.height_ = (Number(1, 4096) for _ in range(2))
        for box in (self.width_, self.height_):
            box.valueChanged.connect(self.resize_screen)
        self.add(self.source, self.view, self.zoom, self.play, reset, home, self.sizes, self.width_, QLabel("×"), self.height_)
        self.checks = {}
        for name, text in (("grid", "グリッド"), ("frame", "画面枠"), ("hide_outside", "画面外を隠す")):
            box = self.checks[name] = QCheckBox(text, checked=getattr(preview, name))
            box.toggled.connect(lambda on, name=name: (setattr(preview, name, on), preview.update()))
            self.add(box)
        preview.moved.connect(self.refresh)

    def toggle(self, on):
        self.play.setText("一時停止" if on else "再生")
        self.preview.play(on)

    def change_view(self, place):
        self.preview.tab.dots = bool(place)
        self.refresh()
        self.preview.update()

    def preset(self, place):
        self.sizes.setCurrentIndex(0)
        if place:
            self.set_screen(*SIZES[place - 1])

    def resize_screen(self):
        self.set_screen(self.width_.number(), self.height_.number())

    def set_screen(self, width, height):
        self.window_.perform([dict(op="SetMap", screen=dict(width=width, height=height))], "画面の解像度")

    def refresh(self):
        tab = self.preview.tab
        self.source.setCurrentIndex(self.source.findData(tab.source))
        self.view.setCurrentIndex(tab.dots)
        self.zoom.setCurrentIndex(ZOOMS.index(tab.preview_zoom))
        self.zoom.setEnabled(not tab.dots)
        self.zoom.setToolTip("1 ドット表示は等倍に固定されます" if tab.dots else "")
        size = screen(tab.session.data.editor)
        for box, key in ((self.width_, "width"), (self.height_, "height")):
            with quiet(box):
                box.setValue(size[key])
