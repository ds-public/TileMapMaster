"""画面で共通に使う部品。

市松模様のコピー元: SpriteMaster sprite_master/gui/canvas.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
"""

from contextlib import contextmanager
from textwrap import wrap

import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit, QSizePolicy, QVBoxLayout,
    QWidget)

from ..core.rendering import packed
from .tips import Dialog


@contextmanager
def quiet(widget):
    """値を表示するだけで、変更の通知を出さない。"""
    before = widget.blockSignals(True)
    try:
        yield
    finally:
        widget.blockSignals(before)


class Number(QDoubleSpinBox):
    """末尾の 0 を省いて表示する数値欄。入力の途中では通知しない。"""

    def __init__(self, low, high, decimals=0, step=1):
        super().__init__()
        self.setDecimals(decimals)
        self.setRange(low, high)
        self.setSingleStep(step)
        self.setKeyboardTracking(False)
        # 狭い欄でも数字が隠れないよう、ボタンは出さない。上下キーで増減できる。
        self.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.setToolTip("上下キーで増減できます")
        self.setMinimumWidth(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def textFromValue(self, value):
        text = f"{value:.{self.decimals()}f}"
        text = text.rstrip("0").rstrip(".") if "." in text else text
        return "0" if text == "-0" else text

    def number(self):
        """整数になる値は整数で返す。"""
        value = round(self.value(), self.decimals())
        return int(value) if value == int(value) else value

    def wheelEvent(self, event):
        # 一覧をスクロールする途中で、値が変わらないようにする。
        event.ignore()


def panel(title):
    """見出しの付いた枠と、中身を入れるレイアウト。"""
    box = QWidget(objectName="panel")
    layout = QVBoxLayout(box)
    layout.setContentsMargins(8, 6, 8, 8)
    layout.addWidget(QLabel(title, objectName="title"))
    return box, layout


def icon(pixels, size):
    """チップの画素を、にじませずに拡大したアイコン。pixels は RGBA か、それを整数 1 個にまとめた配列。"""
    if pixels.ndim == 3:
        pixels = packed(pixels)
    side = pixels.shape[0]
    scale = max(size // side, 1)
    large = np.ascontiguousarray(pixels.repeat(scale, 0).repeat(scale, 1))
    image = QImage(large.data, side * scale, side * scale, side * scale * 4, QImage.Format.Format_RGBA8888)
    pixmap = QPixmap.fromImage(image.copy())
    result = QIcon(pixmap)
    # 選択中も色を変えずに表示する。
    result.addPixmap(pixmap, QIcon.Mode.Selected)
    return result


def checker(step=12):
    """透明を示す、白と青みがかった灰色の市松模様。"""
    tile = QPixmap(step * 2, step * 2)
    tile.fill(QColor("#FFFFFF"))
    painter = QPainter(tile)
    for n in (0, step):
        painter.fillRect(n, n, step, step, QColor("#BFCDE0"))
    painter.end()
    return tile


def picture(pixels):
    """RGBA の配列を、画素を複製した QImage にする。"""
    pixels = np.ascontiguousarray(pixels)
    height, width = pixels.shape[:2]
    return QImage(pixels.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


class Flow(QWidget):
    """部品を左から並べ、幅に収まらなければ折り返すツールバー。"""

    GAP = 6

    def __init__(self):
        super().__init__(objectName="bar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.items = []

    def add(self, *widgets):
        for widget in widgets:
            widget.setParent(self)
            self.items.append(widget)
        self.arrange()

    def arrange(self):
        x = y = height = 0
        for widget in self.items:
            if widget.isHidden():
                continue
            # 幅を固定した部品は、その幅で並べる。
            size = widget.sizeHint().expandedTo(widget.minimumSize()).boundedTo(widget.maximumSize())
            if x and x + size.width() > self.width():
                x, y = 0, y + height + self.GAP
            # 高さの違う部品も、同じ行の中で上端と下端が揃うようにする。
            height = max(item.sizeHint().height() for item in self.items)
            widget.setGeometry(x, y, size.width(), height)
            x += size.width() + self.GAP
        self.setFixedHeight(y + height)

    def resizeEvent(self, event):
        self.arrange()

    def showEvent(self, event):
        self.arrange()

    def minimumSizeHint(self):
        return QSize(max((item.sizeHint().width() for item in self.items), default=0), self.height())


class Form(Dialog):
    """入力欄を並べたダイアログ。"""

    def __init__(self, parent, title, rows, note="", accept="OK"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        for label, widget in rows:
            form.addRow(label, widget) if label else form.addRow(widget)
        if note:
            layout.addWidget(QLabel(note, objectName="warning", wordWrap=True))
        buttons = QDialogButtonBox()
        buttons.addButton(accept, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("キャンセル", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def named(key, definition):
    """一覧や選択欄に示す名前。付けていなければ ID を示す。"""
    return definition.get("name", "") or key


def identity(key, definition):
    """名前だけで示した項目の TIPS。ID、属性の番号、説明。"""
    lines = [part for line in definition.get("memo", "").splitlines() for part in wrap(line, 48) or [""]]
    return "\n".join([f"ID: {key}", *([f"番号: {definition['index']}"] if "index" in definition else []), *lines[:12], *["…"] * (len(lines) > 12)])


def hint(key, definition):
    """名前を示していない項目の TIPS。identity に名前を添える。"""
    return "\n".join(filter(None, (definition.get("name"), identity(key, definition))))


def fill_box(box, items, texts=None):
    """選択欄に、ID から定義への辞書を名前で並べる。値は ID。"""
    for key, definition in sorted(items.items()):
        box.addItem((texts or {}).get(key) or named(key, definition), key)
        box.setItemData(box.count() - 1, identity(key, definition), Qt.ItemDataRole.ToolTipRole)


class Memo(QPlainTextEdit):
    """説明の入力欄。離れたときに、入力の終わりを知らせる。"""

    editingFinished = Signal()

    def __init__(self, text=""):
        super().__init__(text, tabChangesFocus=True, placeholderText="省略できます")
        self.setFixedHeight(64)

    def text(self):
        return self.toPlainText()

    def setText(self, text):
        # 同じ内容なら、入力位置を動かさない。
        if text != self.toPlainText():
            self.setPlainText(text)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.editingFinished.emit()


def row(*widgets):
    """横に並べた入力欄。"""
    box = QWidget(objectName="row")
    line = QHBoxLayout(box)
    line.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        line.addWidget(widget)
    line.setAlignment(Qt.AlignmentFlag.AlignVCenter)
    return box
