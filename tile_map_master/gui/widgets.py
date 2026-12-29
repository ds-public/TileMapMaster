"""画面で共通に使う部品と配色。

配色と市松模様のコピー元: SpriteMaster sprite_master/gui/window.py、sprite_master/gui/canvas.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: 使わない部品の指定を除いた。
"""

from contextlib import contextmanager
from textwrap import wrap

import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit, QSizePolicy, QVBoxLayout,
    QWidget)

from ..core.rendering import packed

STYLE = """
QWidget { font-size:13px; color:#E4EAF2; background:#141922; selection-background-color:#176A66; }
QSplitter::handle { background:#3B485B; }
QScrollBar { background:#101722; }
QScrollBar:vertical { width:12px; }
QScrollBar:horizontal { height:12px; }
QScrollBar::handle { background:#52657D; border-radius:4px; min-height:18px; min-width:18px; }
QScrollBar::handle:hover { background:#48D9BE; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QScrollBar::add-page, QScrollBar::sub-page { background:transparent; }
QWidget:disabled { color:#8997A9; }
QWidget#panel, QWidget#bar, QWidget#row, QWidget#panel QLabel, QWidget#panel QCheckBox { background:#1E2733; }
QWidget#panel { border-radius:6px; }
QLabel { padding:2px; }
QLabel#title { color:#66DFCC; font-weight:600; }
QLabel#warning { color:#FFB454; }
QPushButton, QLineEdit, QPlainTextEdit, QTabBar::tab, QSpinBox, QDoubleSpinBox, QComboBox {
    background:#283548; border:1px solid #425268; border-radius:4px; padding:4px 6px; }
QCheckBox::indicator { width:11px; height:11px; border:1px solid #66798F; border-radius:3px; background:#101722; }
QCheckBox::indicator:checked { background:#48D9BE; border-color:#A8F0E3; }
QCheckBox::indicator:disabled { border-color:#3B485B; background:#1B2330; }
QPushButton:hover, QMenu::item:selected, QMenuBar::item:selected { background:#355263; }
QPushButton:checked, QTabBar::tab:selected { background:#145B59; border-color:#48D9BE; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color:#48D9BE; }
QPushButton:disabled, QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    color:#6F7D90; background:#1B2330; border-color:#2C3848; }
QListView, QListWidget { background:#101722; border:1px solid #2C3848; }
QListView::item { padding:3px; }
QListView::item:selected { background:#176A66; color:#FFFFFF; }
QToolTip { background:#283548; color:#FFCE65; border:1px solid #425268; }
"""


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


class Form(QDialog):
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
    """名前だけで示した項目の TIPS。ID と説明。1 行目に記号がないので、Qt は書式とみなさない。"""
    lines = [part for line in definition.get("memo", "").splitlines() for part in wrap(line, 48) or [""]]
    return "\n".join([f"ID: {key}", *lines[:12], *["…"] * (len(lines) > 12)])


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
