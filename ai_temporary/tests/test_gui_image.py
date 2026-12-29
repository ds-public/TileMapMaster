"""画像モードの操作。実際のマウスとキーの入力で確かめ、結果を CLI と比べる。"""

import json
import shutil

import numpy as np
import pytest

pytest.importorskip("pytestqt")

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tile_map_master.adapters import locking
from tile_map_master.adapters.png_io import encode
from tile_map_master.application.session import whole
from tile_map_master.cli import execute
from tile_map_master.core import painting
from tile_map_master.core.colors import rgba
from tile_map_master.gui.drawing import read_clipboard, write_clipboard
from tile_map_master.gui.qt_dialogs import FileDialog

from test_gui import CTRL, LEFT, NONE, RIGHT, blank, gui, shot  # noqa: F401
from test_saving import operations, tree

SHIFT, ALT = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.AltModifier
KEY = Qt.Key


class Board:
    """利用者のクリップボードを書き換えないための代わり。"""

    def __init__(self):
        self.data = None

    def setMimeData(self, data):
        self.data = data

    def mimeData(self):
        return self.data

    def image(self):
        return self.data.imageData()


class Driver:
    def __init__(self, gui):
        self.gui, self.window, self.studio = gui, gui.window, gui.window.studio
        self.canvas, self.timeline, self.table = self.studio.canvas, self.studio.timeline, self.studio.timeline.table

    @property
    def tab(self):
        return self.window.tab

    @property
    def data(self):
        return self.tab.session.data

    @property
    def pixels(self):
        return self.canvas.pixels

    @property
    def tracks(self):
        return self.data.chips[self.tab.chip].animations[self.tab.animation]["tracks"]

    def act(self, name):
        action = self.window.actions_[name]
        assert action.isEnabled(), name
        action.trigger()

    def button(self, name):
        self.gui.button(self.studio.buttons[name])

    def name(self, text):
        """次に開くフォームの ID 欄に入力する。"""
        self.gui.fields = [lambda fields: fields["ID"].setText(text)]

    def pick(self, box, value):
        """選択欄の項目を、利用者が選んだときと同じ通知で選ぶ。"""
        box.setCurrentIndex(box.findData(value))
        box.activated.emit(box.currentIndex())

    def at(self, x, y):
        area, step = self.canvas.area(), self.canvas.zoom // 100
        return (QPointF(area.left() + (x + .5) * step, area.top() + (y + .5) * step) / self.canvas.devicePixelRatioF()).toPoint()

    def drag(self, *points, modifier=NONE, button=LEFT, release=True):
        ratio = self.canvas.devicePixelRatioF()
        QTest.mousePress(self.canvas, button, modifier, self.at(*points[0]))
        for point in points[1:]:
            QTest.mouseMove(self.canvas, self.at(*point))
            self.canvas.hover(*(n * ratio for n in self.at(*point).toTuple()), button == LEFT)
        if release:
            QTest.mouseRelease(self.canvas, button, modifier, self.at(*points[-1]))

    def key(self, key, modifier=NONE, widget=None):
        QTest.keyClick(widget or self.canvas, key, modifier)

    def keys(self, start, end=None, modifier=NONE, release=True):
        """表のマスを押して離す。end があればそこまでドラッグする。"""
        places = [self.table.center(*place) for place in (start, end or start)]
        QTest.mousePress(self.table, LEFT, modifier, places[0])
        if end:
            class Event:
                position = staticmethod(lambda: QPointF(places[1]))
            self.table.mouseMoveEvent(Event)
        if release:
            QTest.mouseRelease(self.table, LEFT, modifier, places[1])


@pytest.fixture
def image(gui, monkeypatch):
    board = Board()
    monkeypatch.setattr(QApplication, "clipboard", lambda: board)
    gui.window.edit_chip("grass")
    gui.qtbot.wait(30)
    driver = Driver(gui)
    driver.canvas.setFocus()
    return driver


def blob(pixels, color):
    return (pixels == rgba(color)).all(axis=-1)


def frames(image, name):
    return [key["frame"] for key in image.tracks.get(name, [])]


def draw_marks(image):
    """向きが分かる模様。透明の画素にも RGB を持たせる。"""
    image.window.perform([dict(op="SetPixels", element="grass/grass_0", pixels=[
        [0, 0, "#FFFF0000"], [1, 0, "#FFFF0000"], [0, 1, "#FFFF0000"], [2, 0, "#00010203"], [2, 2, "#00010203"]])])


