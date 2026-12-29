"""画像モードの画面。チップ画像、要素画像、ドット編集、パレット、タイムラインをまとめる。"""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QSplitter, QVBoxLayout, QWidget)

from ..adapters import png_io
from ..application import importing
from ..core.animation import POSE
from ..core.colors import canonical, rgba
from ..core.images import colors
from ..core.model import image_uses
from ..core.painting import same
from ..core.problem import Problem
from .attributes import Catalog
from .converting import ImportDialog, ReduceDialog
from .drawing import PIXEL_TOOLS, PixelCanvas, read_clipboard, write_clipboard
from .palettes import PaletteDialog, read_file
from .qt_dialogs import FileDialog
from .swatches import ColorEditor, Swatches
from .timeline import Timeline
from .widgets import Flow, Memo, fill_box, identity, panel, quiet, row

MODES = (("Free", "自由に描く"), ("Warn", "パレット外の色を警告"), ("Nearest", "最も近い登録色に変換"))


def scrolled(box, width):
    area = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(box)
    area.setMinimumWidth(width)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    return area


class ChipSettings(QWidget):
    """チップ画像の定義と編集設定。変更するたびに SetChipImage を 1 件送る。"""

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
        self.still = QLabel()
        self.use_button = QPushButton("編集中の画像にする")
        form.addRow("静止画像", self.still)
        form.addRow("", self.use_button)
        self.rotation = QComboBox()
        for angle in (0, 90, 180, 270):
            self.rotation.addItem(f"{angle}°", angle)
        self.rotation.activated.connect(lambda: self.send_pose(rotation=self.rotation.currentData()))
        form.addRow("回転", self.rotation)
        self.flags = {}
        for key, text in (("flipX", "左右反転"), ("flipY", "上下反転"), ("visible", "表示する")):
            self.flags[key] = QCheckBox(text)
            self.flags[key].clicked.connect(lambda on, key=key: self.send_pose(**{key: on}))
        form.addRow("反転", row(self.flags["flipX"], self.flags["flipY"]))
        form.addRow("", self.flags["visible"])
        self.color = QLineEdit()
        self.color.editingFinished.connect(self.type_color)
        form.addRow("乗算色", self.color)
        self.manual = QComboBox()
        self.manual.addItems(["自動", "手動"])
        self.manual.activated.connect(lambda place: self.send(representativeColor=self.shown if place else None))
        self.dot = QLineEdit()
        self.dot.setToolTip("1 ドット表示に使う色。半透明の色は指定できません")
        self.dot.editingFinished.connect(self.type_dot)
        form.addRow("代表色", row(self.manual, self.dot))

    def send(self, **items):
        self.changed.emit(items)

    def send_pose(self, **items):
        # 既定値の項目は書かない。
        pose = {key: value for key, value in (self.pose | items).items() if value != POSE[key]}
        self.send(pose=pose or None)

    def rename(self):
        if self.name.text() != self.definition.get("name", ""):
            self.send(name=self.name.text())

    def describe(self):
        if self.memo.text() != self.definition.get("memo", ""):
            self.send(memo=self.memo.text())

    def type_color(self):
        text = self.color.text().strip()
        if text != self.pose["color"]:
            self.send_pose(color=text)

    def type_dot(self):
        text = self.dot.text().strip()
        if text != self.shown:
            self.send(representativeColor=text)

    def show_chip(self, name, chip, representative):
        self.definition = chip.definition
        self.pose = POSE | chip.definition.get("pose", {})
        self.shown = representative
        self.name.setText(chip.definition.get("name", ""))
        self.name.setPlaceholderText(name)
        self.name.setToolTip(identity(name, chip.definition))
        self.memo.setText(chip.definition.get("memo", ""))
        image = chip.definition["image"]
        self.still.setText("/".join(filter(None, (image.get("chipImage"), image["element"]))))
        self.rotation.setCurrentIndex(self.rotation.findData(self.pose["rotation"]))
        for key, box in self.flags.items():
            box.setChecked(self.pose[key])
        self.color.setText(self.pose["color"])
        manual = "representativeColor" in chip.definition
        self.manual.setCurrentIndex(manual)
        self.dot.setText(representative)
        self.dot.setEnabled(manual)


