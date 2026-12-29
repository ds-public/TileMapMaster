"""マップモードのキャンバス。選択レイヤーのセルを編集する。"""

from copy import copy
import json

import numpy as np
from PySide6.QtCore import QLine, QPointF, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF

from ..core.animation import POSE
from ..core.layers import write_rows
from ..core.model import Layer
from ..core.painting import line
from ..core.rendering import Look, Renderer, Scene, arrangement, scene_from_map
from . import theme
from .surface import Surface

TOOLS = dict(pen=("配置", "B"), erase=("消去", "E"), rect=("矩形塗り", "U"), fill=("塗りつぶし", "G"), select=("選択", "M"))
COLLISION = "#FF5C7A"


def marker(size):
    """画素が見えないチップを置いたセルの目印。"""
    tile = np.zeros((size, size), np.uint32)
    tile[np.arange(size), np.arange(size)] = tile[np.arange(size), size - 1 - np.arange(size)] = 0xFF8C7A5C
    return tile


def stamp(collision, size):
    """コリジョンの形状を、半透明の面と輪郭で表したチップ 1 枚分の RGBA。"""
    image = QImage(size, size, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    shape = collision["shape"]
    if shape != "None":
        if shape == "Rectangle":
            x, y, w, h = (collision[key] for key in ("x", "y", "width", "height"))
            points = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        else:
            points = collision["points"]
        painter = QPainter(image)
        color = QColor(COLLISION)
        color.setAlpha(110)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([QPointF(*point) for point in points]))
        painter.end()
    return np.frombuffer(image.constBits(), np.uint8).reshape(size, size, 4).copy()


