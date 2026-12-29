"""属性とチップ画像の一覧、選択した属性の設定。"""

from math import hypot
import re

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QListView, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget)

from . import theme
from .widgets import Memo, fill_box, icon, identity, named, quiet

ICON = 32
SHAPES = (("None", "なし"), ("Rectangle", "矩形"), ("Polygon", "多角形"))


class Entries(QAbstractListModel):
    """(ID, 表示する文字, TIPS) の一覧。アイコンは表示するときに作る。"""

    def __init__(self, draw):
        super().__init__()
        self.draw = draw
        self.entries = []
        self.icons = {}
        self.height = ICON + 8

    def show(self, entries, key):
        """key が変わったときだけ、アイコンを作り直す。"""
        if key is not getattr(self, "key", None):
            self.icons.clear()
            self.key = key
        if entries != self.entries:
            self.beginResetModel()
            self.entries = entries
            self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        name, title, tip = self.entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return title
        if role == Qt.ItemDataRole.SizeHintRole:
            # 行数の違う項目があっても、欠けない高さにする。
            return QSize(120, self.height)
        if role == Qt.ItemDataRole.ToolTipRole:
            return tip
        if role == Qt.ItemDataRole.DecorationRole and name is not None:
            if name not in self.icons:
                self.icons[name] = icon(self.draw(name), ICON)
            return self.icons[name]
        return None


