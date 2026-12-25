"""レイヤーの一覧と、選択レイヤーの設定。"""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QToolTip, QWidget)

from .widgets import Number, quiet

ROW = 30
RADIO, EYE, NAME = 20, 46, 64
MODES = (("Static", "静止"), ("Auto", "自動移動"), ("Follow", "操作追従"))
REPEATS = ((None, "既定"), (True, "する"), (False, "しない"))
FIXED = "基準レイヤーのため固定値を使用中。通常の設定は保存されています"


class LayerList(QWidget):
    """最大 8 行なので、スクロールせずに全行を描く。最上段が最奥。"""

    selected = Signal(int)
    based = Signal(int)
    toggled = Signal(int)
    moved = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.rows = []
        self.current = self.base = 0
        self.hidden = set()
        # 並べ替え中の、押した行・押した位置・挿入する位置。
        self.pressed = self.target = None

    def show_layers(self, data, current, hidden):
        self.rows = [(layer.definition.get("displayName", "") or f"レイヤー {number}",
                      f"{layer.definition['width']}×{layer.definition['height']}") for number, layer in data.layers.items()]
        self.base = data.definition["baseLayer"]["number"]
        self.current, self.hidden = current, hidden
        self.pressed = self.target = None
        self.updateGeometry()
        self.update()

    def sizeHint(self):
        return QSize(220, ROW * max(len(self.rows), 1))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#101722"))
        for number, (name, size) in enumerate(self.rows):
            top = number * ROW
            if number == self.current:
                painter.fillRect(0, top, self.width(), ROW, QColor("#176A66"))
            middle = top + ROW / 2
            painter.setPen(QPen(QColor("#9FB4C8"), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(RADIO, middle), 6, 6)
            if number == self.base:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#FFCE65"))
                painter.drawEllipse(QPointF(RADIO, middle), 3.5, 3.5)
            shown = number not in self.hidden
            painter.setPen(QPen(QColor("#E4EAF2" if shown else "#5D6B7D"), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(EYE - 8, middle - 4.5, 16, 9))
            if shown:
                painter.setBrush(QColor("#E4EAF2"))
                painter.drawEllipse(QPointF(EYE, middle), 2, 2)
            else:
                painter.drawLine(QPointF(EYE - 7, middle + 6), QPointF(EYE + 7, middle - 6))
            metrics = painter.fontMetrics()
            extent = metrics.horizontalAdvance(size)
            painter.drawText(QRectF(self.width() - extent - 8, top, extent + 4, ROW), Qt.AlignmentFlag.AlignVCenter, size)
            space = self.width() - NAME - extent - 18
            painter.drawText(QRectF(NAME, top, space, ROW), Qt.AlignmentFlag.AlignVCenter,
                             metrics.elidedText(f"{number}  {name}", Qt.TextElideMode.ElideRight, int(space)))
        if self.target is not None:
            painter.setPen(QPen(QColor("#FFCE65"), 3))
            y = min(max(self.target * ROW, 1), self.height() - 1)
            painter.drawLine(0, y, self.width(), y)

    def row(self, event):
        number = int(event.position().y()) // ROW
        return number if 0 <= number < len(self.rows) else None

    def mousePressEvent(self, event):
        number = self.row(event)
        if number is None or event.button() != Qt.MouseButton.LeftButton:
            return
        x = event.position().x()
        if x < (RADIO + EYE) / 2:
            if number != self.base:
                self.based.emit(number)
        elif x < NAME - 6:
            self.toggled.emit(number)
        else:
            if number != self.current:
                self.selected.emit(number)
            self.pressed = number, event.position().y()

    def mouseMoveEvent(self, event):
        if not self.pressed:
            number = self.row(event)
            x = event.position().x()
            tip = "" if number is None else "基準レイヤーにする" if x < (RADIO + EYE) / 2 \
                else "表示を切り替える" if x < NAME - 6 else f"{self.rows[number][0]}（ドラッグで並べ替え）"
            if tip != self.toolTip():
                QToolTip.hideText()
                self.setToolTip(tip)
            return
        number, start = self.pressed
        y = event.position().y()
        if self.target is None and abs(y - start) < 6:
            return
        self.target = min(max(round(y / ROW), 0), len(self.rows))
        self.update()

    def mouseReleaseEvent(self, event):
        pressed, target = self.pressed, self.target
        self.pressed = self.target = None
        self.update()
        if pressed and target is not None:
            number = pressed[0]
            # 挿入位置は移動前の並びで数えているので、下へ動かすときは 1 つ詰める。
            to = target - (target > number)
            if to != number:
                self.moved.emit(number, to)

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        if event.key() == Qt.Key.Key_Escape and self.pressed:
            self.pressed = self.target = None
            self.update()
        elif step and 0 <= self.current + step < len(self.rows):
            self.selected.emit(self.current + step)
        else:
            super().keyPressEvent(event)


class LayerSettings(QWidget):
    """変更するたびに SetLayer を 1 件送る。"""

    changed = Signal(dict)

    def __init__(self):
        super().__init__()
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.form = form
        self.name = QLineEdit()
        self.name.editingFinished.connect(self.rename)
        form.addRow("名称", self.name)
        self.pivot = self.pair("ピボット", "pivot", 0, 1, 6, 0.5)
        self.mode = QComboBox()
        for value, text in MODES:
            self.mode.addItem(text, value)
        self.mode.activated.connect(lambda: self.send(mode=self.mode.currentData()))
        form.addRow("スクロール", self.mode)
        self.offset = self.pair("オフセット px", "offset", -65536, 65536, 0)
        self.velocity = self.pair("速度 px/秒", "velocity", -65536, 65536, 4)
        self.factor = self.pair("係数", "factor", 0, 16, 4, 0.25)
        self.repeat = []
        line = QHBoxLayout()
        for axis in "xy":
            combo = QComboBox()
            for value, text in REPEATS:
                combo.addItem(text, value)
            combo.setToolTip("既定では、自動移動で速度が 0 でない場合だけ繰り返します")
            combo.activated.connect(lambda _, axis=axis, combo=combo: self.send(repeat={axis: combo.currentData()}))
            self.repeat.append(combo)
            line.addWidget(QLabel(axis.upper()))
            line.addWidget(combo, 1)
        form.addRow("繰り返し", line)
        self.note = QLabel(FIXED, objectName="warning", wordWrap=True)
        form.addRow(self.note)

    def pair(self, label, key, low, high, decimals, step=1):
        boxes = [Number(low, high, decimals, step) for _ in range(2)]
        line = QHBoxLayout()
        for axis, box in zip("XY", boxes):
            box.valueChanged.connect(lambda _, key=key, boxes=boxes: self.send(
                **{key: {axis: box.number() for axis, box in zip("xy", boxes)}}))
            line.addWidget(QLabel(axis))
            line.addWidget(box, 1)
        self.form.addRow(label, line)
        return boxes

    def rename(self):
        if self.name.text() != self.before:
            self.send(displayName=self.name.text())

    def send(self, **items):
        self.changed.emit(items)

    def show_layer(self, layer, is_base):
        definition = layer.definition
        scroll = definition["scroll"]
        self.before = definition.get("displayName", "")
        self.name.setText(self.before)
        self.name.setPlaceholderText("名称なし")
        for key, boxes in (("pivot", self.pivot), ("offset", self.offset), ("velocity", self.velocity), ("factor", self.factor)):
            for axis, box in zip("xy", boxes):
                with quiet(box):
                    box.setValue(float((definition if key == "pivot" else scroll)[key][axis]))
        mode = scroll["mode"]
        self.mode.setCurrentIndex([value for value, _ in MODES].index(mode))
        for axis, combo in zip("xy", self.repeat):
            combo.setCurrentIndex([value for value, _ in REPEATS].index(scroll.get("repeat", {}).get(axis)))
        for items, active, reason in (
                ([self.mode, *self.offset, *self.repeat], True, ""),
                (self.velocity, mode == "Auto", "自動移動のときに使います"),
                (self.factor, mode == "Follow", "操作追従のときに使います")):
            for item in items:
                item.setEnabled(active and not is_base)
                if isinstance(item, Number):
                    item.setToolTip(FIXED if is_base else "上下キーで増減できます" if active else reason)
        self.note.setVisible(is_base)