class Studio(QSplitter):
    def __init__(self, window):
        super().__init__(Qt.Orientation.Horizontal, childrenCollapsible=False)
        self.window_ = window
        self.tab = None
        self.canvas = PixelCanvas(window)
        # フル HD の画面を 150% に拡大しても、タイムラインと一緒に収まる高さにする。
        self.canvas.setMinimumHeight(80)
        self.timeline = Timeline(self)
        for part in (self.build_left(), self.build_center(), self.build_right()):
            self.addWidget(part)
        self.setSizes([270, 980, 300])
        for number in range(3):
            self.setStretchFactor(number, number == 1)
        self.shares = None

    # ---- 組み立て

    def button(self, name, text, tip=""):
        button = self.buttons[name] = QPushButton(text)
        button.setToolTip(tip)
        button.clicked.connect(lambda: self.window_.guard(getattr(self, name)))
        return button

    def build_left(self):
        self.buttons = {}
        split = QSplitter(Qt.Orientation.Vertical, childrenCollapsible=False)
        split.setMinimumWidth(250)
        box, layout = panel("チップ画像")
        self.chips = Catalog(lambda name: self.window_.chip_tile(name))
        self.chips.chosen.connect(self.choose_chip)
        layout.addWidget(self.chips, 1)
        line = QHBoxLayout()
        for name, text in (("create_chip", "作成"), ("duplicate_chip", "複製"), ("rename_chip", "ID 変更"), ("delete_chip", "削除")):
            line.addWidget(self.button(name, text))
        layout.addLayout(line)
        split.addWidget(box)
        box, layout = panel("要素画像")
        self.elements = Catalog(self.element_pixels)
        self.elements.search.hide()
        self.elements.chosen.connect(self.choose_element)
        layout.addWidget(self.elements, 1)
        for names in ((("create_element", "追加", "透明の要素画像を加えます"), ("duplicate_element", "複製", ""),
                       ("rename_element", "ID 変更", ""), ("delete_element", "削除", "")),
                      (("import_png", "PNG の取り込み…", ""),
                       ("detach", "独立化", "他のチップ画像から借りている画像を、自分のものとして複製します"))):
            line = QHBoxLayout()
            for name, text, tip in names:
                line.addWidget(self.button(name, text, tip))
            layout.addLayout(line)
        split.addWidget(box)
        split.setSizes([400, 360])
        return split

    def build_center(self):
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        upper = QWidget(objectName="panel")
        inner = QVBoxLayout(upper)
        inner.setContentsMargins(8, 8, 8, 8)
        tools = Flow()
        inner.addWidget(tools)
        self.tool_buttons = {}
        for name, (text, key) in PIXEL_TOOLS.items():
            button = self.tool_buttons[name] = QPushButton(f"{text}  {key}", checkable=True, autoExclusive=True)
            button.clicked.connect(lambda _, name=name: self.window_.set_tool(name))
            tools.add(button)
        self.tool_buttons["pen"].setChecked(True)
        self.size_box = QComboBox()
        for size in (1, 3, 5, 7):
            self.size_box.addItem(f"太さ {size}", size)
        self.size_box.activated.connect(lambda: setattr(self.canvas, "size_px", self.size_box.currentData()))
        self.zoom_box = QComboBox()
        self.zoom_box.addItems([f"{zoom}%" for zoom in PixelCanvas.zooms])
        self.zoom_box.activated.connect(lambda place: self.canvas.set_zoom(PixelCanvas.zooms[place]))
        fit = QPushButton("全体を表示")
        fit.clicked.connect(self.canvas.fit)
        tools.add(self.size_box, self.zoom_box, fit)
        self.checks = {}
        for name, text, tip in (("filled", "図形を塗りつぶす", ""), ("blend", "ブレンド", "半透明の色を、下の色と合成して描きます"),
                                ("grid", "グリッド", ""), ("tiled", "タイル表示", "つながりを確かめるため、3×3 に並べて表示します")):
            check = self.checks[name] = QCheckBox(text, checked=getattr(self.canvas, name))
            check.setToolTip(tip)
            check.toggled.connect(lambda on, name=name: self.set_option(name, on))
            tools.add(check)
        self.heading = QLabel()
        inner.addWidget(self.heading)
        inner.addWidget(self.canvas, 1)
        self.canvas.picked.connect(self.use_color)
        self.canvas.hovered.connect(self.show_pixel)
        self.canvas.zoomed.connect(self.show_zoom)
        layout.addWidget(upper, 1)
        layout.addWidget(self.timeline)
        return box

    def build_right(self):
        box, layout = panel("描く色")
        self.editor = ColorEditor(self.canvas.color)
        self.editor.changed.connect(self.use_color)
        layout.addWidget(self.editor)
        self.usage = QLabel()
        layout.addWidget(self.usage)
        self.used = Swatches()
        self.used.chosen.connect(lambda number: self.use_color(self.used.entries[number][0]))
        layout.addWidget(self.used)
        line = QHBoxLayout()
        line.addWidget(QLabel("パレット", objectName="title"), 1)
        line.addWidget(self.button("manage_palettes", "管理…"))
        layout.addLayout(line)
        self.palette_box = QComboBox()
        self.palette_box.activated.connect(lambda: self.set_chip(palette=self.palette_box.currentData()))
        self.mode_box = QComboBox()
        for value, text in MODES:
            self.mode_box.addItem(text, value)
        self.mode_box.activated.connect(lambda: self.set_chip(paletteMode=self.mode_box.currentData()))
        layout.addWidget(self.palette_box)
        layout.addWidget(self.mode_box)
        self.listed = Swatches()
        self.listed.chosen.connect(lambda number: self.use_color(self.listed.entries[number][0]))
        layout.addWidget(self.listed)
        layout.addWidget(QLabel("チップ画像の設定", objectName="title"))
        self.settings = ChipSettings()
        self.settings.changed.connect(lambda items: self.set_chip(**items))
        self.settings.use_button.clicked.connect(lambda: self.window_.guard(self.use_element))
        layout.addWidget(self.settings)
        layout.addStretch(1)
        return scrolled(box, 280)

    # ---- 表示

    @property
    def data(self):
        return self.tab.session.data

    @property
    def chip(self):
        return self.data.chips.get(self.tab.chip) if self.tab else None

    @property
    def palette(self):
        return self.chip.editor.get("palette") if self.chip else None

    def attach(self, tab):
        self.timeline.play_button.setChecked(False)
        self.canvas.cancel()
        self.tab = self.canvas.tab = tab
        self.canvas.cell = None

    def element_pixels(self, path):
        owner, element = path.split("/")
        return self.data.chips[owner].elements[element]

    def users(self, path):
        """要素画像を参照しているチップ画像。"""
        chips = self.data.chips
        if self.shares is None or self.shares[0] is not chips:
            found = {}
            for name, chip in chips.items():
                for owner, element, _ in image_uses(name, chip):
                    found.setdefault(f"{owner}/{element}", set()).add(name)
            self.shares = chips, found
        return self.shares[1].get(path, set())

    def paths(self):
        """一覧に示す要素画像。所有するものと、参照している他のチップ画像のもの。"""
        name = self.tab.chip
        own = [f"{name}/{element}" for element in sorted(self.chip.elements)]
        borrowed = {f"{owner}/{element}" for owner, element, _ in image_uses(name, self.chip)} - set(own)
        return own, sorted(borrowed)

    def image_sets(self):
        """まとめて扱う要素画像の選択肢。"""
        if not self.chip:
            return []
        own = self.paths()[0]
        result = [(f"編集中の画像（{self.tab.element}）", [self.tab.element])]
        if own and own != [self.tab.element]:
            result.append((f"このチップ画像が所有する全画像（{len(own)} 枚）", own))
        return result

    def refresh(self):
        data, chip = self.data, self.chip
        self.chips.show_items({name: item.definition for name, item in data.chips.items()}, data.chips, self.tab.chip)
        own, borrowed = self.paths() if chip else ([], [])
        items = []
        for path in own + borrowed:
            count = len(self.users(path))
            note = "共有画像" if path in borrowed else f"{count} 件が参照" if count else "未使用"
            items.append((path, f"{path}\n{note}", f"{path}  {note}"))
        self.elements.show_entries(items, data.chips, self.tab.element)
        self.timeline.refresh()
        path = self.tab.element
        count = len(self.users(path)) if path else 0
        self.heading.setText(f"{path}　　{count} 件のチップ画像で共有中。編集すると、すべてに反映されます" if count > 1 else path or "")
        self.heading.setObjectName("warning" if count > 1 else "")
        self.heading.style().polish(self.heading)
        self.show_colors()
        self.settings.setEnabled(chip is not None)
        if chip:
            self.settings.show_chip(self.tab.chip, chip, data.representative(self.tab.chip))
            image = chip.definition["image"]
            current = f"{image.get('chipImage', self.tab.chip)}/{image['element']}" == path
            self.settings.use_button.setEnabled(not current)
            self.settings.use_button.setToolTip("編集中の画像が、すでに静止画像です" if current else "")
        self.show_zoom()
        self.canvas.update()

    def show_colors(self):
        data, chip, limit = self.data, self.chip, self.data.definition["maxColors"]
        found = colors(self.canvas.pixels) if self.tab.element else []
        self.usage.setText(f"使用色  {len(found)} / {limit} 色")
        self.usage.setObjectName("warning" if len(found) > limit else "")
        self.usage.style().polish(self.usage)
        self.used.show_colors([(color, f"{count} 画素") for color, count in found], self.find(found))
        with quiet(self.palette_box):
            self.palette_box.clear()
            self.palette_box.addItem("パレットなし", None)
            fill_box(self.palette_box, data.palettes)
            self.palette_box.setCurrentIndex(max(self.palette_box.findData(self.palette), 0))
        self.palette_box.setToolTip(identity(self.palette, data.palettes[self.palette]) if self.palette else "")
        self.palette_box.setEnabled(chip is not None)
        self.mode_box.setEnabled(self.palette is not None)
        self.mode_box.setToolTip("" if self.palette else "パレットを選ぶと使えます")
        mode = chip.editor.get("paletteMode", "Free") if chip else "Free"
        self.mode_box.setCurrentIndex([value for value, _ in MODES].index(mode))
        entries = data.palettes[self.palette]["colors"] if self.palette else []
        self.listed.show_colors([(entry["color"], entry["name"]) for entry in entries],
                                self.find([(entry["color"],) for entry in entries]))

    def find(self, entries):
        """描く色と同じ色の番号。完全透明は RGB によらず同じ色とみなす。"""
        color = rgba(self.canvas.color)
        return next((n for n, (text, *_) in enumerate(entries) if same(rgba(text), color)), None)

    def show_pixel(self, point):
        text = ""
        if point and self.canvas.ready:
            pixels = self.canvas.pixels if self.canvas.draft is None else self.canvas.draft
            r, g, b, a = pixels[point[1], point[0]].tolist()
            text = f"画素 ({point[0]}, {point[1]})  #{a:02X}{r:02X}{g:02X}{b:02X}"
        self.window_.cell_label.setText(text)

    def show_zoom(self):
        if self.tab and self.tab.image_zoom:
            with quiet(self.zoom_box):
                self.zoom_box.setCurrentIndex(PixelCanvas.zooms.index(self.tab.image_zoom))
            if self.window_.mode == "image":
                self.window_.zoom_label.setText(f"{self.tab.image_zoom}%")

    def images(self):
        """チップ画像の定義とアニメーションにある画像参照。"""
        if self.chip:
            yield self.chip.definition["image"]
            for animation in self.chip.animations.values():
                yield from (key["value"] for key in animation["tracks"].get("image", []))

    def update_buttons(self):
        """使えないボタンを無効にし、理由を示す。"""
        chip, path = self.chip, self.tab and self.tab.element
        owned = path and path.split("/")[0] == self.tab.chip
        used = len(self.users(path)) if path else 0
        for name in ("duplicate_chip", "rename_chip", "delete_chip", "create_element", "duplicate_element", "import_png"):
            self.buttons[name].setEnabled(chip is not None)
        self.buttons["create_chip"].setEnabled(self.tab is not None)
        self.buttons["rename_element"].setEnabled(bool(owned))
        self.buttons["delete_element"].setEnabled(bool(owned) and not used)
        self.buttons["delete_element"].setToolTip("参照されている要素画像は削除できません" if used else "")
        self.buttons["detach"].setEnabled(any("chipImage" in image for image in self.images()))
        self.buttons["manage_palettes"].setEnabled(self.tab is not None)

    # ---- 選択

    def choose_chip(self, name):
        """編集するチップ画像を変える。"""
        self.leave()
        self.tab.choose_chip(name)
        self.window_.refresh()

    def choose_element(self, path):
        if path != self.tab.element:
            self.canvas.commit_paste()
            self.tab.element, self.tab.marquee = path, None
            self.window_.refresh()

    def leave(self):
        """編集中の操作を確定し、再生を止める。"""
        self.timeline.play_button.setChecked(False)
        if self.canvas.tab:
            self.canvas.commit_paste()
            self.canvas.cancel()

    def use_color(self, color):
        self.canvas.color = canonical(color)
        if self.editor.color != self.canvas.color:
            self.editor.show_color(self.canvas.color)
        for swatches in (self.used, self.listed):
            swatches.current = self.find(swatches.entries)
            swatches.update()

    def set_tool(self, name):
        self.canvas.commit_paste()
        self.canvas.cancel()
        self.canvas.tool = name
        self.tool_buttons[name].setChecked(True)

    def set_option(self, name, on):
        setattr(self.canvas, name, on)
        if self.canvas.floating:
            self.canvas.move_paste(*self.canvas.floating[1:])
        if name == "tiled":
            self.canvas.fit()
        self.canvas.update()

    # ---- 編集メニュー

    def copy(self):
        write_clipboard(QApplication.clipboard(), self.canvas.block().copy())

    def cut(self):
        self.copy()
        self.canvas.clear("切り取り")

    def paste(self):
        block = read_clipboard(QApplication.clipboard())
        if block is None:
            raise Problem("INVALID_VALUE", "クリップボードに画像がありません。")
        self.canvas.start_paste(block)

    def select_all(self):
        self.window_.set_tool("select")
        self.canvas.select_all()

    def clear(self):
        if self.timeline.table.hasFocus() and self.timeline.table.chosen:
            self.timeline.delete_keys()
        elif self.tab.marquee or self.canvas.floating:
            self.canvas.clear()

    # ---- チップ画像

    def set_chip(self, **items):
        self.window_.perform([dict(op="SetChipImage", id=self.tab.chip) | items], "チップ画像の設定")

    def use_element(self):
        owner, element = self.tab.element.split("/")
        self.set_chip(image=dict(element=element) if owner == self.tab.chip else dict(chipImage=owner, element=element))

    def ask(self, title, name, *rows, note=""):
        field = QLineEdit(name)
        return field.text() if self.window_.form(title, [("ID", field), *rows], note) else None

    def apply(self, item, label, name=None):
        """適用できれば、チップ画像 name を選ぶ。"""
        done = self.window_.perform([item], label)
        if done and name:
            self.choose_chip(name)
        return done

    def create_chip(self):
        title, memo, image = QLineEdit(), Memo(), QComboBox()
        image.addItem("透明の画像を新しく作る", None)
        if self.tab.element:
            owner, element = self.tab.element.split("/")
            image.addItem(f"編集中の画像を共有する（{self.tab.element}）", dict(chipImage=owner, element=element))
        name = self.ask("チップ画像の作成", "", ("名前", title), ("説明", memo), ("画像", image))
        if name is not None:
            item = dict(op="CreateChipImage", id=name)
            item |= {key: field.text() for key, field in (("name", title), ("memo", memo)) if field.text()}
            if image.currentData():
                item["image"] = image.currentData()
            self.apply(item, "チップ画像の作成", name)

    def duplicate_chip(self):
        shared = QCheckBox("要素画像を複製せず、元の画像を共有する")
        name = self.ask("チップ画像の複製", self.tab.chip, ("", shared))
        if name is not None:
            self.apply(dict(op="DuplicateChipImage", id=self.tab.chip, to=name, shareImages=shared.isChecked()),
                       "チップ画像の複製", name)

    def rename_chip(self):
        name = self.ask("チップ画像の ID の変更", self.tab.chip, note="属性や他のチップ画像からの参照も、新しい ID に変わります。")
        if name not in (None, self.tab.chip):
            self.apply(dict(op="RenameChipImage", id=self.tab.chip, to=name), "チップ画像の ID の変更", name)

    def delete_chip(self):
        self.apply(dict(op="DeleteChipImage", id=self.tab.chip), "チップ画像の削除")

    # ---- 要素画像

    def free_element(self):
        name = self.tab.chip[:60]
        used = {element.casefold() for element in self.chip.elements}
        return next(f"{name}_{n}" for n in range(len(used) + 1) if f"{name}_{n}".casefold() not in used)

    def apply_element(self, item, label, element):
        if self.window_.perform([item], label):
            self.choose_element(f"{self.tab.chip}/{element}")

    def create_element(self):
        name = self.ask("要素画像の追加", self.free_element())
        if name is not None:
            self.apply_element(dict(op="CreateElement", element=f"{self.tab.chip}/{name}"), "要素画像の追加", name)

    def duplicate_element(self):
        name = self.ask("要素画像の複製", self.free_element())
        if name is not None:
            self.apply_element(dict(op="CreateElement", element=f"{self.tab.chip}/{name}", copyFrom=self.tab.element),
                               "要素画像の複製", name)

    def rename_element(self):
        owner, element = self.tab.element.split("/")
        name = self.ask("要素画像の ID の変更", element, note="定義とアニメーションからの参照も、新しい ID に変わります。")
        if name not in (None, element) \
                and self.window_.perform([dict(op="RenameElement", element=self.tab.element, to=name)], "要素画像の ID の変更"):
            self.choose_element(f"{owner}/{name}")

    def delete_element(self):
        self.window_.perform([dict(op="DeleteElement", element=self.tab.element)], "要素画像の削除")

    def detach(self):
        own = self.tab.element.split("/")[0] == self.tab.chip
        if self.window_.perform([dict(op="DetachImage", id=self.tab.chip)], "独立化") and not own:
            # 借りていた画像の代わりに、複製した画像を選ぶ。
            self.tab.element = None
            self.tab.fit()
            self.window_.refresh()

    def import_png(self):
        path = FileDialog.getOpenFileName(self, "PNG の取り込み", "", "PNG (*.png)")[0]
        if path:
            self.import_file(path)

    def import_file(self, path):
        raw = read_file(Path(path))
        source, _ = png_io.read_external(raw)
        owner, element = self.tab.element.split("/")
        target = element if owner == self.tab.chip else self.free_element()
        dialog = ImportDialog(self.window_, self.tab.session, f"{self.tab.chip}/{target}", raw, source)
        if self.window_.open_dialog(dialog) and self.window_.perform(dialog.change(), "PNG の取り込み"):
            self.choose_element(dialog.path)

    # ---- 変換

    def transform(self, label, **options):
        self.canvas.transform(label, **options)

    def reduce_colors(self):
        self.canvas.commit_paste()
        own = self.paths()[0]
        dialog = ReduceDialog(self.window_, self.tab.session, self.tab.element, own, self.palette)
        if self.window_.open_dialog(dialog):
            self.window_.perform(dialog.items(), "減色")

    def replace_color(self):
        self.canvas.commit_paste()
        old, new, target = QComboBox(), QLineEdit(self.canvas.color), QComboBox()
        for color, count in colors(self.canvas.pixels):
            old.addItem(f"{color}  {count} 画素", color)
        old.setCurrentIndex(max(self.find([(old.itemData(n),) for n in range(old.count())]) or 0, 0))
        marquee = self.tab.marquee
        if marquee:
            target.addItem("選択範囲", [dict(element=self.tab.element, rect=list(marquee))])
        for text, paths in self.image_sets():
            target.addItem(text, [dict(element=path) for path in paths])
        if self.window_.form("色の置換", [("元の色", old), ("新しい色", new), ("対象", target)], "新しい色の初期値は、描く色です。"):
            items = [{"op": "ReplaceColor", "from": old.currentData(), "to": canonical(new.text().strip()), **item}
                     for item in target.currentData()]
            self.window_.perform(items, "色の置換")

    def manage_palettes(self, name=None):
        self.canvas.commit_paste()
        dialog = PaletteDialog(self, name)
        # ダイアログの中で編集するため、開いている間も操作を受け付ける。
        self.window_.open_dialog(dialog, editing=True)
        self.window_.refresh()