class Catalog(QWidget):
    """検索欄の付いた一覧。"""

    chosen = Signal(object)
    opened = Signal(object)

    def __init__(self, draw, blank=None):
        super().__init__()
        self.blank = blank
        # 表示を合わせている間は、選択の変化を利用者の操作とみなさない。
        self.silent = False
        self.current = None
        self.items, self.key = [], None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        self.search = QLineEdit(placeholderText="名前、ID、説明を検索", clearButtonEnabled=True)
        self.search.textChanged.connect(self.populate)
        layout.addWidget(self.search)
        self.model = Entries(draw)
        self.view = QListView(uniformItemSizes=True, iconSize=QSize(ICON, ICON),
                              verticalScrollMode=QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.setModel(self.model)
        self.view.selectionModel().currentChanged.connect(self.choose)
        self.view.doubleClicked.connect(lambda index: self.opened.emit(self.model.entries[index.row()][0]))
        layout.addWidget(self.view, 1)

    def show_items(self, items, key, current):
        """items は ID から定義への辞書。名前で示し、ID と説明は TIPS に出す。"""
        self.show_entries([(name, named(name, item), identity(name, item)) for name, item in sorted(items.items())],
                          key, current, [f"{name} {item.get('name', '')} {item.get('memo', '')}" for name, item in sorted(items.items())])

    def show_entries(self, entries, key, current, words=None):
        """entries は (ID, 表示する文字, TIPS)。words は検索の対象。"""
        self.items = list(zip(entries, words or [text for _, text, _ in entries]))
        self.key = key
        self.current = current
        self.populate()

    def populate(self):
        words = self.search.text().casefold().split()
        entries = [entry for entry, text in self.items if all(word in text.casefold() for word in words)]
        if self.blank:
            entries.insert(0, (None, self.blank, self.blank))
        current = self.current
        lines = max((text.count("\n") + 1 for _, text, _ in entries), default=1)
        self.model.height = max(ICON, lines * self.view.fontMetrics().lineSpacing()) + 8
        self.silent = True
        self.model.show(entries, self.key)
        self.mark(current)

    def mark(self, name):
        """選択を表示する。通知は出さない。"""
        self.current = name
        place = next((i for i, (item, *_) in enumerate(self.model.entries) if item == name), None)
        self.silent = True
        self.view.setCurrentIndex(QModelIndex() if place is None else self.model.index(place))
        self.silent = False
        self.view.viewport().update()

    def choose(self, index):
        if index.isValid() and not self.silent:
            self.current = self.model.entries[index.row()][0]
            self.chosen.emit(self.current)


class ShapeView(QWidget):
    """チップの上でコリジョンの形状を編集する。座標は画素境界に揃える。"""

    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(140)
        self.pixels = None
        self.collision = {"shape": "None"}
        self.size_ = 8
        self.grabbed = None
        self.setToolTip("頂点をドラッグして変形します。多角形では、辺のダブルクリックで頂点を追加し、頂点の右クリックで削除します")

    def show_shape(self, pixels, collision, size):
        self.pixels, self.collision, self.size_ = icon(pixels, 160), collision, size
        self.grabbed = None
        self.update()

    def area(self):
        side = min(self.width(), self.height()) // self.size_ * self.size_ - self.size_
        return QRectF((self.width() - side) // 2, (self.height() - side) // 2, side, side)

    def points(self):
        shape = self.collision
        if shape["shape"] == "Rectangle":
            x, y, w, h = (shape[key] for key in ("x", "y", "width", "height"))
            return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
        return [list(point) for point in shape.get("points", [])]

    def place(self, point):
        area = self.area()
        scale = area.width() / self.size_
        return QPointF(area.left() + point[0] * scale, area.top() + point[1] * scale)

    def nearest(self, position):
        """押した位置から 9 px 以内にある、最も近い頂点の番号。"""
        found = [(hypot(*(self.place(point) - position).toTuple()), number) for number, point in enumerate(self.points())]
        return min((item for item in found if item[0] < 9), default=(0, None))[1]

    def snapped(self, position):
        area = self.area()
        scale = area.width() / self.size_
        return [min(max(round(value / scale), 0), self.size_) for value in (position - area.topLeft()).toTuple()]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color("field"))
        area = self.area()
        painter.fillRect(area, Qt.GlobalColor.black)
        if self.pixels:
            painter.drawPixmap(area, self.pixels.pixmap(160, 160), QRectF(self.pixels.pixmap(160, 160).rect()))
        scale = area.width() / self.size_
        painter.setPen(QColor(120, 190, 210, 60))
        for n in range(self.size_ + 1):
            painter.drawLine(area.topLeft() + QPointF(n * scale, 0), area.bottomLeft() + QPointF(n * scale, 0))
            painter.drawLine(area.topLeft() + QPointF(0, n * scale), area.topRight() + QPointF(0, n * scale))
        points = [self.place(point) for point in self.points()]
        if points:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor("#FF5C7A"), 2))
            painter.setBrush(QColor(255, 92, 122, 90))
            painter.drawPolygon(QPolygonF(points))
            painter.setBrush(QColor("#FFFFFF"))
            for point in points:
                painter.drawEllipse(point, 4, 4)

    def mousePressEvent(self, event):
        number = self.nearest(event.position())
        if number is None:
            return
        points = self.points()
        if event.button() == Qt.MouseButton.LeftButton:
            self.grabbed, self.start = number, self.collision
        elif self.collision["shape"] == "Polygon" and len(points) > 3:
            del points[number]
            self.changed.emit(dict(shape="Polygon", points=points))

    def mouseMoveEvent(self, event):
        if self.grabbed is None:
            return
        x, y = self.snapped(event.position())
        points = self.points()
        if self.collision["shape"] == "Polygon":
            points[self.grabbed] = [x, y]
            self.collision = dict(shape="Polygon", points=points)
        else:
            # 向かい合う角を固定する。
            a, b = points[(self.grabbed + 2) % 4]
            if x != a and y != b:
                self.grabbed = {(False, False): 0, (True, False): 1, (True, True): 2, (False, True): 3}[x > a, y > b]
                self.collision = dict(shape="Rectangle", x=min(a, x), y=min(b, y), width=abs(a - x), height=abs(b - y))
        self.update()

    def mouseReleaseEvent(self, event):
        if self.grabbed is not None:
            self.grabbed = None
            if self.collision != self.start:
                self.changed.emit(self.collision)

    def mouseDoubleClickEvent(self, event):
        if self.collision["shape"] != "Polygon" or self.nearest(event.position()) is not None:
            return
        points = self.points()
        if len(points) == 8:
            return
        target = self.snapped(event.position())

        def distance(number):
            a, b = (QPointF(*points[n % len(points)]) for n in (number, number + 1))
            side, offset = b - a, QPointF(*target) - a
            along = min(max(QPointF.dotProduct(side, offset) / QPointF.dotProduct(side, side), 0), 1)
            return hypot(*(offset - side * along).toTuple())
        points.insert(min(range(len(points)), key=distance) + 1, target)
        self.changed.emit(dict(shape="Polygon", points=points))


