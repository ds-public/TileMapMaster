"""PNG の取り込みと減色のダイアログ。実行前に、結果の見た目と色数を示す。"""

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget)

from ..application import importing
from ..core.images import colors
from ..core.painting import DITHERINGS
from ..core.problem import Problem, Problems
from . import theme
from .tips import Dialog
from .widgets import Number, checker, identity, named, picture

MODES = dict(error="そのまま（寸法が同じ場合だけ）", pad="透明の余白を加える", crop="はみ出す部分を切り落とす",
             resize="拡大縮小する（最近傍法）")
PARTS = {"left": "左", "center": "中央", "right": "右", "top": "上", "bottom": "下"}
DITHER_NAMES = dict(zip(DITHERINGS, ("なし", "Bayer 2×2", "Bayer 4×4", "Bayer 8×8", "Floyd–Steinberg")))


def explain(exc, size):
    """CLI の引数で説明された問題を、この画面での直し方で説明する。"""
    item = exc.items[0] if isinstance(exc, Problems) else exc
    value = item.place.get("value")
    if item.code == "INVALID_IMAGE" and isinstance(value, dict) and "width" in value:
        return f"画像は {value['width']}×{value['height']} px です。チップ寸法の {size}×{size} px に合わせる方法を選んでください。"
    if item.code == "COLOR_LIMIT_EXCEEDED" and "減色できます" in item.message:
        return f"{value['count']} 色を使っています。上限は {value['limit']} 色です。減色してから取り込んでください。"
    return item.message


class PixelView(QWidget):
    def __init__(self, title):
        super().__init__()
        self.title = title
        self.pixels = None
        self.tile = checker(8)
        self.setFixedSize(200, 224)

    def show_pixels(self, pixels):
        self.pixels = pixels
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        area = QRect(0, 24, 200, 200)
        painter.fillRect(area, theme.color("field"))
        painter.setPen(theme.color("message"))
        text = self.title
        if self.pixels is not None:
            height, width = self.pixels.shape[:2]
            text += f"  {width}×{height} px  {len(colors(self.pixels))} 色"
            # 大きい画像は縮め、小さい画像は整数倍に拡大する。
            scale = min(area.width() / width, area.height() / height)
            scale = int(scale) if scale >= 1 else scale
            box = QRect(0, 0, max(round(width * scale), 1), max(round(height * scale), 1))
            box.moveCenter(area.center())
            painter.drawTiledPixmap(box, self.tile)
            painter.drawImage(box, picture(self.pixels))
        painter.drawText(QRect(0, 0, 200, 22), Qt.AlignmentFlag.AlignVCenter, text)


