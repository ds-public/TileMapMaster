"""画像モードの描画キャンバス。要素画像 1 枚を編集する。

操作方法のコピー元: SpriteMaster sprite_master/gui/canvas.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: 編集を CLI と同じ操作列で行い、倍率を整数倍に限り、タイル表示を加えた。
"""

import numpy as np
from PySide6.QtCore import QLine, QMimeData, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication

from ..core.colors import hex_color
from ..core.painting import line
from ..core.problem import Problem
from . import theme
from .surface import Surface
from .widgets import checker, picture

PIXEL_TOOLS = dict(pen=("ペン", "B"), erase=("消しゴム", "E"), pick=("スポイト", "I"), fill=("塗りつぶし", "G"),
                   line=("直線", "L"), rect=("矩形", "U"), ellipse=("楕円", "O"), select=("選択", "M"))
LABELS = {name: text for name, (text, _) in PIXEL_TOOLS.items()}
# 透明画素の RGB も残すため、通常の画像とは別に、画素をそのまま入れる。
FORMAT = "application/x-tilemapmaster-pixels"
LIMIT = 4096


def write_clipboard(clipboard, pixels):
    data = QMimeData()
    data.setImageData(picture(pixels))
    height, width = pixels.shape[:2]
    data.setData(FORMAT, np.array([width, height], "<u4").tobytes() + pixels.tobytes())
    clipboard.setMimeData(data)


def read_clipboard(clipboard):
    """クリップボードの画素。画像がなければ None。"""
    data = clipboard.mimeData()
    if data is None:
        return None
    raw = bytes(data.data(FORMAT).data()) if data.hasFormat(FORMAT) else b""
    if len(raw) > 8:
        width, height = np.frombuffer(raw[:8], "<u4").tolist()
        if max(width, height) <= LIMIT and len(raw) == 8 + width * height * 4:
            return np.frombuffer(raw[8:], np.uint8).reshape(height, width, 4).copy()
    if not data.hasImage():
        return None
    image = QImage(clipboard.image()).convertToFormat(QImage.Format.Format_RGBA8888)
    if image.isNull():
        return None
    if max(image.width(), image.height()) > LIMIT:
        raise Problem("INVALID_IMAGE", f"貼り付ける画像は {LIMIT:,} px 四方までです。")
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).copy()


def runs(mask):
    """真の部分を、行ごとの矩形 (X, Y, 幅, 1) に分ける。"""
    for y, row in enumerate(mask):
        edges = np.flatnonzero(np.diff(row.astype(np.int8), prepend=0, append=0)).reshape(-1, 2).tolist()
        for start, end in edges:
            yield [start, y, end - start, 1]