class AttributeSettings(QWidget):
    """変更するたびに SetAttribute を 1 件送る。"""

    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.name = QLineEdit()
        self.name.editingFinished.connect(self.rename)
        form.addRow("名前", self.name)
        self.memo = Memo()
        self.memo.editingFinished.connect(self.describe)
        form.addRow("説明", self.memo)
        self.image = QComboBox()
        self.image.activated.connect(lambda: self.send(chipImage=self.image.currentData()))
        form.addRow("チップ画像", self.image)
        self.shape = QComboBox()
        for value, text in SHAPES:
            self.shape.addItem(text, value)
        self.shape.activated.connect(self.change_shape)
        form.addRow("コリジョン", self.shape)
        self.view = ShapeView()
        self.view.changed.connect(lambda collision: self.send(collision=collision))
        form.addRow(self.view)
        self.numbers = QLineEdit()
        self.numbers.editingFinished.connect(self.type_numbers)
        form.addRow("座標", self.numbers)
        self.strings = QListWidget()
        self.strings.setFixedHeight(96)
        # 一覧を作り直すので、入力欄の処理が終わってから送る。
        self.strings.itemChanged.connect(self.send_strings, Qt.ConnectionType.QueuedConnection)
        form.addRow("文字列", self.strings)
        buttons = QHBoxLayout()
        for text, run in (("追加", self.add), ("削除", self.remove), ("上へ", lambda: self.shift(-1)), ("下へ", lambda: self.shift(1))):
            button = QPushButton(text)
            button.clicked.connect(run)
            buttons.addWidget(button)
        form.addRow(buttons)

    def send(self, **items):
        self.changed.emit(items)

    def rename(self):
        if self.name.text() != self.definition.get("name", ""):
            self.send(name=self.name.text())

    def describe(self):
        if self.memo.text() != self.definition.get("memo", ""):
            self.send(memo=self.memo.text())

    def show_attribute(self, name, definition, chips, pixels, size):
        self.definition, self.size_ = definition, size
        self.name.setText(definition.get("name", ""))
        self.name.setPlaceholderText(name)
        self.name.setToolTip(identity(name, definition))
        self.memo.setText(definition.get("memo", ""))
        self.image.clear()
        fill_box(self.image, {key: chip.definition for key, chip in chips.items()})
        used = definition["chipImage"]
        self.image.setCurrentIndex(self.image.findData(used))
        self.image.setToolTip(identity(used, chips[used].definition))
        collision = definition.get("collision", {"shape": "None"})
        self.shape.setCurrentIndex([value for value, _ in SHAPES].index(collision["shape"]))
        self.view.show_shape(pixels, collision, size)
        keys = ("x", "y", "width", "height")
        self.numbers.setEnabled(collision["shape"] != "None")
        self.before = {"None": "", "Rectangle": " ".join(str(collision.get(key, "")) for key in keys),
                       "Polygon": "  ".join(f"{x},{y}" for x, y in collision.get("points", []))}[collision["shape"]]
        self.numbers.setText(self.before)
        self.numbers.setToolTip({"None": "", "Rectangle": "X Y 幅 高さ", "Polygon": "X,Y を空白で区切る。3～8 点"}[collision["shape"]])
        strings = definition.get("strings", [])
        place = self.strings.currentRow()
        with quiet(self.strings):
            self.strings.clear()
            for text in strings:
                item = QListWidgetItem(text)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                self.strings.addItem(item)
            self.strings.setCurrentRow(min(place, len(strings) - 1))

    def change_shape(self):
        size = self.size_
        shape = self.shape.currentData()
        self.send(collision={
            "None": dict(shape="None"), "Rectangle": dict(shape="Rectangle", x=0, y=0, width=size, height=size),
            "Polygon": dict(shape="Polygon", points=[[0, size], [size, 0], [size, size]])}[shape])

    def type_numbers(self):
        text = self.numbers.text()
        if text == self.before:
            return
        numbers = [int(word) for word in re.findall(r"-?\d+", text)]
        if self.shape.currentData() == "Rectangle":
            self.send(collision=dict(shape="Rectangle", **dict(zip(("x", "y", "width", "height"), numbers))))
        else:
            self.send(collision=dict(shape="Polygon", points=[numbers[n:n + 2] for n in range(0, len(numbers), 2)]))

    # ---- 文字列

    def values(self):
        return [self.strings.item(n).text() for n in range(self.strings.count())]

    def send_strings(self):
        self.send(strings=self.values())

    def add(self):
        values = self.values()
        place = self.strings.currentRow() + 1 if self.strings.currentRow() >= 0 else len(values)
        values.insert(place, "")
        self.send(strings=values)
        self.strings.setCurrentRow(place)

    def remove(self):
        place = self.strings.currentRow()
        if place >= 0:
            values = self.values()
            del values[place]
            self.send(strings=values)

    def shift(self, step):
        place = self.strings.currentRow()
        values = self.values()
        if place >= 0 and 0 <= place + step < len(values):
            values.insert(place + step, values.pop(place))
            self.send(strings=values)
            self.strings.setCurrentRow(place + step)