# ---- 描画


def test_mode_and_targets(image):
    assert image.tab.element == "grass/grass_0" and image.tab.animation == "wave"
    assert image.window.pages.currentWidget() is image.studio
    image.key(KEY.Key_F1)
    image.window.attributes.opened.emit("soil")
    assert image.window.mode == "image" and image.tab.chip == "soil" and image.tab.animation is None
    image.key(KEY.Key_F3)
    image.key(KEY.Key_F2, widget=image.window)
    assert image.window.mode == "image" and image.tab.chip == "soil"


@pytest.mark.parametrize("size", [1, 3])
def test_pen_and_eraser(image, size):
    image.pick(image.studio.size_box, size)
    image.studio.editor.type_part(0, 200)
    color = image.canvas.color
    assert color == "#FFC80000"
    image.drag((1, 1), (6, 1))
    mask = painting.line((8, 8), (1, 1), (6, 1), size)
    assert np.array_equal(blob(image.pixels, color), mask) and len(image.tab.session.undo_stack) == 1
    image.key(KEY.Key_E)
    image.drag((3, 0), (3, 7))
    mask = painting.line((8, 8), (3, 0), (3, 7), size)
    assert not image.pixels[mask].any() and image.pixels[~mask].any(axis=-1).all()
    image.key(KEY.Key_Z, CTRL)
    image.key(KEY.Key_Z, CTRL)
    assert not image.tab.session.dirty


def test_stroke_is_shown_before_it_is_applied(image):
    image.drag((0, 0), (4, 4), release=False)
    assert blob(image.canvas.draft, "#FF000000").sum() == 5 and not blob(image.pixels, "#FF000000").any()
    image.key(KEY.Key_Escape)
    QTest.mouseRelease(image.canvas, LEFT, NONE, image.at(4, 4))
    assert image.canvas.draft is None and not image.tab.session.undo_stack and not image.window.space.holding


def test_shapes(image, monkeypatch):
    image.studio.use_color("#FFFF0000")
    held = [NONE]
    # 移動を直接知らせるため、修飾キーの状態も合わせる。
    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: held[0])
    for key, modifier, points, mask in (
            (KEY.Key_L, NONE, ((0, 0), (7, 3)), painting.line((8, 8), (0, 0), (7, 3), 1)),
            (KEY.Key_L, SHIFT, ((0, 0), (7, 1)), painting.line((8, 8), (0, 0), (7, 0), 1)),
            (KEY.Key_U, NONE, ((6, 5), (1, 2)), painting.figure((8, 8), (1, 2, 6, 4), False, False, 1)),
            (KEY.Key_U, SHIFT, ((1, 1), (6, 3)), painting.figure((8, 8), (1, 1, 6, 6), False, False, 1)),
            (KEY.Key_O, NONE, ((0, 0), (7, 5)), painting.figure((8, 8), (0, 0, 8, 6), True, False, 1)),
            (KEY.Key_U, ALT, ((4, 4), (6, 5)), painting.figure((8, 8), (2, 3, 5, 3), False, False, 1))):
        image.key(key)
        held[0] = modifier
        image.drag(*points, modifier=modifier)
        held[0] = NONE
        assert np.array_equal(blob(image.pixels, "#FFFF0000"), mask), (key, modifier)
        image.key(KEY.Key_Z, CTRL)
    image.studio.checks["filled"].setChecked(True)
    image.drag((1, 1), (3, 3))
    assert blob(image.pixels, "#FFFF0000").sum() == 9
    image.studio.use_color("#FF0000FF")
    image.key(KEY.Key_G)
    image.drag((2, 2))
    assert blob(image.pixels, "#FF0000FF").sum() == 9


def test_colors(image):
    image.drag((3, 3), button=RIGHT)
    assert image.canvas.color == image.studio.editor.color == "#FF00FF00"
    image.studio.use_color("#FF123456")
    image.drag((3, 3), modifier=ALT)
    assert image.canvas.color == "#FF00FF00" and image.studio.used.current == 0
    image.studio.editor.hex.setText("#80102030")
    image.studio.editor.hex.editingFinished.emit()
    assert image.canvas.color == "#80102030"
    image.studio.editor.type_part(6, 255)
    assert image.canvas.color.startswith("#80") and max(rgba(image.canvas.color)[:3]) == 255