class PixelCanvas(Surface):
    """draft は、確定前の操作を加えた表示用の画素。確定するまで session には触れない。"""

    zooms = (100, 200, 300, 400, 600, 800, 1200, 1600, 2400, 3200, 4800, 6400)
    hovered = Signal(object)
    zoomed = Signal()
    picked = Signal(str)

    def __init__(self, window):
        super().__init__()
        self.window_ = window
        self.tool = "pen"
        self.color = "#FF000000"
        self.size_px = 1
        self.filled = self.blend = self.tiled = False
        self.grid = True
        self.cell = None
        self.drag = None
        self.draft = None
        # 位置を決めている途中の画素。(配列, X, Y)。選択範囲を持ち上げた場合は、origin が元の範囲。
        self.floating = self.origin = None
        self.tile = checker()
        self.setCursor(Qt.CursorShape.CrossCursor)

    def release_space(self):
        self.space = False
        self.setCursor(Qt.CursorShape.CrossCursor)

    # ---- 描画

    @property
    def pixels(self):
        owner, element = self.tab.element.split("/")
        return self.tab.session.data.chips[owner].elements[element]

    @property
    def ready(self):
        return self.tab is not None and self.tab.element is not None

    @property
    def zoom(self):
        return self.tab.image_zoom or 100

    def side(self):
        return len(self.pixels)

    def area(self):
        """中央の 1 枚を表示する範囲。物理画素。"""
        side = self.side() * self.zoom // 100
        return QRect(*((n - side) // 2 + round(moved) for n, moved in zip(self.extent(), self.tab.image_offset)), side, side)

    def picture(self, width, height):
        result = QImage(width, height, QImage.Format.Format_RGB32)
        result.fill(theme.color("canvas"))
        painter = QPainter(result)
        if not self.ready:
            painter.setPen(theme.color("message"))
            font = painter.font()
            font.setPixelSize(round(14 * self.devicePixelRatioF()))
            painter.setFont(font)
            painter.drawText(result.rect(), Qt.AlignmentFlag.AlignCenter, "チップ画像を作成してください")
            painter.end()
            return result
        if self.tab.image_zoom is None:
            self.fit()
        image = picture(self.pixels if self.draft is None else self.draft)
        area = self.area()
        if self.tiled:
            for y in (-1, 0, 1):
                for x in (-1, 0, 1):
                    painter.drawTiledPixmap(area.translated(x * area.width(), y * area.height()), self.tile)
                    painter.drawImage(area.translated(x * area.width(), y * area.height()), image)
            # 編集できる中央と区別するため、周囲を暗くする。
            shade = QColor(19, 24, 31, 110)
            left, right, top, bottom = area.left(), area.right() + 1, area.top(), area.bottom() + 1
            for rect in ((0, 0, width, top), (0, bottom, width, height - bottom), (0, top, left, bottom - top),
                         (right, top, width - right, bottom - top)):
                painter.fillRect(QRect(*rect), shade)
        else:
            painter.drawTiledPixmap(area, self.tile)
            painter.drawImage(area, image)
        painter.end()
        return result

    def decorate(self, painter):
        if not self.ready:
            return
        area, step = self.area(), self.zoom // 100
        if self.grid and step >= 4:
            painter.setPen(QColor(40, 66, 95, 65))
            for n in range(1, self.side()):
                painter.drawLines([QLine(area.left() + n * step, area.top(), area.left() + n * step, area.bottom()),
                                   QLine(area.left(), area.top() + n * step, area.right(), area.top() + n * step)])
        painter.setPen(theme.color("image_edge"))
        painter.drawRect(area.adjusted(-1, -1, 0, 0))
        if self.floating:
            block, x, y = self.floating
            self.outline(painter, (x, y, block.shape[1], block.shape[0]), "#48D9BE")
        elif self.tab.marquee:
            self.outline(painter, self.tab.marquee, "#FFAD26")
        elif self.cell and self.contains(self.cell) and not self.drag:
            self.outline(painter, (*self.cell, 1, 1), "#48D9BE")

    def outline(self, painter, rect, color):
        area, step = self.area(), self.zoom // 100
        x, y, width, height = rect
        box = QRect(area.left() + x * step, area.top() + y * step, width * step - 1, height * step - 1)
        painter.setPen(QPen(QColor("#101722"), 3))
        painter.drawRect(box)
        painter.setPen(QPen(QColor(color), 1))
        painter.drawRect(box)

    # ---- 表示の移動

    def point(self, x, y):
        area = self.area()
        return tuple(int((n - start) * 100 // self.zoom) for n, start in ((x, area.left()), (y, area.top())))

    def contains(self, point):
        return all(0 <= n < self.side() for n in point)

    def pan(self, x, y):
        self.tab.image_offset = [n + moved for n, moved in zip(self.tab.image_offset, (x, y))]

    def set_zoom(self, zoom, anchor=None):
        """anchor の位置にある画素を動かさずに、倍率を変える。"""
        if not self.ready:
            return
        area = self.area()
        center = [n / 2 for n in self.extent()]
        anchor = anchor or center
        corner = [at - (at - start) * zoom / self.zoom for at, start in zip(anchor, (area.left(), area.top()))]
        side = self.side() * zoom // 100
        self.tab.image_zoom = zoom
        self.tab.image_offset = [start + side / 2 - middle for start, middle in zip(corner, center)]
        self.zoomed.emit()
        self.update()

    def fit(self):
        if not self.ready:
            return
        side = self.side() * (3 if self.tiled else 1)
        room = min(self.extent()) - 8
        self.tab.image_zoom = max((zoom for zoom in self.zooms if side * zoom // 100 <= room), default=100)
        self.tab.image_offset = [0, 0]
        self.zoomed.emit()
        self.update()

    # ---- 編集

    def stage(self, items):
        """操作した結果を、確定せずに表示する。"""
        self.drag["items"] = items
        self.draft = self.tab.session.trial(items, self.tab.element) if items else None
        self.update()

    def press(self, x, y, modifiers):
        if not self.ready:
            return
        # 移動の通知なしに別の場所を押すことがあるため、ここでも現在の位置を覚える。
        point = self.cell = self.point(x, y)
        if self.floating:
            block, left, top = self.floating
            if left <= point[0] < left + block.shape[1] and top <= point[1] < top + block.shape[0]:
                self.drag = dict(tool="move", start=point, place=(left, top))
            else:
                self.commit_paste()
            return
        alt = modifiers & Qt.KeyboardModifier.AltModifier and self.tool not in ("rect", "ellipse")
        if self.tool == "pick" or alt:
            self.pick(x, y)
            return
        if self.tab.marquee:
            left, top, width, height = self.tab.marquee
            if left <= point[0] < left + width and top <= point[1] < top + height:
                self.drag = dict(tool="move", start=point, place=(left, top))
                return
            self.select(None)
        if self.tool == "fill":
            if self.contains(point):
                self.window_.perform([dict(op="FillPixels", element=self.tab.element, at=list(point), **self.paint())],
                                     LABELS["fill"])
            return
        if self.tool == "select":
            self.drag = dict(tool="select", start=point)
        else:
            # 他のセッションが編集中なら、描き始める前に知らせる。
            if not self.window_.begin():
                return
            self.drag = dict(tool=self.tool, start=point, last=point, mask=np.zeros((self.side(),) * 2, bool), items=[])
        self.follow(point)

    def paint(self):
        return dict(color=self.color, blend=self.blend)

    def hover(self, x, y, held):
        if not self.ready:
            return
        point = self.point(x, y)
        if point == self.cell:
            return
        self.cell = point
        self.hovered.emit(point if self.contains(point) else None)
        if held and self.drag:
            self.follow(point)
        self.update()

    def follow(self, point):
        """ドラッグ中の操作を、現在の位置に合わせる。"""
        drag, tool = self.drag, self.drag["tool"]
        x, y = point
        a, b = drag["start"]
        if tool == "move":
            if not self.floating:
                if point == drag["start"]:
                    return
                self.lift()
            self.move_paste(x - a + drag["place"][0], y - b + drag["place"][1])
            return
        if tool == "select":
            side = self.side()
            a, b, x, y = (min(max(n, 0), side - 1) for n in (a, b, x, y))
            self.select((min(a, x), min(b, y), abs(x - a) + 1, abs(y - b) + 1))
            return
        element = self.tab.element
        if tool in ("pen", "erase"):
            drag["mask"] |= line(drag["mask"].shape, drag["last"], point, self.size_px)
            drag["last"] = point
            if tool == "erase":
                self.stage([dict(op="ErasePixels", element=element, rect=rect) for rect in runs(drag["mask"])])
            else:
                found = np.argwhere(drag["mask"])[:, ::-1].tolist()
                self.stage([dict(op="SetPixels", element=element, pixels=[[*at, self.color] for at in found], blend=self.blend)]
                           if found else [])
            return
        modifiers = QApplication.keyboardModifiers()
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            x, y = self.straight(tool, a, b, x, y)
        if tool == "line":
            self.stage([dict(op="DrawLine", element=element, **{"from": [a, b]}, to=[x, y], size=self.size_px, **self.paint())])
            return
        if modifiers & Qt.KeyboardModifier.AltModifier:
            # 押した位置を中心にする。
            a, b = 2 * a - x, 2 * b - y
        rect = [min(a, x), min(b, y), abs(x - a) + 1, abs(y - b) + 1]
        self.stage([dict(op="DrawRect" if tool == "rect" else "DrawEllipse", element=element, rect=rect, filled=self.filled,
                         size=self.size_px, **self.paint())])

    @staticmethod
    def straight(tool, a, b, x, y):
        """直線は縦・横・斜め 45 度に、図形は縦横同じ長さに揃える。"""
        dx, dy = x - a, y - b
        length = max(abs(dx), abs(dy))
        if tool == "line" and min(abs(dx), abs(dy)) < length * .41421356:
            return (x, b) if abs(dx) > abs(dy) else (a, y)
        return a + (length if dx >= 0 else -length), b + (length if dy >= 0 else -length)

    def release(self):
        drag, self.drag = self.drag, None
        if not drag or drag["tool"] in ("move", "select"):
            return
        self.draft = None
        if drag["items"]:
            self.window_.perform(drag["items"], LABELS[drag["tool"]])
        else:
            self.window_.settle()
        self.update()

    def pick(self, x, y):
        if self.ready and self.contains(point := self.point(x, y)):
            pixels = self.pixels if self.draft is None else self.draft
            self.picked.emit(hex_color(pixels[point[1], point[0]]))

    def leaveEvent(self, event):
        self.cell = None
        self.hovered.emit(None)
        self.update()

    # ---- 選択範囲

    def select(self, rect):
        self.tab.marquee = rect
        self.window_.update_actions()
        self.update()

    def select_all(self):
        self.commit_paste()
        self.select((0, 0, self.side(), self.side()))

    def block(self):
        """コピーする画素。選択範囲がなければ画像全体。"""
        if self.floating:
            return self.floating[0]
        x, y, width, height = self.tab.marquee or (0, 0, self.side(), self.side())
        return self.pixels[y:y + height, x:x + width]

    def lift(self):
        """選択範囲の画素を持ち上げ、動かせるようにする。"""
        self.origin = self.tab.marquee
        self.floating = self.block().copy(), *self.origin[:2]

    def start_paste(self, block):
        self.commit_paste()
        x, y = self.tab.marquee[:2] if self.tab.marquee else (0, 0)
        self.origin, self.floating = None, (block, x, y)
        self.move_paste(x, y)
        self.setFocus()

    def paste_items(self):
        """持ち上げた画素を置く操作。"""
        block, x, y = self.floating
        side, element = self.side(), self.tab.element
        items = [dict(op="ErasePixels", element=element, rect=list(self.origin))] if self.origin else []
        pixels = [[x + i, y + j, hex_color(color)] for j, row in enumerate(block) if 0 <= y + j < side
                  for i, color in enumerate(row) if 0 <= x + i < side]
        if pixels:
            items.append(dict(op="SetPixels", element=element, pixels=pixels, blend=self.blend))
        return items

    def move_paste(self, x, y):
        self.floating = self.floating[0], x, y
        items = self.paste_items()
        self.draft = self.tab.session.trial(items, self.tab.element) if items else None
        self.window_.update_actions()
        self.update()

    def commit_paste(self):
        """位置を確定する。位置決めの途中でなければ何もしない。"""
        if not self.floating:
            return
        items, (block, x, y) = self.paste_items(), self.floating
        label = "移動" if self.origin else "貼り付け"
        self.cancel()
        side = self.side()
        left, top = max(x, 0), max(y, 0)
        right, bottom = min(x + block.shape[1], side), min(y + block.shape[0], side)
        self.select((left, top, right - left, bottom - top) if left < right and top < bottom else None)
        if items:
            self.window_.perform(items, label)

    def clear(self, label="消去"):
        """選択範囲を透明にする。位置決めの途中なら、動かしている画素を捨てる。"""
        rect = self.origin if self.floating else self.tab.marquee
        self.cancel()
        if rect:
            self.window_.perform([dict(op="ErasePixels", element=self.tab.element, rect=list(rect))], label)

    def transform(self, label, axis=None, degrees=0):
        """左右・上下の反転か、時計回りの回転。"""
        if self.floating:
            block, x, y = self.floating
            block = np.flip(block, 1 if axis == "X" else 0) if axis else np.rot90(block, -(degrees // 90))
            self.floating = block.copy(), x, y
            self.move_paste(x, y)
            return
        rect = self.tab.marquee
        item = dict(op="FlipPixels", axis=axis) if axis else dict(op="RotatePixels", degrees=degrees)
        item |= dict(element=self.tab.element) | (dict(rect=list(rect)) if rect else {})
        if self.window_.perform([item], label) and rect and degrees % 180:
            x, y, width, height = rect
            self.select((x, y, min(height, self.side() - x), min(width, self.side() - y)))

    def cancel(self):
        """確定前の操作を取り消す。取り消すものがあれば True。"""
        active = bool(self.drag or self.floating)
        drawing = self.drag and self.drag["tool"] not in ("move", "select")
        self.drag = self.floating = self.origin = self.draft = None
        if drawing:
            self.window_.settle()
        self.update()
        return active

    def keyPressEvent(self, event):
        moves = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if not self.ready:
            super().keyPressEvent(event)
        elif event.key() in moves and (self.floating or self.tab.marquee):
            if not self.floating:
                self.lift()
            step = 8 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            x, y = moves[event.key()]
            self.move_paste(self.floating[1] + x * step, self.floating[2] + y * step)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.floating:
            self.commit_paste()
        elif event.key() == Qt.Key.Key_Escape:
            if not self.cancel():
                self.select(None)
        else:
            super().keyPressEvent(event)