class Conversion(Dialog):
    """左に条件、右に変換前と変換後を並べる。派生先は change で結果を作る操作を返す。"""

    def __init__(self, parent, title, session, path, accept):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.session, self.path = session, path
        layout = QVBoxLayout(self)
        body = QHBoxLayout()
        layout.addLayout(body)
        self.form = QFormLayout()
        body.addLayout(self.form, 1)
        self.before, self.after = PixelView("変換前"), PixelView("変換後")
        body.addWidget(self.before)
        body.addWidget(self.after)
        self.note = QLabel(objectName="warning", wordWrap=True)
        self.note.setMinimumHeight(40)
        layout.addWidget(self.note)
        buttons = QDialogButtonBox()
        self.accept_button = buttons.addButton(accept, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("キャンセル", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.limit = Number(1, 256)
        self.limit.setValue(session.data.definition["maxColors"])
        self.dithering = QComboBox()
        for value, text in DITHER_NAMES.items():
            self.dithering.addItem(text, value)

    def watch(self, *widgets):
        for widget in widgets:
            signal = {QComboBox: "currentIndexChanged", QCheckBox: "toggled", Number: "valueChanged",
                      QLineEdit: "textChanged"}[type(widget)]
            getattr(widget, signal).connect(self.preview)

    def preview(self):
        """結果を表示する。実行できなければ理由を示し、実行のボタンを無効にする。"""
        pixels = None
        try:
            pixels = self.session.trial(self.change(), self.path)
            text = ""
        except (Problem, Problems) as exc:
            text = explain(exc, self.session.data.definition["chipSize"])
        self.after.show_pixels(pixels)
        self.note.setText(text)
        self.accept_button.setEnabled(not text)

    def change(self):
        raise NotImplementedError


class ImportDialog(Conversion):
    """raw は PNG のバイト列。path は取り込み先の初期値。"""

    def __init__(self, parent, session, path, raw, source):
        super().__init__(parent, "PNG の取り込み", session, path, "取り込む")
        self.raw = raw
        self.before.show_pixels(source)
        size = session.data.definition["chipSize"]
        self.owner, element = path.split("/")
        self.target = QLineEdit(element)
        self.target.setToolTip("既存の要素画像を指定すると、その内容を置き換えます")
        self.form.addRow(f"取り込み先  {self.owner} /", self.target)
        self.mode = QComboBox()
        for value, text in MODES.items():
            self.mode.addItem(text, value)
        self.align = QComboBox()
        for value in importing.ALIGNS:
            across, down = (value.split("-") * 2)[:2]
            self.align.addItem(PARTS[across] if across == down else f"{PARTS[across]}・{PARTS[down]}", value)
        self.align.setCurrentIndex(importing.ALIGNS.index("center"))
        self.reduce = QCheckBox("減色する")
        self.form.addRow("寸法の合わせ方", self.mode)
        self.form.addRow("基準位置", self.align)
        self.form.addRow(self.reduce)
        self.form.addRow("色数", self.limit)
        self.form.addRow("ディザリング", self.dithering)
        self.mode.setEnabled(source.shape[:2] != (size, size))
        self.watch(self.target, self.mode, self.align, self.reduce, self.limit, self.dithering)
        self.preview()

    def change(self):
        self.path = f"{self.owner}/{self.target.text()}"
        return importing.import_image(
            self.raw, self.path, self.mode.currentData(), self.align.currentData(),
            self.limit.number() if self.reduce.isChecked() else None, self.dithering.currentData())

    def preview(self):
        self.align.setEnabled(self.mode.isEnabled() and self.mode.currentData() in ("pad", "crop"))
        self.limit.setEnabled(self.reduce.isChecked())
        self.dithering.setEnabled(self.reduce.isChecked())
        super().preview()
        owner = self.session.data.chips.get(self.owner)
        if not self.note.text() and owner and self.target.text() in owner.elements:
            self.note.setText(f"要素画像 {self.path} の内容を置き換えます。取り込んだ後でも元に戻せます。")


class ReduceDialog(Conversion):
    """path は見本にする要素画像。others は、同じチップ画像が所有する全要素画像。"""

    def __init__(self, parent, session, path, others, palette):
        super().__init__(parent, "減色", session, path, "減色する")
        self.others = others
        owner, element = path.split("/")
        self.before.show_pixels(session.data.chips[owner].elements[element])
        self.target = QComboBox()
        self.target.addItem(f"編集中の画像（{path}）", False)
        if others and others != [path]:
            self.target.addItem(f"このチップ画像が所有する全画像（{len(others)} 枚）", True)
        self.source = QComboBox()
        self.source.addItem("画像から色を選ぶ", None)
        for name, item in sorted(session.data.palettes.items()):
            self.source.addItem(f"パレット {named(name, item)}（{len(item['colors'])} 色）", name)
            self.source.setItemData(self.source.count() - 1, identity(name, item), Qt.ItemDataRole.ToolTipRole)
        self.source.setCurrentIndex(max(self.source.findData(palette), 0))
        self.form.addRow("対象", self.target)
        self.form.addRow("減色後の色", self.source)
        self.form.addRow("色数の上限", self.limit)
        self.form.addRow("ディザリング", self.dithering)
        self.watch(self.target, self.source, self.limit, self.dithering)
        self.preview()

    def items(self):
        item = dict(op="ReduceColors", elements=self.others if self.target.currentData() else [self.path],
                    maxColors=self.limit.number(), dithering=self.dithering.currentData())
        return [item | (dict(palette=self.source.currentData()) if self.source.currentData() else {})]

    def change(self):
        return self.items()