def test_blend_paints_each_pixel_once(image):
    image.studio.checks["blend"].setChecked(True)
    image.studio.use_color("#80FF0000")
    image.drag((1, 1), (4, 1), (1, 1))
    part = image.pixels[1, 1:5]
    # 緑の上に赤を 1 回だけ重ねた色。
    assert (part == [128, 127, 0, 255]).all()


def test_palette_modes(image):
    image.pick(image.studio.mode_box, "Nearest")
    image.studio.use_color("#FFFF0000")
    image.drag((0, 0), (2, 0))
    assert blob(image.pixels, "#FF00FF00").all()
    image.pick(image.studio.mode_box, "Warn")
    image.drag((0, 0), (2, 0))
    assert blob(image.pixels, "#FFFF0000").sum() == 3 and "パレット" in image.window.statusBar().currentMessage()


def test_zoom_and_tiles(image):
    canvas = image.canvas
    ratio = canvas.devicePixelRatioF()
    canvas.set_zoom(800)
    width, place = canvas.area().width(), [n * ratio for n in image.at(2, 3).toTuple()]
    canvas.set_zoom(1600, place)
    assert canvas.point(*place) == (2, 3) and canvas.area().width() == width * 2
    canvas.grid = False
    image.window.perform([dict(op="SetPixels", element="grass/grass_0", pixels=[[x, 0, f"#FF{x * 30:02X}0000"] for x in range(8)])])
    for tiled in (False, True):
        canvas.tiled = tiled
        canvas.fit()
        canvas.cell = None
        seen, area, step = shot(canvas), canvas.area(), canvas.zoom // 100
        part = seen[area.top():area.bottom() + 1, area.left():area.right() + 1, :3]
        assert np.array_equal(part, image.pixels.repeat(step, 0).repeat(step, 1)[..., :3])
        # 左隣には、同じ画像の右端(暗くした赤)が見える。
        red, green, blue = seen[area.top() + step // 2, area.left() - 3][:3].tolist()
        assert (red > green + 40) == tiled


def test_too_many_colors_are_allowed_and_shown(image):
    image.window.perform([dict(op="SetPixels", element="grass/grass_0", pixels=[
        [x, y, f"#FF00{y:02X}{x:02X}"] for x in range(8) for y in range(3)])])
    limit = image.data.definition["maxColors"]
    assert image.studio.usage.text() == f"使用色  25 / {limit} 色" and image.studio.usage.objectName() == "warning"
    assert image.window.warning_button.text() == "警告 1 件"


# ---- 選択範囲


def test_move_copy_and_paste(image):
    draw_marks(image)
    before = image.pixels.copy()
    image.key(KEY.Key_M)
    image.drag((0, 0), (3, 2))
    assert image.tab.marquee == (0, 0, 4, 3)
    image.key(KEY.Key_C, CTRL)
    image.drag((1, 1), (4, 5))
    assert image.canvas.floating[1:] == (3, 4) and np.array_equal(image.pixels, before)
    image.key(KEY.Key_Left)
    image.key(KEY.Key_Return)
    expected = before.copy()
    expected[:3, :4] = 0
    expected[4:7, 2:6] = before[:3, :4]
    # 透明画素の RGB も移る。
    assert np.array_equal(image.pixels, expected) and image.tab.marquee == (2, 4, 4, 3)
    image.key(KEY.Key_Escape)
    assert image.tab.marquee is None
    image.studio.choose_element("grass/grass_1")
    image.key(KEY.Key_V, CTRL)
    assert image.canvas.floating and len(image.tab.session.undo_stack) == 2
    image.key(KEY.Key_Z, CTRL)
    assert not image.canvas.floating and len(image.tab.session.undo_stack) == 2
    image.key(KEY.Key_V, CTRL)
    image.studio.choose_element("grass/grass_0")
    image.studio.choose_element("grass/grass_1")
    assert np.array_equal(image.pixels[:3, :4], before[:3, :4])
    image.key(KEY.Key_A, CTRL)
    image.key(KEY.Key_X, CTRL)
    assert not image.pixels.any()


def test_turn_and_delete(image):
    draw_marks(image)
    before = image.pixels.copy()
    image.act("flip_x")
    assert np.array_equal(image.pixels, before[:, ::-1])
    image.act("flip_x")
    image.act("turn_right")
    assert np.array_equal(image.pixels, np.rot90(before, -1))
    image.act("turn_left")
    assert np.array_equal(image.pixels, before)
    image.canvas.select((0, 0, 3, 2))
    image.act("turn_right")
    assert image.tab.marquee == (0, 0, 2, 3) and np.array_equal(image.pixels[:3, :2], np.rot90(before[:2, :3], -1))
    # 位置決めの途中では、動かしている画素だけを反転する。
    count = len(image.tab.session.undo_stack)
    image.key(KEY.Key_Right)
    image.act("flip_y")
    assert image.canvas.floating and len(image.tab.session.undo_stack) == count
    image.canvas.commit_paste()
    assert len(image.tab.session.undo_stack) == count + 1
    image.key(KEY.Key_Delete)
    assert not image.pixels[:3, 1:3].any()


def test_clipboard(image):
    board, pixels = Board(), np.arange(48, dtype=np.uint8).reshape(3, 4, 4)
    write_clipboard(board, pixels)
    assert np.array_equal(read_clipboard(board), pixels)
    board.data.removeFormat("application/x-tilemapmaster-pixels")
    assert read_clipboard(board).shape == (3, 4, 4)
    board.data.clear()
    assert read_clipboard(board) is None
    image.act("paste")
    assert "クリップボード" in image.gui.asked[-1][1]


def test_replace_color(image):
    draw_marks(image)

    def fill(fields):
        fields["元の色"].setCurrentIndex(fields["元の色"].findData("#FF00FF00"))
        fields["新しい色"].setText("#0000FF")
        fields["対象"].setCurrentIndex(1)
    image.gui.fields = [fill]
    image.act("replace_color")
    assert blob(image.pixels, "#FF0000FF").sum() == 59 and not blob(image.pixels, "#FF00FF00").any()


# ---- チップ画像と要素画像


def test_shared_images(image):
    """共有画像を編集すると、参照する全チップの表示が変わる。"""
    image.gui.fields = [lambda fields: (fields["ID"].setText("twin"), fields["画像"].setCurrentIndex(1))]
    image.button("create_chip")
    assert image.tab.chip == "twin" and image.tab.element == "grass/grass_0" and not image.data.chips["twin"].elements
    assert "2 件のチップ画像で共有中" in image.studio.heading.text()
    image.studio.use_color("#FFFF00FF")
    image.drag((0, 0), (7, 0))
    for name in ("twin", "grass"):
        assert blob(image.window.chip_tile(name), "#FFFF00FF").sum() == 8
    image.window.set_mode("map")
    seen = shot(image.window.canvas)
    assert (seen[..., :3] == [255, 0, 255]).all(axis=-1).any()
    image.window.set_mode("image")
    image.button("detach")
    assert image.tab.element.startswith("twin/") and len(image.data.chips["twin"].elements) == 1
    image.drag((0, 1), (7, 1))
    assert blob(image.window.chip_tile("twin"), "#FFFF00FF").sum() == 16
    assert blob(image.window.chip_tile("grass"), "#FFFF00FF").sum() == 8
    assert not image.studio.buttons["detach"].isEnabled()


def test_chips_and_elements(image):
    image.name("lawn")
    image.button("rename_chip")
    assert image.tab.chip == "lawn" and image.data.attributes["grass"]["chipImage"] == "lawn"
    image.name("copy")
    image.button("duplicate_chip")
    assert image.tab.chip == "copy" and image.tab.element.startswith("copy/") and image.tab.animation == "wave"
    image.button("delete_chip")
    assert "copy" not in image.data.chips and image.tab.chip in image.data.chips
    image.studio.choose_chip("lawn")
    image.name("extra")
    image.button("duplicate_element")
    assert image.tab.element == "lawn/extra" and blob(image.pixels, "#FF00FF00").all()
    image.name("other")
    image.button("rename_element")
    assert image.tab.element == "lawn/other"
    image.button("delete_element")
    assert image.tab.element == "lawn/grass_0" and not image.studio.buttons["delete_element"].isEnabled()
    image.gui.fields = [lambda fields: None]
    image.button("create_element")
    assert image.tab.element == "lawn/lawn_0" and not image.pixels.any()
    image.gui.button(image.studio.settings.use_button)
    assert image.data.chips["lawn"].definition["image"] == dict(element="lawn_0")
    while image.tab.session.undo_stack:
        image.key(KEY.Key_Z, CTRL)
    assert not image.tab.session.dirty and image.tab.chip in image.data.chips


def test_chip_settings(image):
    panel, definition = image.studio.settings, lambda: image.data.chips["grass"].definition
    image.pick(panel.rotation, 90)
    panel.flags["flipX"].click()
    panel.color.setText("#80FFFFFF")
    panel.color.editingFinished.emit()
    assert definition()["pose"] == dict(rotation=90, flipX=True, color="#80FFFFFF")
    panel.flags["flipX"].click()
    image.pick(panel.rotation, 0)
    panel.color.setText("#FFFFFF")
    panel.color.editingFinished.emit()
    assert "pose" not in definition()
    panel.manual.setCurrentIndex(1)
    panel.manual.activated.emit(1)
    assert definition()["representativeColor"] == "#FF00FF00"
    panel.dot.setText("#80112233")
    panel.dot.editingFinished.emit()
    assert image.gui.asked and definition()["representativeColor"] == panel.dot.text() == "#FF00FF00"
    panel.manual.setCurrentIndex(0)
    panel.manual.activated.emit(0)
    assert "representativeColor" not in definition()
    panel.name.setText("芝")
    panel.name.editingFinished.emit()
    assert definition()["name"] == "芝"


def test_no_chips(image):
    assert image.gui.cli("create", "Empty", "--width", "4", "--height", "4", "--colors", 16)["success"]
    image.window.open_map("Empty")
    assert image.window.mode == "image" and image.tab.chip is None
    QTest.mouseClick(image.canvas, LEFT, NONE, QPoint(50, 50))
    shot(image.canvas)
    for key in (KEY.Key_E, KEY.Key_Space, KEY.Key_Delete, KEY.Key_Left):
        image.key(key)
    image.name("first")
    image.button("create_chip")
    assert image.tab.element == "first/first_0"


# ---- 取り込み、減色、パレット


def test_import(image, tmp_path, monkeypatch):
    source = np.zeros((6, 10, 4), np.uint8)
    source[:, :5], source[:, 5:] = (255, 0, 0, 255), (0, 0, 255, 255)
    source[0, 0] = 1, 2, 3, 255
    file, root = tmp_path / "in.png", tmp_path / "cli"
    file.write_bytes(encode(source))
    shutil.copytree(image.gui.sandbox.root, root)
    monkeypatch.setattr(FileDialog, "getOpenFileName", lambda *args: (str(file), ""))
    seen = []

    def drive(dialog, editing=False):
        seen.append((dialog.accept_button.isEnabled(), dialog.note.text()))
        dialog.target.setText("new")
        dialog.mode.setCurrentIndex(dialog.mode.findData("resize"))
        dialog.reduce.setChecked(True)
        dialog.limit.setValue(2)
        seen.append((dialog.accept_button.isEnabled(), dialog.after.pixels.copy()))
        return True
    image.window.open_dialog = drive
    image.button("import_png")
    assert not seen[0][0] and "10×6 px" in seen[0][1] and "--" not in seen[0][1]
    assert seen[1][0] and image.tab.element == "grass/new" and np.array_equal(image.pixels, seen[1][1])
    result = execute(["import", "Demo", "--image", str(file), "--element", "grass/new", "--mode", "resize",
                      "--reduce-colors", "2", "--project", str(root)])
    assert result["success"], result
    image.key(KEY.Key_S, CTRL)
    assert tree(image.gui.sandbox.map) == tree(root / "Maps/Demo")
    file.write_bytes(b"x")
    image.button("import_png")
    assert len(seen) == 2 and not image.tab.session.dirty


def test_reduce(image):
    image.window.perform([dict(op="SetPixels", element="grass/grass_0", pixels=[
        [x, y, f"#FF{x * 30:02X}{y * 30:02X}00"] for x in range(8) for y in range(8)])])
    seen = []

    def drive(dialog, editing=False):
        dialog.source.setCurrentIndex(0)
        dialog.dithering.setCurrentIndex(dialog.dithering.findData("FloydSteinberg"))
        dialog.limit.setValue(3)
        dialog.target.setCurrentIndex(1)
        seen.append(dialog.after.pixels.copy())
        return True
    image.window.open_dialog = drive
    image.act("reduce_colors")
    assert np.array_equal(image.pixels, seen[0]) and image.studio.usage.text().startswith("使用色  3")


def test_palette_dialog(image, tmp_path, monkeypatch):
    gui, saved = image.gui, tmp_path / "out.json"

    def drive(dialog, editing=False):
        press = lambda name: gui.button(dialog.buttons[name])
        palette = lambda: image.data.palettes[dialog.name]
        names = lambda: [color["name"] for color in palette()["colors"]]
        dialog.show()
        assert dialog.name == "forest" and editing
        before = names()
        dialog.editor.show_color("#FF0A0000")
        press("add")
        assert palette()["colors"][-1]["color"] == "#FF0A0000" and dialog.place == len(before)
        dialog.color_name.setText("赤")
        dialog.editor.type_part(0, 250)
        press("replace")
        press("back")
        assert names() == before[:-1] + ["赤", before[-1]] and palette()["colors"][-2]["color"] == "#FFFA0000"
        dialog.editor.show_color("#FF0B0000")
        press("add")
        press("remove")
        assert names() == before[:-1] + ["赤", before[-1]]
        dialog.title.setText("森")
        dialog.title.editingFinished.emit()
        dialog.memo.setText("森の色")
        dialog.memo.editingFinished.emit()
        item = dialog.names.currentItem()
        assert (item.text(), item.toolTip()) == ("森", "ID: forest\n森の色") and palette()["memo"] == "森の色"
        image.pick(dialog.limit, 4)
        assert palette()["name"] == "森" and palette()["maxColors"] == 4
        monkeypatch.setattr(FileDialog, "getSaveFileName", lambda *args: (str(saved), ""))
        press("write")
        assert json.loads(saved.read_bytes()) == palette()
        for name, text in (("rename", "wood"), ("duplicate", "two"), ("create", "none"), ("extract", "used")):
            image.name(text)
            press(name)
            assert dialog.name == text, gui.asked[-1]
        assert image.studio.palette == "wood" and palette()["colors"][0]["color"] == "#FF00FF00"
        press("delete")
        assert "used" not in image.data.palettes
        monkeypatch.setattr(FileDialog, "getOpenFileName", lambda *args: (str(saved), ""))
        image.name("loaded")
        press("load")
        assert dialog.name == "loaded" and palette()["colors"] == image.data.palettes["wood"]["colors"]
        QTest.keyClick(dialog, KEY.Key_Z, CTRL)
        assert "loaded" not in image.data.palettes and dialog.name
        dialog.close()
        return True
    image.window.open_dialog = drive
    image.button("manage_palettes")
    assert image.studio.palette_box.currentData() == "wood"
    assert image.studio.palette_box.currentText() == "森" and image.studio.palette_box.toolTip() == "ID: wood\n森の色"
    while image.tab.session.undo_stack:
        image.key(KEY.Key_Z, CTRL)
    assert not image.tab.session.dirty


def test_real_dialogs_open_and_close(image):
    """差し替えずに、実際のダイアログを開いて閉じる。"""
    from PySide6.QtCore import QTimer
    for name, editing in (("manage_palettes", True), ("reduce_colors", False)):
        seen = []

        def close():
            dialog = QApplication.activeModalWidget()
            seen.append((type(dialog).__name__, image.window.asking))
            dialog.reject()
        QTimer.singleShot(100, close)
        image.act(name)
        assert len(seen) == 1 and bool(seen[0][1]) != editing


# ---- タイムライン


def test_keys(image):
    image.keys(("image", 10))
    assert image.tab.frame == 10 and image.table.chosen == {("image", 10)}
    value = image.tracks["image"][0]["value"]
    assert image.tab.element == f"{value.get('chipImage', 'grass')}/{value['element']}"
    QTest.mouseDClick(image.table, LEFT, NONE, image.table.center("rotation", 4))
    assert image.tracks["rotation"] == [dict(frame=4, value=0)]
    image.pick(image.timeline.angles, 90)
    assert image.tracks["rotation"] == [dict(frame=4, value=90)]
    image.keys(("rotation", 4), ("rotation", 7))
    assert frames(image, "rotation") == [7] and image.tab.frame == 7
    image.keys(("rotation", 7), ("rotation", 9), CTRL)
    assert frames(image, "rotation") == [7, 9] and image.table.chosen == {("rotation", 9)}
    # 重なる場所への移動は、確認してから上書きする。
    image.keys(("rotation", 9), ("rotation", 7))
    assert len(image.gui.asked) == 1 and frames(image, "rotation") == [7, 9]
    image.gui.answers = ["続ける"]
    image.keys(("rotation", 9), ("rotation", 7))
    assert frames(image, "rotation") == [7]
    image.keys(("color", 2))
    image.timeline.color.setText("#FF0000")
    image.timeline.color.editingFinished.emit()
    assert image.tracks["color"] == [dict(frame=2, value="#FFFF0000")]


def test_several_keys(image):
    for name, value in (("flipX", True), ("flipY", True)):
        image.window.perform([dict(op="SetKeys", chipImage="grass", id="wave", property=name,
                                   keys=[dict(frame=n, value=value) for n in (3, 5)])])
    image.keys(("flipX", 2), ("flipY", 6))
    assert image.table.chosen == {(name, n) for name in ("flipX", "flipY") for n in (3, 5)}
    # 左端で止まり、間隔を保ったまま動く。
    image.keys(("flipX", 5), ("flipX", 0))
    assert frames(image, "flipX") == frames(image, "flipY") == [0, 2] and len(image.tab.session.undo_stack) == 3
    image.keys(("flipX", 2), modifier=CTRL)
    assert len(image.table.chosen) == 3
    image.table.setFocus()
    image.key(KEY.Key_Delete, widget=image.table)
    assert frames(image, "flipY") == [] and frames(image, "flipX") == [2]
    image.keys(("image", 10), ("image", 12))
    image.keys(("image", 12), ("image", 14), release=False)
    image.key(KEY.Key_Escape, widget=image.table)
    QTest.mouseRelease(image.table, LEFT, NONE, image.table.center("image", 14))
    assert frames(image, "image") == [12, 15]


def test_animation_settings(image):
    timeline = image.timeline
    timeline.length.setValue(12)
    assert len(image.gui.asked) == 1 and timeline.length.value() == 20
    image.gui.answers = ["続ける"]
    timeline.length.setValue(12)
    assert frames(image, "image") == [10] and timeline.length.value() == 12
    timeline.rate.setValue(30)
    assert timeline.seconds.text() == "0.40 秒"
    image.name("idle")
    image.gui.button(timeline.buttons["create"])
    assert image.tab.animation == "idle" and timeline.length.value() == 60 and not timeline.deploy.isChecked()
    timeline.deploy.click()
    assert image.data.chips["grass"].definition["deployAnimation"] == "idle" and not timeline.buttons["delete"].isEnabled()
    timeline.deploy.click()
    assert "deployAnimation" not in image.data.chips["grass"].definition
    image.gui.button(timeline.buttons["delete"])
    assert image.tab.animation != "idle" and "idle" not in image.data.chips["grass"].animations
    timeline.choose("wave")
    image.name("wind")
    image.gui.button(timeline.buttons["rename"])
    assert image.tab.animation == "wind"


def test_playing_does_not_touch_the_preview(image):
    """試し再生をしても、マップのプレビューの時刻と、マップの内容は変わらない。"""
    image.tab.time = 123_456
    image.timeline.speed.setCurrentIndex(image.timeline.speed.count() - 1)
    image.key(KEY.Key_Space, widget=image.table)
    assert image.timeline.timer.isActive()
    seen = set()
    for _ in range(20):
        image.gui.qtbot.wait(30)
        seen.add(image.tab.frame)
    image.key(KEY.Key_Space, widget=image.table)
    assert len(seen) > 8 and max(seen) < 20 and not image.timeline.timer.isActive()
    assert image.tab.time == 123_456 and not image.tab.session.dirty
    image.timeline.seek(0)
    assert blob(image.timeline.view.pixels, "#FF00FF00").all()
    image.key(KEY.Key_Left, widget=image.table)
    assert image.tab.frame == 19
    image.key(KEY.Key_Right, widget=image.table)
    assert image.tab.frame == 0
    image.timeline.play_button.setChecked(True)
    image.window.set_mode("map")
    assert not image.timeline.timer.isActive()


# ---- 保存内容


def test_saved_files_match_the_cli(image, tmp_path):
    """ドット編集、減色、キー編集の結果が、CLI の apply と一致する。"""
    root = tmp_path / "cli"
    shutil.copytree(image.gui.sandbox.root, root)
    image.studio.use_color("#80FF0000")
    image.studio.checks["blend"].setChecked(True)
    image.drag((0, 0), (7, 4))
    image.key(KEY.Key_E)
    image.drag((2, 2), (2, 6))
    image.key(KEY.Key_O)
    image.drag((1, 1), (6, 6))

    def drive(dialog, editing=False):
        dialog.source.setCurrentIndex(0)
        dialog.limit.setValue(3)
        return True
    image.window.open_dialog = drive
    image.act("reduce_colors")
    image.keys(("image", 10), ("image", 8))
    image.keys(("flipY", 3))
    image.pick(image.timeline.flags, True)
    image.pick(image.studio.settings.rotation, 270)
    pixels = image.data.chips["grass"].elements["grass_0"]
    image.key(KEY.Key_S, CTRL)
    element = dict(element="grass/grass_0")
    paint = dict(element, color="#80FF0000", blend=True)
    key = dict(chipImage="grass", id="wave")
    file = tmp_path / "Operations.json"
    file.write_bytes(operations([
        dict(op="DrawLine", **{"from": [0, 0]}, to=[7, 4], **paint), dict(op="ErasePixels", rect=[2, 2, 1, 5], **element),
        dict(op="DrawEllipse", rect=[1, 1, 6, 6], **paint), dict(op="ReduceColors", elements=["grass/grass_0"], maxColors=3),
        dict(op="MoveKeys", property="image", frames=[10], delta=-2, **key),
        dict(op="SetKeys", property="flipY", keys=[dict(frame=3, value=True)], **key),
        dict(op="SetChipImage", id="grass", pose=dict(rotation=270))]))
    result = execute(["apply", "Demo", "--input", str(file), "--project", str(root)])
    assert result["success"], result
    assert tree(image.gui.sandbox.map) == tree(root / "Maps/Demo")
    saved = next((root / "Maps/Demo").rglob("grass_0.png"))
    with Image.open(saved) as picture:
        assert np.array_equal(np.array(picture.convert("RGBA")), pixels)


def test_undo_all(image):
    before = whole(image.data)
    image.drag((0, 0), (3, 3))
    QTest.mouseDClick(image.table, LEFT, NONE, image.table.center("visible", 4))
    image.name("other")
    image.button("duplicate_chip")
    after, count = whole(image.data), len(image.tab.session.undo_stack)
    assert count == 3
    for _ in range(count):
        image.key(KEY.Key_Z, CTRL)
    assert whole(image.data) == before
    for _ in range(count):
        image.key(KEY.Key_Y, CTRL)
    assert whole(image.data) == after


def test_editing_waits_for_other_sessions(image):
    """CLI が編集中なら、画像の編集を始めず、描きかけも残さない。"""
    with locking.editing(image.gui.sandbox.root, "CLI"):
        image.drag((0, 0), (3, 3))
        image.pick(image.studio.settings.rotation, 90)
    assert image.gui.asked and not image.tab.session.dirty and image.canvas.draft is None
    image.drag((0, 0), (3, 3))
    assert image.tab.session.dirty


def test_external_change_is_shown(image):
    """CLI で変えた画像が、開いている画像モードにも表示される。"""
    file = image.gui.sandbox.root / "Operations.json"
    file.write_bytes(operations([dict(op="SetPixels", element="grass/grass_0", pixels=[[5, 5, "#FF0000FF"]])]))
    assert image.gui.cli("apply", "Demo", "--input", file)["success"]
    image.window.check_outside()
    assert blob(image.pixels, "#FF0000FF").sum() == 1


def test_typing_is_not_taken_as_shortcuts(image):
    """入力欄では、ツールや再生のキーを文字として扱う。"""
    field = image.studio.settings.name
    field.setFocus()
    field.clear()
    QTest.keyClicks(field, "be gum")
    assert field.text() == "be gum" and image.canvas.tool == "pen" and not image.timeline.timer.isActive()
    image.key(KEY.Key_Return, widget=field)
    assert image.data.chips["grass"].definition["name"] == "be gum"


def test_animation_name_and_memo(image):
    timeline = image.studio.timeline
    image.studio.choose_chip("grass")
    image.gui.fields = [lambda fields: (fields["名前"].setText("ゆれる"), fields["説明"].setText("風でなびく"))]
    image.gui.button(timeline.buttons["describe"])
    animation = image.data.chips["grass"].animations["wave"]
    assert (animation["name"], animation["memo"]) == ("ゆれる", "風でなびく")
    assert timeline.names.currentText() == "ゆれる（ランタイム）" and timeline.names.currentData() == "wave"
    assert timeline.names.toolTip() == "ID: wave\n風でなびく"