class Canvas(Surface):
    """draft は、確定前の配置を加えた表示用の配列。確定するまで session には触れない。"""

    hovered = Signal(object)
    zoomed = Signal()
    picked = Signal(object)

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.tool = "pen"
        self.show_others = self.show_collision = self.skip_empty = False
        self.show_grid = True
        self.set_grid_color(None)
        self.cell = None
        self.draft = None
        # ドラッグ中の操作。種類、開始セル、塗ったセルの配列など。
        self.drag = None
        # 位置を決めている途中の貼り付け。(配列, X, Y)
        self.floating = None
        self.key = None

    def set_grid_color(self, color):
        """None なら既定の色。"""
        self.grid_color = QColor(color) if color else QColor(120, 190, 210, 70)
        self.update()

    # ---- 描画

    def prepare(self):
        """属性とチップ画像が変わったときだけ、絵柄を作り直す。"""
        data = self.tab.session.data
        key = data.attributes, data.chips, data.names
        if self.key and all(a is b for a, b in zip(self.key, key)):
            return
        scene = scene_from_map(data)
        for look in scene.looks:
            if look:
                # 編集中に見た目が変わらないよう、アニメーションではなく初期姿勢を表示する。
                look.animation = None
        self.renderer = Renderer(scene)
        tiles = self.renderer.tiles
        blank = ~tiles.any(axis=(1, 2))
        blank[0] = False
        tiles[blank] = marker(scene.size)
        # 全レイヤーの表示では、目印を出さない。
        self.plain = copy(self.renderer)
        self.plain.lookup = np.where(blank[self.renderer.lookup], 0, self.renderer.lookup)
        looks = {}
        for name in data.names:
            shape = data.attributes[name].get("collision", {"shape": "None"}) if name else {"shape": "None"}
            text = json.dumps(shape)
            if text not in looks:
                pixels = stamp(shape, scene.size)
                looks[text] = Look(POSE | dict(image=None), lambda image, pixels=pixels: pixels, "#00000000")
            looks[name] = looks[text]
        self.collisions = Renderer(Scene(scene.size, 0, {}, [looks[name] for name in data.names]))
        self.key = key

    def tile(self, attribute):
        """一覧のアイコンに使う画素。"""
        self.prepare()
        number = self.tab.session.data.names.index(attribute) + 1
        return self.renderer.tiles[self.renderer.lookup[number]]

    @property
    def zoom(self):
        return self.tab.zoom

    @property
    def size_(self):
        return self.tab.session.data.definition["chipSize"]

    @property
    def layer(self):
        return self.tab.session.data.layers[self.tab.layer]

    @property
    def ground(self):
        """座標の起点と、表示範囲の基準にするレイヤー。"""
        data = self.tab.session.data
        return data.layers[data.definition["baseLayer"]["number"]] if self.tab.whole else self.layer

    def arrange(self):
        """全レイヤーの表示に使う場面を、編集中のデータに合わせる。"""
        self.prepare()
        data, scene = self.tab.session.data, self.plain.scene
        scene.layers, scene.base = data.layers, data.definition["baseLayer"]["number"]
        return scene

    def set_whole(self, on):
        """表示を切り替える。選択レイヤーの同じ場所が、画面の同じ位置に残るようにする。"""
        if on == self.tab.whole:
            return
        place = arrangement(self.arrange())[self.tab.layer]
        self.tab.whole = on
        self.tab.origin = [n + (start if on else -start) for n, (start, _) in zip(self.tab.origin, place)]
        self.cell = None
        self.hovered.emit(None)
        self.reveal()
        self.update()

    def corner(self):
        """左上の論理座標。縮小表示で絵柄がちらつかないよう、間引きの単位に揃える。"""
        step = max(100 // self.zoom, 1)
        return [int(n // step) * step for n in self.tab.origin]

    def render(self, width, height):
        if self.tab.whole:
            scene = self.arrange()
            shown = [number for number in scene.layers if number not in self.tab.hidden]
            return self.plain.overview((height, width), self.corner(), self.zoom, shown,
                                       self.collisions if self.show_collision else None).copy()
        self.prepare()
        layer = self.layer
        if self.draft is not None:
            layer = Layer(layer.definition, self.draft)
        others = []
        if self.show_others:
            others = [item for number, item in self.tab.session.data.layers.items()
                      if number != self.tab.layer and number not in self.tab.hidden]
        return self.renderer.cells((height, width), self.corner(), self.zoom, layer, others,
                                   above=self.collisions if self.show_collision else None).copy()

    def box(self, x, y, width, height):
        """セルの範囲を物理画素の矩形へ直す。"""
        left, top = self.corner()
        size = self.size_
        edges = [(n * size - start) * self.zoom // 100
                 for n, start in ((x, left), (y, top), (x + width, left), (y + height, top))]
        return QRect(edges[0], edges[1], edges[2] - edges[0], edges[3] - edges[1])

    def decorate(self, painter):
        width, height = self.extent()
        rows, columns = self.ground.grid.shape
        area = self.box(0, 0, columns, rows)
        view = QRect(0, 0, width, height)
        inside = area & view
        if not self.tab.whole:
            for rect in (QRect(0, 0, width, inside.top()), QRect(0, inside.bottom() + 1, width, height),
                         QRect(0, 0, inside.left(), height), QRect(inside.right() + 1, 0, width, height)) \
                    if not inside.isEmpty() else (view,):
                painter.fillRect(rect & view, theme.color("outside"))
        step = self.size_ * self.zoom // 100
        if self.show_grid and step >= 4 and not inside.isEmpty():
            painter.setPen(self.grid_color)
            # 各セルの左上の 1 画素に線を引く。
            first = (inside.left() - area.left() + step - 1) // step * step + area.left()
            painter.drawLines([QLine(x, inside.top(), x, inside.bottom()) for x in range(first, inside.right() + 1, step)])
            first = (inside.top() - area.top() + step - 1) // step * step + area.top()
            painter.drawLines([QLine(inside.left(), y, inside.right(), y) for y in range(first, inside.bottom() + 1, step)])
        painter.setPen(QColor("#5D7590"))
        painter.drawRect(area.adjusted(-1, -1, 0, 0))
        if self.tab.whole:
            return
        if self.drag and self.drag["tool"] == "rect":
            self.outline(painter, self.box(*self.drag["rect"]), "#FFCE65")
        if self.tab.selection:
            self.outline(painter, self.box(*self.tab.selection), "#FFFFFF", dashed=True)
        if self.floating:
            block, x, y = self.floating
            self.outline(painter, self.box(x, y, *block.shape[::-1]), "#48D9BE", dashed=True)
        elif self.cell and not self.drag:
            self.outline(painter, self.box(*self.cell, 1, 1), "#48D9BE")

    @staticmethod
    def outline(painter, rect, color, dashed=False):
        rect = rect.adjusted(0, 0, -1, -1)
        painter.setPen(QPen(QColor("#101722"), 3))
        painter.drawRect(rect)
        painter.setPen(QPen(QColor(color), 1, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine))
        painter.drawRect(rect)

    # ---- 表示の移動

    def point(self, x, y):
        """物理画素の位置にあるセル。レイヤーの外の場合もある。"""
        return tuple(int((n * 100 / self.zoom + start) // self.size_) for n, start in zip((x, y), self.corner()))

    def contains(self, cell):
        rows, columns = self.ground.grid.shape
        return 0 <= cell[0] < columns and 0 <= cell[1] < rows

    def pan(self, x, y):
        self.tab.origin = [n - moved * 100 / self.zoom for n, moved in zip(self.tab.origin, (x, y))]

    def set_zoom(self, zoom, anchor=None):
        anchor = anchor or [n / 2 for n in self.extent()]
        self.tab.origin = [start + n * 100 / self.zoom - n * 100 / zoom for start, n in zip(self.tab.origin, anchor)]
        self.tab.zoom = zoom
        self.zoomed.emit()
        self.update()

    def fit(self):
        """レイヤー全体（全レイヤーの表示では、基準レイヤー）が入る最大の倍率で、中央に表示する。"""
        sides = [n * self.size_ for n in self.ground.grid.shape[::-1]]
        view = self.extent()
        zoom = max((z for z in (25, 50, 100, 200, 400) if all(n * z // 100 <= v for n, v in zip(sides, view))), default=25)
        self.tab.zoom = zoom
        self.tab.origin = [(n - v * 100 / zoom) / 2 for n, v in zip(sides, view)]
        self.zoomed.emit()
        self.update()

    def reveal(self):
        """レイヤーがまったく見えない位置にあれば、倍率を変えずに中央へ移す。"""
        rows, columns = self.ground.grid.shape
        if not self.box(0, 0, columns, rows).intersects(QRect(0, 0, *self.extent())):
            self.tab.origin = [(n * self.size_ - v * 100 / self.zoom) / 2 for n, v in zip((columns, rows), self.extent())]

    # ---- 編集

    def number(self):
        """塗る値。消しゴムと空の選択では 0。"""
        name = None if self.tool == "erase" else self.tab.attribute
        return name, self.tab.session.data.names.index(name) + 1 if name else 0

    def press(self, x, y, modifiers):
        if self.tab.whole:
            return
        cell = self.point(x, y)
        if self.floating:
            block, left, top = self.floating
            if left <= cell[0] < left + block.shape[1] and top <= cell[1] < top + block.shape[0]:
                self.drag = dict(tool="float", start=cell, place=(left, top))
            else:
                self.commit_paste()
            return
        if self.tool in ("pen", "erase"):
            # 他のセッションが編集中なら、塗り始める前に知らせる。
            if not self.window_.begin():
                return
            name, value = self.number()
            self.drag = dict(tool="pen", last=cell, name=name, value=value, mask=np.zeros(self.layer.grid.shape, bool))
            self.draft = self.layer.grid.copy()
            self.stroke(cell)
        elif self.tool == "fill":
            if self.contains(cell):
                self.window_.perform([dict(op="FloodFill", layer=self.tab.layer, at=list(cell), attribute=self.number()[0])],
                                     "塗りつぶし")
        else:
            self.drag = dict(tool=self.tool, start=cell, rect=(*cell, 1, 1))
            if self.tool == "select":
                self.select(self.clip(*cell, 1, 1))
        self.update()

    def stroke(self, cell):
        drag = self.drag
        drag["mask"] |= line(drag["mask"].shape, drag["last"], cell, 1)
        self.draft[drag["mask"]] = drag["value"]
        drag["last"] = cell

    def clip(self, x, y, width, height):
        """レイヤーに重なる範囲。なければ None。"""
        rows, columns = self.layer.grid.shape
        left, top = max(x, 0), max(y, 0)
        right, bottom = min(x + width, columns), min(y + height, rows)
        return (left, top, right - left, bottom - top) if left < right and top < bottom else None

    def hover(self, x, y, held):
        cell = self.point(x, y)
        if cell == self.cell:
            return
        self.cell = cell
        self.hovered.emit(cell if self.contains(cell) else None)
        if held and self.drag:
            drag = self.drag
            if drag["tool"] == "pen":
                self.stroke(cell)
            elif drag["tool"] == "float":
                self.move_paste(*(now - start + place for now, start, place in zip(cell, drag["start"], drag["place"])))
            else:
                low, high = ([pick(pair) for pair in zip(drag["start"], cell)] for pick in (min, max))
                drag["rect"] = (*low, high[0] - low[0] + 1, high[1] - low[1] + 1)
                if drag["tool"] == "select":
                    self.select(self.clip(*drag["rect"]))
        self.update()

    def leaveEvent(self, event):
        self.cell = None
        self.hovered.emit(None)
        self.update()

    def release(self):
        drag, self.drag = self.drag, None
        if not drag:
            return
        if drag["tool"] == "pen":
            self.draft = None
            cells = np.argwhere(drag["mask"])[:, ::-1].tolist()
            if cells:
                self.window_.perform([dict(op="SetCells", layer=self.tab.layer, cells=cells, attribute=drag["name"])],
                                     "配置" if drag["name"] else "消去")
            else:
                self.window_.settle()
        elif drag["tool"] == "rect":
            rect = self.clip(*drag["rect"])
            if rect:
                self.window_.perform([dict(op="FillRect", layer=self.tab.layer, rect=list(rect), attribute=self.number()[0])],
                                     "矩形塗り")
        self.update()

    def pick(self, x, y):
        cell = self.point(x, y)
        if self.contains(cell) and not self.tab.whole:
            value = self.layer.grid[cell[1], cell[0]]
            self.picked.emit(self.tab.session.data.names[value - 1] if value else None)

    def select(self, rect):
        self.tab.selection = rect
        self.window_.update_actions()
        self.update()

    # ---- 貼り付け

    def copied(self):
        """選択範囲の配置。別のマップへも貼れるよう、属性 ID を付ける。"""
        x, y, width, height = self.tab.selection
        return self.tab.session.data.names, self.layer.grid[y:y + height, x:x + width].copy()

    def start_paste(self, block):
        """block は現在のマップの索引で表した配列。"""
        self.cancel()
        if self.tab.selection:
            x, y = self.tab.selection[:2]
        elif self.cell and self.contains(self.cell):
            x, y = self.cell
        else:
            x, y = (max(n, 0) for n in self.point(0, 0))
        self.tab.selection = None
        self.floating = block, x, y
        self.move_paste(x, y)
        self.setFocus()

    def visible_paste(self):
        """貼り付ける範囲のうち、レイヤーに収まる部分の配置と位置。"""
        block, x, y = self.floating
        place = self.clip(x, y, *block.shape[::-1])
        if not place:
            return None
        left, top, width, height = place
        return block[top - y:top - y + height, left - x:left - x + width], place

    def move_paste(self, x, y):
        self.floating = self.floating[0], x, y
        self.draft = self.layer.grid.copy()
        found = self.visible_paste()
        if found:
            part, (left, top, width, height) = found
            np.copyto(self.draft[top:top + height, left:left + width], part, where=part > 0 if self.skip_empty else True)
        self.update()

    def commit_paste(self):
        """位置を確定する。貼り付け中でなければ何もしない。"""
        if not self.floating:
            return
        found = self.visible_paste()
        self.cancel()
        if not found:
            return
        part, place = found
        items = [] if self.skip_empty else [dict(op="FillRect", layer=self.tab.layer, rect=list(place), attribute=None)]
        rows = write_rows(part, self.tab.session.data.names, *place[:2])
        if rows:
            items.append(dict(op="SetRuns", layer=self.tab.layer, rows=rows))
        if items and self.window_.perform(items, "貼り付け"):
            self.select(place)

    def cancel(self):
        """確定前の操作を取り消す。取り消すものがあれば True。"""
        active = bool(self.drag or self.floating)
        stroking = self.drag and self.drag["tool"] == "pen"
        self.drag = self.floating = self.draft = None
        if stroking:
            self.window_.settle()
        self.update()
        return active

    def keyPressEvent(self, event):
        moves = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if self.tab is None:
            super().keyPressEvent(event)
        elif event.key() in moves:
            x, y = moves[event.key()]
            if self.floating:
                self.move_paste(self.floating[1] + x, self.floating[2] + y)
            else:
                self.tab.origin = [n + move * self.size_ for n, move in zip(self.tab.origin, (x, y))]
                self.update()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.floating:
            self.commit_paste()
        elif event.key() == Qt.Key.Key_Escape:
            self.cancel()
        else:
            super().keyPressEvent(event)
