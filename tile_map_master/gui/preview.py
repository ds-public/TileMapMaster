"""プレビュー。ゲーム画面だけを、主画面の手前に出す別の窓に表示する。

窓の出し方と表示倍率のコピー元: EventSceneMaster event_scene_master/preview.py
コミット: 541504d
変更点: 主画面の編集を続けて反映するため、窓は 1 つを使い続ける。キーでカメラを動かす。
"""

from math import floor, trunc
import time

import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton, QVBoxLayout, QWidget

from ..adapters import settings
from ..application.queries import screen
from ..core.rendering import GRID, Renderer, camera_range, placement, scene_from_map
from .surface import Surface
from .tips import attach
from .widgets import Flow, Number, quiet

# 1 コマの間隔の目標。描画が間に合わなければコマを飛ばす。
INTERVAL = 1000 / 60
# 処理が長く止まった後に、カメラが遠くへ飛ばないようにする秒数。
LONGEST = 0.1
SIZES = ((256, 224), (320, 180), (384, 216), (480, 270), (640, 360))
# 0 は、縦横比を保って表示領域いっぱいに広げる。
ZOOMS = {0: "全体", 1: "1倍", 2: "2倍", 3: "3倍", 4: "4倍"}
# 全体マップの、表示領域に対する幅と高さの上限、端からの間隔、最小の辺（物理画素）。
MAP_SHARE = (0.3, 0.3)
MAP_MARGIN = 12
MAP_LEAST = 4
MAP_FRAME = "#FFCE65"
KEY = Qt.Key
# カメラの向き。Y は上が正。
MOVES = {KEY.Key_Left: (-1, 0), KEY.Key_A: (-1, 0), KEY.Key_Right: (1, 0), KEY.Key_D: (1, 0),
         KEY.Key_Up: (0, 1), KEY.Key_W: (0, 1), KEY.Key_Down: (0, -1), KEY.Key_S: (0, -1)}


