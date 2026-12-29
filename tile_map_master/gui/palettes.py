"""共有パレットの一覧と編集のダイアログ。

操作の構成のコピー元: SpriteMaster sprite_master/gui/palette.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: 変更をマップの編集として適用し、色の編集欄を画像モードと共通の部品にした。
"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
    QWidget)

from ..application import importing
from ..core.problem import Problem
from .qt_dialogs import FileDialog
from .swatches import ColorEditor, Swatches
from .tips import Dialog
from .widgets import Memo, identity, named, quiet

COUNTS = (4, 16, 64, 256)
FILTER = "パレット (*.json)"
ID = Qt.ItemDataRole.UserRole


def read_file(path):
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise Problem("READ_FAILED", f"{path} を読み取れません。{exc.strerror}") from exc


class PaletteDialog(Dialog):
    """変更は 1 件ずつ、その場でマップの編集に加える。閉じた後でも元に戻せる。"""

    def __init__(self, studio, name=None):
        window = studio.window_
        super().__init__(window)
        self.studio, self.window_ = studio, window
        self.setWindowTitle("パレットの管理")
        self.name = self.place = None
        body = QHBoxLayout(self)
        left, middle, right = QVBoxLayout(), QVBoxLayout(), QVBoxLayout()
        for part, stretch in ((left, 2), (middle, 3), (right, 2)):
            body.addLayout(part, stretch)
        self.names = QListWidget()
        self.names.currentItemChanged.connect(lambda item: self.choose(item.data(ID) if item else None))
        left.addWidget(self.names, 1)
        grid = QGridLayout()
        left.addLayout(grid)
        self.buttons = {}
        for number, (name, text) in enumerate((
                ("create", "作成…"), ("extract", "使用色から作成…"), ("duplicate", "複製…"), ("rename", "ID 変更…"),
                ("load", "読み込み…"), ("write", "書き出し…"), ("delete", "削除"))):
            grid.addWidget(self.button(name, text), *divmod(number, 2))
        self.title = QLineEdit()
        self.title.setPlaceholderText("名前なし")
        self.title.editingFinished.connect(self.retitle)
        self.memo = Memo()
        self.memo.editingFinished.connect(self.describe)
        self.limit = QComboBox()
        for count in COUNTS:
            self.limit.addItem(f"{count} 色", count)
        self.limit.activated.connect(lambda: self.put("色数の上限", maxColors=self.limit.currentData()))
        for text, widget in (("名前", self.title), ("説明", self.memo), ("色数の上限", self.limit)):
            middle.addWidget(QLabel(text))
            middle.addWidget(widget)
        self.count = QLabel()
        middle.addWidget(self.count)
        self.swatches = Swatches()
        self.swatches.setMinimumWidth(16 * Swatches.SIDE)
        self.swatches.chosen.connect(self.choose_color)
        middle.addWidget(self.swatches)
        middle.addStretch(1)
        self.color_name = QLineEdit()
        self.color_name.setPlaceholderText("省略すると自動で付けます")
        self.editor = ColorEditor(studio.canvas.color)
        right.addWidget(QLabel("色名"))
        right.addWidget(self.color_name)
        right.addWidget(self.editor)
        for pair in ((("add", "色を追加"), ("replace", "選んだ色へ反映")), (("back", "前へ"), ("forward", "次へ")),
                     (("remove", "色を削除"),)):
            line = QHBoxLayout()
            right.addLayout(line)
            for name, text in pair:
                line.addWidget(self.button(name, text))
        right.addStretch(1)
        close = QPushButton("閉じる", autoDefault=False)
        close.clicked.connect(self.accept)
        right.addWidget(close)
        for key, run in (("Ctrl+Z", window.undo), ("Ctrl+Y", window.redo)):
            QShortcut(QKeySequence(key), self, activated=lambda run=run: self.run(run))
        self.reload(name or studio.palette)

    def button(self, name, text):
        button = self.buttons[name] = QPushButton(text, autoDefault=False)
        button.clicked.connect(lambda: self.run(getattr(self, name)))
        return button

    def run(self, action):
        self.window_.guard(action)
        self.reload(self.name)

    def keyPressEvent(self, event):
        # Enter は入力欄の確定に使うので、ダイアログを閉じない。
        if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            super().keyPressEvent(event)

    # ---- 表示

    @property
    def palettes(self):
        return self.studio.tab.session.data.palettes

    @property
    def colors(self):
        """編集用に複製した登録色。"""
        return [dict(entry) for entry in self.palettes[self.name]["colors"]]

    def reload(self, name):
        with quiet(self.names):
            self.names.clear()
            keys = sorted(self.palettes)
            for key in keys:
                item = QListWidgetItem(named(key, self.palettes[key]), self.names)
                item.setData(ID, key)
                item.setToolTip(identity(key, self.palettes[key]))
            self.names.setCurrentRow(keys.index(name) if name in keys else 0)
        self.name = self.names.currentItem().data(ID) if keys else None
        self.show_palette()

    def choose(self, name):
        self.name, self.place = name, None
        self.show_palette()

    def show_palette(self):
        palette = self.palettes.get(self.name)
        entries = palette["colors"] if palette else []
        if self.place is not None and self.place >= len(entries):
            self.place = None
        self.title.setText(palette.get("name", "") if palette else "")
        self.title.setToolTip(identity(self.name, palette) if palette else "")
        self.memo.setText(palette.get("memo", "") if palette else "")
        self.limit.setCurrentIndex(COUNTS.index(palette["maxColors"]) if palette else 1)
        self.count.setText(f"{len(entries)} / {palette['maxColors']} 色" if palette else "パレットがありません")
        self.swatches.show_colors([(entry["color"], entry["name"]) for entry in entries], self.place)
        for widget in (self.title, self.memo, self.limit):
            widget.setEnabled(palette is not None)
        for name in ("duplicate", "rename", "write", "delete", "add"):
            self.buttons[name].setEnabled(palette is not None)
        for name in ("replace", "remove"):
            self.buttons[name].setEnabled(self.place is not None)
        self.buttons["back"].setEnabled(bool(self.place))
        self.buttons["forward"].setEnabled(self.place is not None and self.place < len(entries) - 1)

    def choose_color(self, place):
        self.place = place
        entry = self.palettes[self.name]["colors"][place]
        self.color_name.setText(entry["name"])
        self.editor.show_color(entry["color"])
        self.show_palette()

    # ---- パレット

    def perform(self, items, label, name=None):
        """適用できれば、name を選んだ状態にする。"""
        done = self.window_.perform(items, label)
        if done and name:
            self.name, self.place = name, None
        return done

    def ask(self, title, name, *rows):
        field = QLineEdit(name)
        return field.text() if self.window_.form(title, [("ID", field), *rows]) else None

    def counts(self, least=4):
        box = QComboBox()
        for count in COUNTS:
            box.addItem(f"{count} 色", count)
        box.setCurrentIndex(next(n for n, count in enumerate(COUNTS) if count >= min(least, 256)))
        return box

    def create(self):
        box = self.counts(self.studio.tab.session.data.definition["maxColors"])
        title, memo = QLineEdit(), Memo()
        name = self.ask("パレットの作成", "", ("名前", title), ("説明", memo), ("色数の上限", box))
        if name is not None:
            self.perform([dict(op="CreatePalette", id=name, name=title.text(), memo=memo.text(), maxColors=box.currentData())], "パレットの作成", name)

    def extract(self):
        """編集中のチップ画像の使用色から作る。"""
        target = QComboBox()
        for text, paths in self.studio.image_sets():
            target.addItem(text, paths)
        if not target.count():
            raise Problem("INVALID_VALUE", "要素画像がありません。")
        box = self.counts(self.studio.tab.session.data.definition["maxColors"])
        name = self.ask("使用色から作成", self.studio.tab.chip, ("対象", target), ("色数の上限", box))
        if name is not None:
            self.perform([dict(op="CreatePalette", id=name, maxColors=box.currentData(), fromElements=target.currentData())],
                         "パレットの作成", name)

    def duplicate(self):
        name = self.ask("パレットの複製", self.name)
        if name is not None:
            self.perform([dict(op="DuplicatePalette", id=self.name, to=name)], "パレットの複製", name)

    def rename(self):
        name = self.ask("パレットの ID の変更", self.name)
        if name not in (None, self.name):
            self.perform([dict(op="RenamePalette", id=self.name, to=name)], "パレットの ID の変更", name)

    def delete(self):
        self.perform([dict(op="DeletePalette", id=self.name)], "パレットの削除")

    def load(self):
        path = FileDialog.getOpenFileName(self, "パレットの読み込み", "", FILTER)[0]
        if not path:
            return
        raw = read_file(path)
        name = self.ask("パレットの読み込み", Path(path).stem)
        if name is not None:
            self.perform(importing.import_palette(raw, name), "パレットの読み込み", name)

    def write(self):
        path = FileDialog.getSaveFileName(self, "パレットの書き出し", f"{self.name}.json", FILTER)[0]
        if path:
            importing.write_palette(self.window_.space.project, self.name, self.palettes[self.name], path)

    def put(self, label, **items):
        self.perform([dict(op="SetPalette", id=self.name) | items], label)
        self.reload(self.name)

    def retitle(self):
        if self.name and self.title.text() != self.palettes[self.name].get("name", ""):
            self.put("パレットの名前", name=self.title.text())

    def describe(self):
        if self.name and self.memo.text() != self.palettes[self.name].get("memo", ""):
            self.put("パレットの説明", memo=self.memo.text())

    # ---- 色

    def entry(self):
        text = self.color_name.text().strip()
        return dict(color=self.editor.color) | (dict(name=text) if text else {})

    def add(self):
        colors, entry = self.colors, self.entry()
        # 選んだ色の名前が残っている場合は、重複しないように自動の名前にする。
        if entry.get("name") in {color["name"] for color in colors}:
            del entry["name"]
        place = len(colors) if self.place is None else self.place + 1
        colors.insert(place, entry)
        if self.perform([dict(op="SetPalette", id=self.name, colors=colors)], "色の追加"):
            self.choose_color(place)

    def replace(self):
        colors = self.colors
        colors[self.place] = self.entry()
        self.perform([dict(op="SetPalette", id=self.name, colors=colors)], "色の変更")

    def remove(self):
        colors = self.colors
        del colors[self.place]
        self.perform([dict(op="SetPalette", id=self.name, colors=colors)], "色の削除")

    def shift(self, step):
        colors = self.colors
        colors.insert(self.place + step, colors.pop(self.place))
        if self.perform([dict(op="SetPalette", id=self.name, colors=colors)], "色の並べ替え"):
            self.place += step

    def back(self):
        self.shift(-1)

    def forward(self):
        self.shift(1)
