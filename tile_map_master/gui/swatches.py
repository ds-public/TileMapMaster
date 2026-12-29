"""色の編集欄と、色見本の一覧。"""

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QLabel, QLineEdit, QSlider, QToolTip, QWidget

from ..core.colors import canonical, hex_color, rgba
from ..core.problem import Problem
from . import theme
from .tips import live
from .widgets import Number, checker, quiet


def paint_color(painter, rect, color, tile):
    """透明度が分かるよう、市松模様の上に塗る。"""
    painter.drawTiledPixmap(rect, tile)
    painter.fillRect(rect, QColor(*rgba(color).tolist()))


class Sample(QWidget):
    """選択中の色の見本。"""

    def __init__(self):
        super().__init__()
        self.color = "#FFFFFFFF"
        self.tile = checker(6)
        self.setFixedSize(44, 26)

    def paintEvent(self, event):
        painter = QPainter(self)
        paint_color(painter, self.rect(), self.color, self.tile)
        painter.setPen(theme.color("swatch_edge"))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class ColorEditor(QWidget):
    """HEX と、RGBA・HSV の各成分で 1 色を編集する。"""

    changed = Signal(str)

    def __init__(self, color="#FFFFFFFF"):
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(2)
        self.sample = Sample()
        self.hex = QLineEdit()
        self.hex.setToolTip("#AARRGGBB または #RRGGBB")
        self.hex.editingFinished.connect(self.type_hex)
        grid.addWidget(self.sample, 0, 0, 1, 2)
        grid.addWidget(self.hex, 0, 2, 1, 2)
        self.boxes = []
        for number, name in enumerate("RGBAHSV"):
            high = 359 if name == "H" else 255
            slider, box = QSlider(Qt.Orientation.Horizontal, maximum=high), Number(0, high)
            box.setFixedSize(46, 26)
            slider.valueChanged.connect(lambda value, number=number: self.type_part(number, value))
            box.valueChanged.connect(lambda value, number=number: self.type_part(number, round(value)))
            grid.addWidget(QLabel(name), number + 1, 0)
            grid.addWidget(slider, number + 1, 1, 1, 2)
            grid.addWidget(box, number + 1, 3)
            self.boxes.append((slider, box))
        grid.setColumnStretch(1, 1)
        self.parts = [0] * 7
        self.show_color(color)

    @property
    def color(self):
        return self.sample.color

    def show_color(self, color, keep_hsv=False):
        """色を表示する。通知は出さない。"""
        color = canonical(color)
        values = rgba(color).tolist()
        self.parts[:4] = values
        if not keep_hsv:
            hue, saturation, value, _ = QColor(*values).getHsv()
            # 無彩色では色相が、黒では彩度も決まらないため、以前の値を残す。
            if value:
                self.parts[5] = saturation
                if hue >= 0:
                    self.parts[4] = hue
            self.parts[6] = value
        self.sample.color = color
        self.sample.update()
        self.hex.setText(color)
        for part, widgets in zip(self.parts, self.boxes):
            for widget in widgets:
                with quiet(widget):
                    widget.setValue(part)

    def type_hex(self):
        try:
            color = canonical(self.hex.text().strip())
        except Problem as exc:
            self.hex.setText(self.color)
            QToolTip.showText(self.hex.mapToGlobal(self.hex.rect().bottomLeft()), exc.message, self.hex)
            return
        if color != self.color:
            self.show_color(color)
            self.changed.emit(color)

    def type_part(self, number, value):
        self.parts[number] = value
        if number < 4:
            color = hex_color(self.parts[:4])
        else:
            hue, saturation, brightness = self.parts[4:]
            color = hex_color(QColor.fromHsv(hue, saturation, brightness, self.parts[3]).getRgb())
        self.show_color(color, number >= 4)
        self.changed.emit(color)


class Swatches(QWidget):
    """色見本。クリックで選ぶ。entries は (色, 説明) の一覧。"""

    chosen = Signal(int)
    SIDE = 22
    LIMIT = 256

    def __init__(self):
        super().__init__()
        self.entries = []
        self.current = None
        self.tile = checker(5)
        self.setMouseTracking(True)
        live(self)
        self.setFixedHeight(self.SIDE)

    def show_colors(self, entries, current=None):
        """current は、印を付ける色の番号。"""
        self.entries = entries[:self.LIMIT]
        self.current = current
        self.arrange()
        self.update()

    def columns(self):
        return max(self.width() // self.SIDE, 1)

    def arrange(self):
        height = max(-(-len(self.entries) // self.columns()), 1) * self.SIDE
        if height != self.height():
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        self.arrange()

    def box(self, number):
        y, x = divmod(number, self.columns())
        return QRect(x * self.SIDE, y * self.SIDE, self.SIDE - 2, self.SIDE - 2)

    def number(self, position):
        x, y = int(position.x()) // self.SIDE, int(position.y()) // self.SIDE
        number = y * self.columns() + x
        return number if 0 <= x < self.columns() and 0 <= number < len(self.entries) else None

    def paintEvent(self, event):
        painter = QPainter(self)
        for number, (color, _) in enumerate(self.entries):
            rect = self.box(number)
            paint_color(painter, rect, color, self.tile)
            chosen = number == self.current
            painter.setPen(QPen(theme.color("chosen" if chosen else "handle"), 3 if chosen else 1))
            painter.drawRect(rect.adjusted(0, 0, -1, -1))

    def mousePressEvent(self, event):
        number = self.number(event.position())
        if number is not None and event.button() == Qt.MouseButton.LeftButton:
            self.chosen.emit(number)

    def mouseMoveEvent(self, event):
        number = self.number(event.position())
        tip = "" if number is None else "  ".join(filter(None, self.entries[number]))
        if tip != self.toolTip():
            self.setToolTip(tip)