class Preview(Surface):
    """ゲーム画面の表示。カメラと時刻は tab が持つ。"""

    drawn = Signal()
    resized = Signal()
    turned = Signal(int)

    def __init__(self):
        super().__init__()
        self.grid = False
        self.grid_color = GRID
        # 全体マップを重ねるか。絵は、配置か大きさが変わるまで使い回す。
        self.show_map = settings.preview_map()
        self.map_key = self.map_image = None
        self.playing = False
        # 0 なら全体。
        self.scale = 0
        # カメラを動かす速さ（px/秒）と、押しているキー。
        self.speed = settings.preview_speed()
        self.held = set()
        self.stepped = 0
        self.renderer = self.key = None
        self.started = 0
        # 直前の描画にかかったミリ秒。
        self.cost = 0
        self.timer = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.update)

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
        if on == self.playing or on and self.tab is None:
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

    def screen_size(self):
        size = screen(self.tab.session.data.editor)
        return size["width"], size["height"]

    def render(self, width, height):
        self.prepare()
        if self.tab.dots:
            return self.renderer.dots(self.shown())
        return self.renderer.draw((width, height), self.tab.camera, self.now(), 100, self.shown(), self.grid, self.grid_color)

    def ratio(self):
        """ゲーム画面の 1 px を表示する、物理画素の数。1 ドット表示では、つねに等倍。"""
        if self.tab.dots:
            return 1
        return self.scale or min(outer / inner for outer, inner in zip(self.extent(), self.screen_size()))

    def largest(self):
        """表示領域に収まる、最大の整数の倍率。等倍も収まらなければ 0。"""
        return floor(min(outer / inner for outer, inner in zip(self.extent(), self.screen_size())))

    def area(self, width, height):
        """width × height の絵を置く範囲。物理画素で返す。"""
        ratio, moved = self.ratio(), self.tab.dots_offset if self.tab.dots else (0, 0)
        sides = [max(1, round(side * ratio)) for side in (width, height)]
        return QRect(*((outer - side) // 2 + move for outer, side, move in zip(self.extent(), sides, moved)), *sides)

    def paintEvent(self, event):
        started = time.perf_counter()
        self.step(started)
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self.tab is not None:
            self.limit()
            image = self.picture(*self.screen_size())
            # 以後は物理画素の座標で描く。補間はしない。
            painter.scale(1 / self.devicePixelRatioF(), 1 / self.devicePixelRatioF())
            painter.drawImage(self.area(image.width(), image.height()), image)
            if self.show_map and not self.tab.dots:
                self.draw_map(painter)
        painter.end()
        if self.tab is not None:
            self.cost = (time.perf_counter() - started) * 1000
            self.drawn.emit()
            if self.playing or self.held:
                # 描画が重くても、入力を処理する時間を必ず残す。
                self.timer.start(max(2, round(INTERVAL - self.cost)))

    # ---- 全体マップ

    def map_area(self):
        """全体マップを置く範囲。表示領域の右上に、縦横比を保って収める。物理画素で返す。"""
        rows, columns = self.renderer.scene.layers[self.renderer.scene.base].grid.shape
        width, height = self.extent()
        scale = min(width * MAP_SHARE[0] / columns, height * MAP_SHARE[1] / rows)
        sides = [max(MAP_LEAST, round(count * scale)) for count in (columns, rows)]
        return QRect(width - MAP_MARGIN - sides[0], MAP_MARGIN, *sides)

    def map_cursor(self):
        """全体マップの中で、ゲーム画面に映っている範囲。物理画素で返す。"""
        area, scene, view = QRectF(self.map_area()), self.renderer.scene, self.screen_size()
        base = scene.layers[scene.base]
        start = [place for place, _ in placement(base, True, scene.size, view, self.tab.camera, 0)]
        ratio = [side / (count * scene.size) for side, count in zip((area.width(), area.height()), base.grid.shape[::-1])]
        seen = QRectF(area.x() - start[0] * ratio[0], area.y() - start[1] * ratio[1], view[0] * ratio[0], view[1] * ratio[1])
        return seen & area

    def draw_map(self, painter):
        area, shown = self.map_area(), self.shown()
        scene = self.renderer.scene
        key = [self.renderer, scene.base, area.size(), shown, *(scene.layers[n] for n in {*shown, scene.base})]
        if not self.map_key or len(key) != len(self.map_key) or \
                any(a is not b and (not isinstance(a, (int, list, type(area.size()))) or a != b) for a, b in zip(key, self.map_key)):
            pixels = np.ascontiguousarray(self.renderer.miniature(shown))
            rows, columns = pixels.shape[:2]
            image = QImage(pixels.data, columns, rows, columns * 4, QImage.Format.Format_RGBA8888)
            # 縮めるときは、細い地形が消えないように平均する。
            smooth = area.width() < columns or area.height() < rows
            self.map_image = image.scaled(area.size(), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
                                          if smooth else Qt.TransformationMode.FastTransformation).copy()
            self.map_key = key
        painter.fillRect(area.adjusted(-2, -2, 2, 2), QColor("#8FA0B8"))
        painter.drawImage(area, self.map_image)
        # 明るい地形の上でも見えるように、暗い線で縁取る。
        for color, width in (("#000000", 4), (MAP_FRAME, 2)):
            pen = QPen(QColor(color), width)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            painter.drawRect(self.map_cursor())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    # ---- 操作

    def step(self, now):
        """押しているキーの向きへ、経過した時間の分だけカメラを動かす。"""
        passed, self.stepped = min(now - self.stepped, LONGEST), now
        if self.tab is None or not self.held:
            return
        # 矢印と WASD を同時に押しても、速さは変えない。
        ways = {MOVES[key] for key in self.held}
        x, y = (sum(way[axis] for way in ways) for axis in (0, 1))
        self.move_camera(x * self.speed * passed, y * self.speed * passed)

    def move_camera(self, x, y):
        """ゲーム画面の px で動かす。Y は上が正。端数は次の移動へ繰り越す。"""
        tab = self.tab
        for axis, move in enumerate((x, y)):
            tab.remainder[axis] += move
            whole = trunc(tab.remainder[axis])
            tab.remainder[axis] -= whole
            if tab.dots:
                tab.dots_offset[axis] += whole if axis else -whole
            else:
                tab.camera[axis] += whole
        self.limit()

    def limit(self):
        """表示する範囲を、基準レイヤーの中に収める。1 ドット表示では、絵の端が表示領域の内側に入らないようにする。"""
        tab = self.tab
        self.prepare()
        if tab.dots:
            place, ends = tab.dots_offset, []
            for outer, side in zip(self.extent(), self.renderer.dots_size(self.shown())):
                spare = min(outer - side, 0)
                ends.append((spare - spare // 2, -(spare // 2)))
        else:
            place, ends = tab.camera, camera_range(self.renderer.scene, self.screen_size())
        for axis, (least, most) in enumerate(ends):
            if not least <= place[axis] <= most:
                place[axis] = min(max(place[axis], least), most)
                tab.remainder[axis] = 0

    def pan(self, x, y):
        # 表示はドラッグした方向へ動くので、カメラは逆へ動く。
        ratio = self.ratio()
        self.move_camera(-x / ratio, y / ratio)

    def home(self):
        self.tab.camera, self.tab.remainder, self.tab.dots_offset = [0, 0], [0, 0], [0, 0]
        self.update()

    def wheelEvent(self, event):
        steps = event.angleDelta().y()
        if self.tab is not None and steps:
            self.turned.emit(1 if steps > 0 else -1)

    def keyPressEvent(self, event):
        extra = event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        if event.key() not in MOVES or extra or self.tab is None:
            super().keyPressEvent(event)
        elif not event.isAutoRepeat():
            now = time.perf_counter()
            self.step(now)
            self.held.add(event.key())
            self.update()

    def keyReleaseEvent(self, event):
        if event.key() not in MOVES:
            super().keyReleaseEvent(event)
        elif not event.isAutoRepeat():
            self.step(time.perf_counter())
            self.held.discard(event.key())
            self.update()

    def focusOutEvent(self, event):
        # 離したことが届かなくなるため、押していないことにする。
        self.held.clear()
        super().focusOutEvent(event)


class PreviewWindow(QWidget):
    """主画面より常に手前に出る窓。閉じても破棄せず、次も同じ位置と広さで開く。"""

    def __init__(self, window):
        super().__init__(window, Qt.WindowType.Window)
        self.window_ = window
        self.setWindowTitle("プレビュー")
        self.resize(1200, 780)
        self.placed = False
        self.wanted = settings.preview_zoom()
        self.canvas = preview = Preview()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        bar = Flow()
        # 地の色を、窓とラベルに揃える。
        bar.setObjectName("")
        layout.addWidget(bar)
        self.banner = QLabel(objectName="warning", wordWrap=True)
        self.banner.hide()
        layout.addWidget(self.banner)
        layout.addWidget(preview, 1)
        self.state = QLabel()
        layout.addWidget(self.state)
        self.play = QPushButton("再生", checkable=True)
        self.play.toggled.connect(self.toggle)
        reset = QPushButton("時刻を 0 に")
        reset.clicked.connect(preview.reset)
        home = QPushButton("原点へ戻る")
        home.clicked.connect(preview.home)
        self.zoom = QComboBox()
        for value, text in ZOOMS.items():
            self.zoom.addItem(text, value)
        self.zoom.activated.connect(lambda _: self.choose_zoom(self.zoom.currentData()))
        self.speed = Number(1, 4096)
        self.speed.setValue(preview.speed)
        self.speed.valueChanged.connect(self.change_speed)
        self.sizes = QComboBox()
        self.sizes.addItems(["画面の解像度", *(f"{w}×{h}" for w, h in SIZES)])
        self.sizes.activated.connect(self.preset)
        self.width_, self.height_ = (Number(1, 4096) for _ in range(2))
        for box in (self.width_, self.height_):
            box.valueChanged.connect(self.resize_screen)
        self.source = QComboBox()
        for text, value in (("制作データ", "authoring"), ("出力データ", "deployed")):
            self.source.addItem(text, value)
        self.source.setToolTip("制作データには未保存の変更も反映します。出力データは、前回のデプロイの結果です")
        self.source.activated.connect(lambda: window.guard(lambda: window.set_source(self.source.currentData())))
        self.view = QComboBox()
        self.view.addItems(["通常", "1 ドット"])
        self.view.activated.connect(self.change_view)
        self.grid = QCheckBox("グリッド", checked=preview.grid)
        self.grid.toggled.connect(self.show_grid)
        self.map = QCheckBox("全体マップ", checked=preview.show_map)
        self.map.toggled.connect(self.show_map)
        bar.add(self.play, reset, home, QLabel("表示"), self.zoom, QLabel("移動 px/秒"), self.speed,
                self.sizes, self.width_, QLabel("×"), self.height_, self.source, self.view, self.map, self.grid)
        for widget in (self.play, reset, home, self.zoom, self.sizes, self.source, self.view, self.map, self.grid):
            # キーはいつでもカメラの操作に使う。
            widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for box in (self.speed, self.width_, self.height_):
            box.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            box.lineEdit().returnPressed.connect(preview.setFocus)
        preview.resized.connect(self.fit_zoom)
        preview.turned.connect(self.turn)
        preview.drawn.connect(lambda: self.state.setText(preview.state()))

    # ---- 開閉

    def open(self):
        """手前に出し、すぐに動かす。"""
        if not self.placed:
            self.placed = True
            area = self.window_.screen().availableGeometry()
            self.resize(self.size().boundedTo(area.size() * 0.9))
            self.move(area.center() - self.rect().center())
        self.refresh()
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        self.canvas.setFocus()
        self.play.setChecked(True)

    def showEvent(self, event):
        super().showEvent(event)
        attach(self)

    def closeEvent(self, event):
        self.play.setChecked(False)
        self.canvas.held.clear()
        super().closeEvent(event)

    def keyPressEvent(self, event):
        if event.key() == KEY.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def attach_tab(self, tab):
        """表示するマップを切り替える。再生していれば、続ける。"""
        self.canvas.play(False)
        self.canvas.held.clear()
        self.canvas.tab = tab
        self.canvas.play(self.play.isChecked())

    # ---- 表示の条件

    def toggle(self, on):
        self.play.setText("一時停止" if on else "再生")
        self.canvas.play(on)

    def show_grid(self, on):
        self.canvas.grid = on
        self.canvas.update()

    def show_map(self, on):
        self.canvas.show_map = on
        settings.save(previewMap=on)
        self.canvas.update()

    def change_speed(self):
        self.canvas.speed = self.speed.number()
        settings.save(previewSpeed=self.canvas.speed)

    def choose_zoom(self, zoom):
        self.wanted = zoom
        settings.save(previewZoom=zoom)
        self.fit_zoom()

    def turn(self, step):
        """ホイールで、収まる倍率の中から 1 つ変える。"""
        if not self.canvas.tab.dots:
            self.choose_zoom(min(max(self.canvas.scale + step, 0), self.canvas.largest(), max(ZOOMS)))

    def fit_zoom(self):
        """収まらない倍率を選べなくする。選んでいた倍率が収まらない間は、収まる最大の倍率で示す。"""
        if self.canvas.tab is None:
            return
        largest = self.canvas.largest()
        for place, value in enumerate(ZOOMS):
            fits = value <= largest
            self.zoom.model().item(place).setEnabled(fits)
            self.zoom.setItemData(place, None if fits else "表示領域に収まりません。窓を広げると選べます", Qt.ItemDataRole.ToolTipRole)
        self.canvas.scale = min(self.wanted, largest)
        self.zoom.setCurrentIndex(self.zoom.findData(self.canvas.scale))
        self.canvas.update()

    def change_view(self, place):
        self.canvas.tab.dots = bool(place)
        self.refresh()

    def preset(self, place):
        self.sizes.setCurrentIndex(0)
        if place:
            self.set_screen(*SIZES[place - 1])

    def resize_screen(self):
        self.set_screen(self.width_.number(), self.height_.number())

    def set_screen(self, width, height):
        self.window_.perform([dict(op="SetMap", screen=dict(width=width, height=height))], "画面の解像度")

    def refresh(self):
        """制作データと、選択中のマップの表示条件に合わせる。"""
        tab = self.canvas.tab
        if tab is None:
            return
        self.setWindowTitle(f"プレビュー　{tab.session.name}")
        self.source.setCurrentIndex(self.source.findData(tab.source))
        self.view.setCurrentIndex(tab.dots)
        self.zoom.setEnabled(not tab.dots)
        self.map.setEnabled(not tab.dots)
        self.map.setToolTip("1 ドット表示では、全体がそのまま見えます" if tab.dots else "")
        self.zoom.setToolTip("1 ドット表示は等倍に固定されます" if tab.dots else "")
        for box, value in zip((self.width_, self.height_), self.canvas.screen_size()):
            with quiet(box):
                box.setValue(value)
        self.fit_zoom()
