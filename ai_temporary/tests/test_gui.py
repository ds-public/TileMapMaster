"""GUI の操作。実際のマウスとキーの入力で確かめる。"""

import json
import shutil

import numpy as np
import pytest

pytest.importorskip("pytestqt")

from PySide6 import QtGui
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFocusEvent, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tile_map_master.adapters import locking, settings
from tile_map_master.application import managing
from tile_map_master.application.saving import create_project
from tile_map_master.application.session import whole
from tile_map_master.cli import execute
from tile_map_master.core.model import Layer
from tile_map_master.core.problem import Problem
from tile_map_master.core.rendering import Renderer, placement, scene_from_map
from tile_map_master.gui.canvas import stamp
from tile_map_master.gui.widgets import identity
from tile_map_master.gui.window import Window

from test_saving import operations, tree

LEFT, RIGHT, MIDDLE = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton
NONE, CTRL = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier


class Driver:
    """画面の操作と、確認への答え。"""

    def __init__(self, window, sandbox, qtbot):
        self.window, self.sandbox, self.qtbot = window, sandbox, qtbot
        self.asked = []
        self.answers = []
        self.fields = []
        window.ask = self.answer
        window.form = self.fill

    def answer(self, title, text, buttons, detail=""):
        self.asked.append((title, text))
        return buttons.index(self.answers.pop(0)) if self.answers else len(buttons) - 1

    def fill(self, title, rows, note="", accept="OK"):
        """fields の先頭の関数に入力欄を渡す。"""
        self.asked.append((title, note))
        if not self.fields:
            return False
        # 実際のダイアログと同じく、値を読み終えるまで入力欄を残す。
        self.kept = rows
        self.fields.pop(0)({label: widget for label, widget in rows})
        return True

    @property
    def tab(self):
        return self.window.tab

    @property
    def data(self):
        return self.window.tab.session.data

    def grid(self, layer=None):
        """配置を ID の一覧で返す。"""
        layer = self.data.layers[self.tab.layer if layer is None else layer]
        return [[self.data.names[v - 1] if v else "" for v in line] for line in layer.grid]

    def at(self, x, y):
        """セルの中央の、キャンバス上の位置。"""
        return (QPointF(self.window.canvas.box(x, y, 1, 1).center()) / self.window.devicePixelRatioF()).toPoint()

    def drag(self, *cells, button=LEFT, release=True):
        canvas = self.window.canvas
        QTest.mousePress(canvas, button, NONE, self.at(*cells[0]))
        for cell in cells[1:]:
            QTest.mouseMove(canvas, self.at(*cell))
            # offscreen では mouseMove に押下中のボタンが付かないことがあるため、直接知らせる。
            canvas.hover(*(n * canvas.devicePixelRatioF() for n in self.at(*cell).toTuple()), button == LEFT)
        if release:
            QTest.mouseRelease(canvas, button, NONE, self.at(*cells[-1]))

    def key(self, key, modifier=NONE, widget=None):
        if widget is None and not QApplication.activeModalWidget() and not self.window.isActiveWindow():
            # offscreen では、まれに窓が操作の対象から外れ、ショートカットが届かなくなる。
            self.window.activateWindow()
            QApplication.processEvents()
        QTest.keyClick(widget or self.window, key, modifier)

    def button(self, widget):
        assert widget.isEnabled(), widget.toolTip()
        QTest.mouseClick(widget, LEFT)

    def cli(self, *args):
        return execute([*map(str, args), "--project", str(self.sandbox.root)])


@pytest.fixture
def blank(qtbot, tmp_path, monkeypatch):
    window = Window()
    qtbot.addWidget(window)
    window.watch.stop()
    window.show()
    qtbot.waitExposed(window)
    yield window
    # 後始末で確認の画面を出さない。
    window.ask = lambda title, text, buttons, detail="": 1
    window.form = lambda *args, **options: True


@pytest.fixture
def gui(blank, sandbox, qtbot):
    driver = Driver(blank, sandbox, qtbot)
    blank.open_project(sandbox.root)
    blank.open_map("Demo")
    qtbot.wait(20)
    blank.select_layer(0)
    blank.pick_attribute("soil")
    return driver


def test_window_opens(blank):
    area = blank.screen().availableGeometry()
    assert blank.isVisible()
    # 仮想の画面は最小幅より狭いことがあり、その場合の大きさは環境による。
    if area.width() >= blank.minimumSizeHint().width():
        assert blank.width() == min(1600, area.width()) and blank.height() <= area.height()
    assert not blank.actions_["save"].isEnabled() and blank.actions_["save"].toolTip() == "未保存の変更がありません"
    # フル HD の画面を 150% に拡大した幅でも収まる。
    assert blank.minimumSizeHint().width() <= 1280


# ---- マップモードのツール


def test_pen_interpolates_and_is_one_step(gui):
    before = gui.data
    gui.key(Qt.Key.Key_B)
    gui.drag((0, 0), (5, 1))
    assert gui.grid()[:2] == [["soil"] * 3 + [""] * 3, [""] * 3 + ["soil"] * 3]
    assert len(gui.tab.session.undo_stack) == 1 and gui.window.lock_label.text() == "編集中"
    assert gui.window.tabs.tabText(1) == "● Demo"
    gui.key(Qt.Key.Key_Z, CTRL)
    assert whole(gui.data) == whole(before) and gui.window.lock_label.text() == "閲覧中"
    gui.key(Qt.Key.Key_Y, CTRL)
    gui.key(Qt.Key.Key_E)
    gui.drag((0, 0), (1, 0))
    assert gui.grid()[0] == ["", "", "soil", "", "", ""]


def test_drag_outside_of_the_layer(gui):
    gui.drag((-3, 0), (0, 0))
    assert gui.grid()[0] == ["soil"] + [""] * 5
    gui.drag((-3, 0), (-1, 0))
    assert len(gui.tab.session.undo_stack) == 1
    gui.key(Qt.Key.Key_U)
    gui.drag((4, -2), (9, 1))
    assert gui.grid()[0][3:] == gui.grid()[1][3:] == ["", "soil", "soil"]


def test_escape_cancels_stroke(gui):
    gui.drag((0, 0), (3, 0), release=False)
    assert gui.window.space.holding and gui.window.canvas.draft.any()
    gui.key(Qt.Key.Key_Escape, widget=gui.window.canvas)
    QTest.mouseRelease(gui.window.canvas, LEFT, NONE, gui.at(3, 0))
    assert not gui.tab.session.dirty and not gui.window.space.holding and gui.window.canvas.draft is None


def test_fill_pick_and_empty(gui):
    gui.key(Qt.Key.Key_G)
    gui.drag((0, 0))
    assert gui.grid()[1] == ["soil"] * 6
    QTest.mouseClick(gui.window.canvas, RIGHT, NONE, gui.at(4, 2))
    assert gui.tab.attribute == "grass" and gui.window.attribute_settings.name.text() == "草"
    gui.key(Qt.Key.Key_U)
    gui.drag((1, 1), (2, 0))
    assert gui.grid()[0] == gui.grid()[1] == ["soil", "grass", "grass", "soil", "soil", "soil"]
    gui.window.pick_attribute(None)
    gui.drag((0, 0), (5, 3))
    assert not any(any(line) for line in gui.grid())


def test_right_drag_moves_the_view(gui):
    """16 px 未満はクリック、一度でも超えたらドラッグ。"""
    canvas = gui.window.canvas
    origin, zoom = list(gui.tab.origin), gui.tab.zoom
    start = gui.at(4, 2)
    for button, distance, moved in ((RIGHT, 10, False), (RIGHT, 40, True), (MIDDLE, 5, True)):
        gui.tab.origin, gui.tab.attribute = list(origin), "soil"
        QTest.mousePress(canvas, button, NONE, start)
        QTest.mouseMove(canvas, start + QPoint(distance, 0))
        if canvas.pan_last == canvas.pan_from and moved:
            pytest.skip("この環境では、ドラッグ中の移動が届かない")
        QTest.mouseMove(canvas, start + QPoint(distance // 2, 0))
        QTest.mouseRelease(canvas, button, NONE, start)
        assert gui.tab.attribute == ("soil" if moved else "grass"), (button, distance)
        assert (gui.tab.origin != origin) == moved
    gui.tab.origin = list(origin)
    QTest.keyPress(canvas, Qt.Key.Key_Space)
    QTest.mousePress(canvas, LEFT, NONE, start)
    QTest.mouseMove(canvas, start + QPoint(zoom // 10, 0))
    QTest.mouseRelease(canvas, LEFT, NONE, start)
    QTest.keyRelease(canvas, Qt.Key.Key_Space)
    assert gui.tab.origin[0] == origin[0] - zoom // 10 * 100 / zoom * canvas.devicePixelRatioF()
    assert not gui.tab.session.dirty


def test_wheel_zooms_around_the_cursor(gui):
    canvas = gui.window.canvas
    canvas.set_zoom(100)
    point = gui.at(3, 1)
    cell = canvas.point(*(n * canvas.devicePixelRatioF() for n in point.toTuple()))
    for delta, zoom in ((120, 200), (120, 400), (120, 400), (-120, 200), (-120, 100), (-120, 50), (-120, 25), (-120, 25)):
        canvas.wheelEvent(QWheelEvent(QPointF(point), QPointF(point), QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                                      NONE, Qt.ScrollPhase.NoScrollPhase, False))
        assert gui.tab.zoom == zoom and gui.window.zoom_label.text() == f"{zoom}%"
        if zoom >= 100:
            assert canvas.point(*(n * canvas.devicePixelRatioF() for n in point.toTuple())) == cell


# ---- 選択と貼り付け


def test_copy_cut_and_paste(gui):
    gui.key(Qt.Key.Key_M)
    gui.drag((4, 2), (2, 3))
    assert gui.tab.selection == (2, 2, 3, 2)
    gui.key(Qt.Key.Key_X, CTRL)
    assert gui.grid()[2] == ["soil", "soil"] + [""] * 4 and gui.grid()[3] == ["soil", "soil", "", "", "", "soil"]
    gui.key(Qt.Key.Key_V, CTRL)
    canvas = gui.window.canvas
    assert canvas.floating[1:] == (2, 2) and len(gui.tab.session.undo_stack) == 1
    # 仮表示の間は、マップの内容を変えない。矢印キーとドラッグで動かす。
    gui.key(Qt.Key.Key_Up, widget=canvas)
    gui.drag((3, 2), (2, 1))
    assert canvas.floating[1:] == (1, 0) and not any(gui.grid()[0])
    gui.key(Qt.Key.Key_Return, widget=canvas)
    assert gui.grid()[0] == ["", "", "", "grass", "", ""] and gui.grid()[1] == ["", "soil", "soil", "soil", "", ""]
    assert gui.tab.selection == (1, 0, 3, 2) and len(gui.tab.session.undo_stack) == 2
    # はみ出した部分は捨てる。範囲外のクリックでも確定する。
    gui.key(Qt.Key.Key_V, CTRL)
    canvas.move_paste(4, -1)
    gui.drag((0, 3))
    assert gui.grid()[0] == ["", "", "", "grass", "soil", "soil"]
    gui.key(Qt.Key.Key_V, CTRL)
    gui.key(Qt.Key.Key_Escape, widget=canvas)
    assert canvas.floating is None and len(gui.tab.session.undo_stack) == 3


def test_skip_empty_and_other_layer(gui):
    gui.key(Qt.Key.Key_A, CTRL)
    assert gui.tab.selection == (0, 0, 6, 4) and gui.window.canvas.tool == "select"
    gui.key(Qt.Key.Key_C, CTRL)
    gui.window.select_layer(1)
    gui.window.perform([dict(op="FillRect", layer=1, rect=[0, 0, 3, 2], attribute="grass")])
    for skip, expected in ((True, [["grass"] * 3, ["soil", "soil", "grass"]]), (False, [[""] * 3, ["soil", "soil", ""]])):
        gui.window.checks["skip_empty"].setChecked(skip)
        gui.key(Qt.Key.Key_V, CTRL)
        gui.window.canvas.move_paste(0, -1)
        gui.key(Qt.Key.Key_Return, widget=gui.window.canvas)
        assert gui.grid() == expected
    gui.key(Qt.Key.Key_A, CTRL)
    gui.key(Qt.Key.Key_Delete)
    assert not any(map(any, gui.grid()))
    gui.key(Qt.Key.Key_D, CTRL)
    assert gui.tab.selection is None and not gui.window.actions_["copy"].isEnabled()


def test_paste_into_another_map(gui):
    assert gui.cli("create", "Other", "--width", 4, "--height", 4, "--colors", 16)["success"]
    gui.key(Qt.Key.Key_A, CTRL)
    gui.key(Qt.Key.Key_C, CTRL)
    gui.window.open_map("Other")
    gui.key(Qt.Key.Key_V, CTRL)
    assert "grass" in gui.asked[-1][1] and "soil" in gui.asked[-1][1] and gui.window.canvas.floating is None
    gui.window.perform([
        dict(op="CreateChipImage", id="a"), dict(op="CreateAttribute", id="soil", chipImage="a"),
        dict(op="CreateAttribute", id="aaa", chipImage="a"), dict(op="CreateAttribute", id="grass", chipImage="a")])
    gui.key(Qt.Key.Key_V, CTRL)
    gui.window.canvas.move_paste(0, 0)
    gui.key(Qt.Key.Key_Return, widget=gui.window.canvas)
    assert gui.grid()[2:] == [["soil", "soil", "", ""], ["soil"] * 4]


# ---- レイヤーと属性


def test_layer_list(gui):
    layers = gui.window.layers
    row = lambda n: n * 30 + 15
    QTest.mouseClick(layers, LEFT, NONE, QPoint(120, row(1)))
    assert gui.tab.layer == 1 and not gui.tab.session.dirty
    QTest.mouseClick(layers, LEFT, NONE, QPoint(46, row(0)))
    assert gui.tab.hidden == {0} and not gui.tab.session.dirty
    QTest.mouseClick(layers, LEFT, NONE, QPoint(20, row(1)))
    assert gui.data.definition["baseLayer"] == dict(number=1, width=3, height=2)
    # 並べ替えても、選択と表示設定は同じレイヤーに付いていく。
    QTest.mousePress(layers, LEFT, NONE, QPoint(120, row(1)))
    layers.pressed and setattr(layers, "target", 0)
    QTest.mouseRelease(layers, LEFT, NONE, QPoint(120, 2))
    assert gui.data.layers[0].definition["width"] == 3 and gui.tab.layer == 0 and gui.tab.hidden == {1}
    gui.key(Qt.Key.Key_Z, CTRL)
    assert gui.tab.layer == 1 and gui.tab.hidden == {0}
    QTest.mousePress(layers, LEFT, NONE, QPoint(120, row(0)))
    layers.target = 2
    gui.key(Qt.Key.Key_Escape, widget=layers)
    QTest.mouseRelease(layers, LEFT, NONE, QPoint(120, 60))
    assert gui.data.layers[0].definition["width"] == 6


def test_layer_buttons(gui):
    window = gui.window

    def fill(fields):
        fields["名前"].setText("雲"), fields["説明"].setText("奥の雲")
        fields["位置"].setCurrentIndex(0)
    gui.fields = [fill]
    gui.button(window.add_button)
    assert (gui.data.layers[0].definition["name"], gui.data.layers[0].definition["memo"]) == ("雲", "奥の雲") and gui.tab.layer == 0
    assert gui.data.definition["baseLayer"]["number"] == 1
    window.select_layer(1)
    gui.button(window.delete_button)
    assert "9 個" in gui.asked[-1][1] and len(gui.data.layers) == 3
    gui.answers = ["続ける"]
    gui.button(window.delete_button)
    assert len(gui.data.layers) == 2
    gui.key(Qt.Key.Key_Z, CTRL)
    window.select_layer(1)
    gui.fields = [lambda fields: next(box.setValue(2) for box in fields["幅と高さ"].findChildren(type(window.layer_settings.offset[0])))]
    gui.answers = ["続ける"]
    gui.button(window.resize_button)
    assert gui.data.layers[1].grid.shape == (4, 2) and gui.data.definition["baseLayer"]["width"] == 2
    for _ in range(5):
        window.perform([dict(op="AddLayer")])
    assert not window.add_button.isEnabled() and window.add_button.toolTip()


def test_layer_settings(gui):
    window, panel = gui.window, gui.window.layer_settings
    assert not panel.mode.isEnabled() and panel.note.isVisibleTo(panel)
    window.select_layer(1)
    assert panel.mode.isEnabled() and not panel.velocity[0].isEnabled() and panel.factor[0].isEnabled()
    panel.name.setFocus()
    QTest.keyClicks(panel.name, "Sky")
    # 入力中の欄は、保存の前に確定する。
    gui.key(Qt.Key.Key_S, CTRL)
    assert gui.sandbox.read("GridMaps/Layer_1.json")["name"] == "Sky"
    panel.memo.setFocus()
    QTest.keyClicks(panel.memo, "far")
    gui.key(Qt.Key.Key_S, CTRL)
    assert gui.sandbox.read("GridMaps/Layer_1.json")["memo"] == "far"
    # 名前の上では ID と説明を示す。レイヤーの ID は番号。
    window.layers.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, QPointF(120, 45), QPointF(120, 45), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, NONE))
    assert window.layers.toolTip() == panel.name.toolTip() == "ID: 1\nfar"
    panel.mode.setCurrentIndex(1)
    panel.mode.activated.emit(1)
    assert panel.velocity[0].isEnabled() and not panel.factor[0].isEnabled()
    panel.velocity[0].setValue(-12.25)
    panel.offset[1].setValue(5)
    panel.pivot[0].setValue(0.1)
    panel.repeat[0].setCurrentIndex(2)
    panel.repeat[0].activated.emit(2)
    scroll = gui.data.layers[1].definition["scroll"]
    assert json.loads(json.dumps(scroll, default=float)) == dict(
        mode="Auto", offset=dict(x=0, y=5), velocity=dict(x=-12.25, y=0), factor=dict(x=1, y=1), repeat=dict(x=False))
    count = len(gui.tab.session.undo_stack)
    window.refresh()
    assert len(gui.tab.session.undo_stack) == count
    gui.key(Qt.Key.Key_Z, CTRL)
    assert panel.repeat[0].currentData() is None and panel.pivot[0].text() == "0.1"


def test_attributes(gui):
    window, panel = gui.window, gui.window.attribute_settings
    gui.fields = [lambda fields: (fields["ID"].setText("rock"), fields["名前"].setText("岩"))]
    gui.button(window.attribute_buttons["create"])
    assert gui.tab.attribute == "rock" and gui.data.attributes["rock"]["chipImage"] == "soil"
    panel.shape.setCurrentIndex(1)
    panel.shape.activated.emit(1)
    assert gui.data.attributes["rock"]["collision"] == dict(shape="Rectangle", x=0, y=0, width=8, height=8)
    panel.numbers.setText("0 4 8 4")
    panel.numbers.editingFinished.emit()
    assert gui.data.attributes["rock"]["collision"]["y"] == 4
    panel.numbers.setText("0 4 8 9")
    panel.numbers.editingFinished.emit()
    assert "範囲外" in gui.asked[-1][1] and panel.numbers.text() == "0 4 8 4"
    panel.add()
    panel.strings.item(0).setText("ground")
    gui.qtbot.waitUntil(lambda: gui.data.attributes["rock"].get("strings") == ["ground"])
    panel.add()
    panel.shift(-1)
    assert gui.data.attributes["rock"]["strings"] == ["", "ground"]
    panel.remove()
    gui.fields = [lambda fields: fields["新しい ID"].setText("stone")]
    gui.button(window.attribute_buttons["rename"])
    assert gui.tab.attribute == "stone" and gui.data.attributes["stone"]["strings"] == ["ground"]
    gui.button(window.attribute_buttons["delete"])
    assert "stone" not in gui.data.attributes, gui.asked[-1]
    assert gui.tab.attribute is None
    window.pick_attribute("soil")
    gui.button(window.attribute_buttons["delete"])
    assert "参照されています" in gui.asked[-1][1]
    for _ in range(len(gui.tab.session.undo_stack)):
        gui.key(Qt.Key.Key_Z, CTRL)
    assert not gui.tab.session.dirty


def test_collision_is_edited_by_dragging(gui):
    window, view = gui.window, gui.window.attribute_settings.view
    window.attribute_settings.resize(300, 600)

    def move(number, target):
        view.grabbed, view.start = number, view.collision
        place = view.place(target)

        class Event:
            position = staticmethod(lambda: place + QPointF(2, -2))
        view.mouseMoveEvent(Event)
        view.mouseReleaseEvent(Event)
    move(0, (3, 4))
    assert gui.data.attributes["soil"]["collision"] == dict(shape="Rectangle", x=3, y=4, width=5, height=4)
    window.perform([dict(op="SetAttribute", id="soil", collision=dict(shape="Polygon", points=[[0, 8], [8, 0], [8, 8]]))])
    QTest.mouseDClick(view, LEFT, NONE, view.place((4, 8)).toPoint())
    assert len(gui.data.attributes["soil"]["collision"]["points"]) == 3 and gui.asked  # 一直線上の頂点は受け付けない
    window.perform([dict(op="SetAttribute", id="soil", collision=dict(shape="Polygon", points=[[0, 8], [0, 0], [8, 0], [8, 8]]))])
    QTest.mouseClick(view, RIGHT, NONE, view.place((0, 0)).toPoint())
    assert sorted(map(tuple, gui.data.attributes["soil"]["collision"]["points"])) == [(0, 8), (8, 0), (8, 8)]


def test_names_and_tips(gui):
    """一覧と選択欄には名前だけを示し、ID、番号、説明は TIPS に出す。"""
    window, panel = gui.window, gui.window.attribute_settings
    tip = Qt.ItemDataRole.ToolTipRole
    window.pick_attribute("grass")
    panel.memo.setFocus()
    QTest.keyClicks(panel.memo, "be gum")
    # 入力中の説明も、保存の前に確定する。
    gui.key(Qt.Key.Key_S, CTRL)
    assert gui.sandbox.read("Attributes/grass.json")["memo"] == "be gum"
    window.perform([dict(op="SetAttribute", id="grass", memo="歩ける地面\n<b>下は土</b>"),
                    dict(op="SetChipImage", id="soil", name="土の絵", memo="絵の説明")])
    model = window.attributes.model
    shown = {model.index(n).data(): model.index(n).data(tip) for n in range(model.rowCount())}
    # 名前がなければ ID を、説明がなければ ID だけを示す。
    assert shown == {"空セル（消去）": "空セル（消去）", "草": "ID: grass\n番号: 2\n歩ける地面\n<b>下は土</b>", "soil": "ID: soil\n番号: 1"}
    assert not QtGui.Qt.mightBeRichText(shown["草"])
    assert panel.name.text() == "草" and panel.name.toolTip() == shown["草"] and panel.memo.text() == "歩ける地面\n<b>下は土</b>"
    window.attributes.search.setText("歩ける")
    assert [name for name, *_ in model.entries] == [None, "grass"]
    window.pick_attribute("soil")
    assert panel.image.currentText() == "土の絵" and panel.image.toolTip() == "ID: soil\n絵の説明"
    panel.image.setCurrentIndex(panel.image.findText("grass"))
    panel.image.activated.emit(panel.image.currentIndex())
    assert gui.data.attributes["soil"]["chipImage"] == "grass"


def test_long_memo_is_folded(gui):
    lines = identity("a", dict(memo="長い説明" * 250)).splitlines()
    assert lines[0] == "ID: a" and lines[-1] == "…" and len(lines) == 14 and max(map(len, lines)) == 48


def test_search(gui):
    catalog = gui.window.attributes
    catalog.search.setText("草")
    assert [name for name, *_ in catalog.model.entries] == [None, "grass"]
    assert gui.tab.attribute == "soil"
    catalog.view.setCurrentIndex(catalog.model.index(1))
    assert gui.tab.attribute == "grass"


# ---- 表示


def shot(widget):
    """画面に出る画素。"""
    image = widget.grab().toImage().convertToFormat(widget.grab().toImage().Format.Format_RGBA8888)
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).copy()


def test_canvas_shows_every_pixel(gui):
    """期待値は、チップを 1 枚ずつ並べて作る。"""
    window, canvas = gui.window, gui.window.canvas
    gui.window.checks["show_grid"].setChecked(False)
    canvas.cell = None
    layer = gui.data.layers[0].grid
    tiles = {0: np.zeros((8, 8, 4), np.uint8)} | {
        number: np.array(gui.data.chips[gui.data.attributes[name]["chipImage"]].elements[f"{name}_0"])
        for number, name in enumerate(gui.data.names, 1)}
    sheet = np.concatenate([np.concatenate([tiles[v] for v in line], 1) for line in layer])
    sheet[..., 3] = 255
    for zoom in (400, 200, 100, 50, 25):
        canvas.set_zoom(zoom)
        gui.tab.origin = [0, 0]
        seen = shot(canvas)
        expected = sheet.repeat(zoom // 100, 0).repeat(zoom // 100, 1) if zoom >= 100 else \
            sheet[50 // zoom::100 // zoom, 50 // zoom::100 // zoom]
        height, width = expected.shape[:2]
        assert np.array_equal(seen[:height, :width], expected), zoom


def test_invisible_chips_are_marked(gui):
    gui.window.perform([dict(op="SetChipImage", id="grass", pose=dict(visible=False))])
    assert gui.window.canvas.tile("grass").any()
    gui.window.preview.tab = gui.tab
    gui.window.preview.prepare()


def test_collision_stamp():
    pixels = stamp(dict(shape="Rectangle", x=2, y=3, width=4, height=5), 8)
    assert (pixels[..., 3] > 0).nonzero()[0].min() == 3 and (pixels[..., 3] > 0).sum() == 20
    assert not stamp(dict(shape="None"), 8).any()
    assert 24 <= (stamp(dict(shape="Polygon", points=[[0, 8], [8, 0], [8, 8]]), 8)[..., 3] > 0).sum() <= 36


def test_whole_view(gui):
    """全レイヤーを、カメラが原点のときのゲームと同じ重なり方で表示する。その間は配置を変えられない。"""
    window, canvas = gui.window, gui.window.canvas
    for pivot in (dict(x=0, y=1), dict(x=0.5, y=0.5)):
        window.perform([dict(op="SetLayer", layer=0, pivot=pivot, offset=dict(x=5, y=-3))])
    window.checks["show_grid"].setChecked(False)
    window.select_layer(0)
    gui.tab.origin = [-3, 2]
    before = gui.tab.origin
    window.scope.setCurrentIndex(1)
    window.scope.activated.emit(1)
    assert gui.tab.whole and not canvas.reveal()
    base = gui.data.layers[gui.data.definition["baseLayer"]["number"]]
    rows, columns = base.grid.shape
    size = gui.data.definition["chipSize"]
    for zoom in (100, 200, 50):
        gui.tab.zoom, gui.tab.origin = zoom, [0, 0]
        seen = shot(canvas)
        # 基準レイヤーがちょうど収まるビューポートなら、左上がそろう。
        expected = Renderer(scene_from_map(gui.data)).draw((columns * size, rows * size), zoom=zoom)
        height, width = expected.shape[:2]
        assert np.array_equal(seen[1:height, 1:width], expected[1:, 1:]), zoom
    # 選択レイヤーも、非表示にできる。
    everything = canvas.render(200, 120).copy()
    for number in gui.data.layers:
        window.toggle_layer(number)
    assert not np.array_equal(canvas.render(200, 120), everything) and not canvas.render(200, 120)[..., :3].any()
    for number in gui.data.layers:
        window.toggle_layer(number)
    grid, stack = gui.grid(), len(gui.tab.session.undo_stack)
    gui.drag((0, 0), (3, 0))
    gui.key(Qt.Key.Key_A, CTRL)
    assert gui.grid() == grid and len(gui.tab.session.undo_stack) == stack and gui.tab.selection is None
    assert not window.tool_buttons["pen"].isEnabled() and "全レイヤー" in window.actions_["tool_pen"].toolTip()
    gui.tab.zoom = 100
    window.set_whole(False)
    window.set_whole(True)
    window.set_whole(False)
    assert window.tool_buttons["pen"].isEnabled()
    gui.tab.origin = list(before)
    window.set_whole(True)
    window.set_whole(False)
    assert gui.tab.origin == before
    gui.drag((0, 0))
    assert len(gui.tab.session.undo_stack) == stack + 1


def test_preview_matches_the_renderer(gui):
    """未保存の変更も含めて、CLI と同じ描画結果を、選んだ倍率で中央に表示する。"""
    window, player, preview = gui.window, gui.window.player, gui.window.preview
    gui.drag((0, 0), (5, 0))
    gui.key(Qt.Key.Key_F3)
    # 主画面に属する窓にして、つねに手前に出す。モードは変わらない。
    assert player.isVisible() and player.isWindow() and player.parentWidget() is window and window.mode == "map"
    assert not player.isModal() and preview.playing
    player.play.setChecked(False)
    player.map.setChecked(False)
    window.perform([dict(op="SetMap", screen=dict(width=32, height=18))])
    gui.tab.camera, gui.tab.time = [7, -3], 1_600_000
    expected = Renderer(scene_from_map(gui.data)).draw((32, 18), (7, -3), 1_600_000)
    width, height = preview.extent()
    for zoom in (1, 2, 3):
        player.choose_zoom(zoom)
        area = preview.area(32, 18)
        assert (area.width(), area.height()) == (32 * zoom, 18 * zoom)
        assert (area.left(), area.top()) == ((width - area.width()) // 2, (height - area.height()) // 2)
        seen = shot(preview)[:height, :width].copy()
        inside = seen[area.top():area.bottom() + 1, area.left():area.right() + 1]
        assert np.array_equal(inside, expected.repeat(zoom, 0).repeat(zoom, 1))
        inside[..., :3] = 0
        assert not seen[..., :3].any()
    player.choose_zoom(0)
    area = preview.area(32, 18)
    assert area.width() == width or area.height() == height
    assert abs(area.width() / area.height() - 32 / 18) < 0.02 and area.width() <= width and area.height() <= height
    player.change_view(1)
    dots, place = Renderer(scene_from_map(gui.data)).dots(), preview.area(*Renderer(scene_from_map(gui.data)).dots().shape[1::-1])
    seen = shot(preview)
    assert np.array_equal(seen[place.top():place.bottom() + 1, place.left():place.right() + 1], dots)
    assert not player.zoom.isEnabled()


def test_preview_zoom_that_does_not_fit(gui):
    window, player, preview = gui.window, gui.window.player, gui.window.preview
    player.resize(900, 600)
    window.show_preview()
    player.choose_zoom(4)
    assert settings.preview_zoom() == 4 and preview.scale == preview.largest() < 4
    assert not player.zoom.model().item(4).isEnabled() and player.zoom.currentData() == preview.scale
    player.set_screen(64, 36)
    assert preview.scale == player.zoom.currentData() == 4 and player.zoom.model().item(4).isEnabled()
    player.turn(-1)
    assert preview.scale == 3
    settings.save(previewZoom=9, previewSpeed="x")
    assert settings.preview_zoom() == 0 and settings.preview_speed() == 120


def test_preview_keys_scroll_layers(gui, monkeypatch):
    """矢印と WASD で動く。レイヤーは係数の分だけ、自動移動のレイヤーは時刻の分だけ動く。"""
    from tile_map_master.gui import preview as module
    clock = [100.0]
    monkeypatch.setattr(module.time, "perf_counter", lambda: clock[0])
    window, player, preview = gui.window, gui.window.player, gui.window.preview
    window.show_preview()
    player.play.setChecked(False)
    player.set_screen(16, 10)
    player.speed.setValue(100)
    assert settings.preview_speed() == 100
    key = Qt.Key
    for keys, moved in (((key.Key_Right,), (5, 0)), ((key.Key_D, key.Key_Right), (5, 0)), ((key.Key_A,), (-5, 0)),
                        ((key.Key_W,), (0, 5)), ((key.Key_Down, key.Key_Left), (-5, -5)), ((key.Key_S, key.Key_Up), (0, 0))):
        player.canvas.home()
        for one in keys:
            QTest.keyPress(preview, one)
        clock[0] += 0.05
        for one in keys:
            QTest.keyRelease(preview, one)
        assert np.allclose(np.add(gui.tab.camera, gui.tab.remainder), moved, atol=1e-6), keys
    assert not preview.held and gui.window.canvas.tab.origin is not None
    # 押したまま窓を離れたら止まる。長く止まっても飛ばない。
    preview.home()
    QTest.keyPress(preview, key.Key_D)
    clock[0] += 60
    preview.step(clock[0])
    assert gui.tab.camera[0] == 10
    QApplication.sendEvent(preview, QFocusEvent(QEvent.Type.FocusOut))
    clock[0] += 0.05
    preview.step(clock[0])
    assert gui.tab.camera[0] == 10
    data = gui.data
    back = next(n for n in data.layers if n != data.definition["baseLayer"]["number"])
    window.perform([dict(op="SetLayer", layer=back, mode="Follow", factor=dict(x=0.5, y=0.5))])
    preview.prepare()
    scene = preview.renderer.scene

    def left(number, camera, time=0):
        return placement(scene.layers[number], number == scene.base, scene.size, (384, 216), camera, time)[0][0]
    assert left(scene.base, (0, 0)) - left(scene.base, (40, 0)) == 40 and left(back, (0, 0)) - left(back, (40, 0)) == 20
    window.perform([dict(op="SetLayer", layer=back, mode="Auto", velocity=dict(x=-8, y=0))])
    preview.prepare()
    assert left(back, (40, 0), 2_000_000) - left(back, (0, 0)) == -16


def test_preview_camera_and_time(gui):
    window, player, preview = gui.window, gui.window.player, gui.window.preview
    window.show_preview()
    player.play.setChecked(False)
    gui.tab.time = 0
    player.set_screen(16, 10)
    preview.scale = 4
    for _ in range(3):
        preview.pan(2, 2)
    # 4 倍では 6 px の移動が 1.5 px に当たる。端数は繰り越す。
    assert gui.tab.camera == [-1, 1] and gui.tab.remainder == [-0.5, 0.5]
    preview.pan(2, 2)
    assert gui.tab.camera == [-2, 2]
    preview.home()
    assert gui.tab.camera == [0, 0]
    player.play.setChecked(True)
    gui.qtbot.wait(120)
    player.play.setChecked(False)
    stopped = gui.tab.time
    assert 80_000 < stopped < 1_000_000
    gui.qtbot.wait(30)
    assert preview.now() == stopped
    # 主画面で編集しても、開いたまま動き続ける。Esc で閉じると止まる。
    player.play.setChecked(True)
    window.set_mode("image")
    window.set_mode("map")
    gui.drag((0, 0))
    assert preview.playing and player.isVisible()
    QTest.keyClick(preview, Qt.Key.Key_Escape)
    assert not preview.playing and not player.isVisible()
    player.set_screen(320, 180)
    assert gui.data.editor["screen"] == dict(width=320, height=180) and gui.tab.session.dirty
    window.show_preview()
    window.tabs.setCurrentIndex(0)
    assert not player.isVisible() and not preview.playing


def test_preview_stays_inside_the_base_layer(gui):
    window, player, preview = gui.window, gui.window.player, gui.window.preview
    window.show_preview()
    player.play.setChecked(False)
    player.set_screen(32, 18)
    preview.limit()
    scene = preview.renderer.scene
    base = scene.layers[scene.base]
    size = [count * scene.size for count in base.grid.shape[::-1]]

    def place():
        return [start for start, _ in placement(base, True, scene.size, preview.screen_size(), gui.tab.camera, 0)]
    for move, expected in (((-9999, 9999), (0, 0)), ((9999, -9999), (32 - size[0], 18 - size[1]))):
        preview.move_camera(*move)
        assert place() == list(expected) and gui.tab.remainder == [0, 0]
        cursor, area = preview.map_cursor(), preview.map_area()
        ends = (cursor.left() - area.x(), cursor.top() - area.y()) if move[0] < 0 else \
            (cursor.right() - area.x() - area.width(), cursor.bottom() - area.y() - area.height())
        assert np.allclose(ends, 0, atol=1e-6)
    # 端で止まった後は、すぐに戻れる。
    preview.move_camera(-1, 1)
    assert place() == [33 - size[0], 19 - size[1]]
    # 画面のほうが広ければ動かない。解像度を変えたときも収め直す。
    player.set_screen(size[0] + 40, 18)
    preview.limit()
    fixed = gui.tab.camera[0]
    preview.move_camera(50, 0)
    assert gui.tab.camera[0] == fixed and 0 <= place()[0] <= 40
    player.change_view(1)
    preview.move_camera(5000, 5000)
    preview.limit()
    assert gui.tab.dots_offset == [0, 0]
    assert not player.map.isEnabled()


def test_preview_map(gui):
    window, player, preview = gui.window, gui.window.player, gui.window.preview
    window.show_preview()
    player.play.setChecked(False)
    preview.limit()
    area = preview.map_area()
    assert area.right() < preview.extent()[0] and area.center().x() > preview.extent()[0] / 2 > area.width()
    shown = shot(preview).copy()
    player.map.setChecked(False)
    assert not settings.preview_map()
    hidden = shot(preview).copy()
    changed = np.argwhere((shown != hidden).any(axis=2))
    assert area.width() <= preview.extent()[0] / 8 + 1 and area.height() <= preview.extent()[1] / 8 + 1
    assert len(changed) and changed[:, 1].min() >= area.left() - 4 and changed[:, 0].max() <= area.bottom() + 4
    player.map.setChecked(True)
    shot(preview)
    before = preview.map_image
    shot(preview)
    assert preview.map_image is before
    gui.drag((0, 0), (5, 0))
    shot(preview)
    assert preview.map_image is not before


def test_preview_closes_for_ai(gui):
    from tile_map_master.adapters import work
    gui.window.show_preview()
    gui.window.work_lock.suspend(work.Work())
    assert not gui.window.player.isVisible()


def test_layer_is_shown_after_selecting(gui):
    canvas = gui.window.canvas
    gui.tab.origin = [5000, 5000]
    gui.window.select_layer(1)
    assert canvas.point(*(n / 2 for n in canvas.extent()))[0] in (1, 2)


# ---- 保存とプロジェクト


def test_gui_and_cli_make_the_same_map(gui, tmp_path):
    root = tmp_path / "cli"
    shutil.copytree(gui.sandbox.root, root)
    gui.drag((0, 0), (5, 1))
    gui.key(Qt.Key.Key_U)
    gui.window.pick_attribute("grass")
    gui.drag((1, 2), (3, 3))
    gui.window.select_layer(1)
    gui.window.layer_settings.pivot[0].setValue(0.3)
    gui.window.layer_settings.factor[1].setValue(1.5)
    gui.key(Qt.Key.Key_S, CTRL)
    assert not gui.tab.session.dirty and gui.window.lock_label.text() == "閲覧中"
    file = tmp_path / "Operations.json"
    file.write_text('{"type":"Operations","formatVersion":1,"operations":['
                    '{"op":"SetCells","layer":0,"attribute":"soil","cells":[[0,0],[1,0],[2,0],[3,1],[4,1],[5,1]]},'
                    '{"op":"FillRect","layer":0,"rect":[1,2,3,2],"attribute":"grass"},'
                    '{"op":"SetLayer","layer":1,"pivot":{"x":0.30,"y":0.5},"factor":{"x":1,"y":1.500}}]}', "utf-8")
    assert execute(["apply", "Demo", "--input", str(file), "--project", str(root)])["success"]
    assert tree(gui.sandbox.map) == tree(root / "Maps/Demo")


def test_locked_by_another_session(gui):
    with locking.editing(gui.sandbox.root, "CLI"):
        gui.drag((0, 0), (2, 0))
        assert "CLIが編集中" in gui.asked[-1][1] and gui.window.canvas.draft is None and not gui.tab.session.dirty
        gui.answers = ["再試行"]
        gui.drag((0, 0))
        assert len(gui.asked) == 3
    gui.drag((0, 0))
    assert gui.tab.session.dirty


def test_outside_changes_are_reloaded(gui, tmp_path):
    window = gui.window
    file = tmp_path / "Operations.json"
    file.write_bytes(operations([dict(op="DeleteLayer", layer=1), dict(op="SetMap", displayName="CLI")]))
    window.select_layer(1)
    gui.tab.zoom, gui.tab.camera = 400, [5, 5]
    assert gui.cli("apply", "Demo", "--input", file)["success"]
    window.check_outside()
    assert gui.data.definition["displayName"] == "CLI" and gui.tab.layer == 0
    assert (gui.tab.zoom, gui.tab.camera) == (400, [5, 5]) and "読み直しました" in window.statusBar().currentMessage()
    # 監視より先に編集を始めても、古い内容へは書き込まない。
    file.write_bytes(operations([dict(op="SetMap", displayName="2")]))
    assert gui.cli("apply", "Demo", "--input", file)["success"]
    gui.drag((0, 0))
    assert gui.data.definition["displayName"] == "2" and not gui.tab.session.dirty
    gui.drag((0, 0))
    assert gui.tab.session.dirty and gui.cli("apply", "Demo", "--input", file)["exitCode"] == 5
    gui.key(Qt.Key.Key_Z, CTRL)
    assert gui.cli("delete", "Demo", "--confirm")["success"]
    window.check_outside()
    assert window.tab is None and not window.opened and "削除されたか" in gui.asked[-1][1]


@pytest.mark.parametrize("answer", ["読み直す", "上書き保存", "キャンセル"])
def test_changed_while_dirty(gui, answer):
    gui.drag((0, 0))
    gui.sandbox.change("Attributes/grass.json", name="外部")
    gui.answers = [answer]
    gui.key(Qt.Key.Key_S, CTRL)
    changed = gui.sandbox.read("Attributes/grass.json")["name"] == "外部"
    assert changed == (answer != "上書き保存") and gui.tab.session.dirty == (answer == "キャンセル")
    assert gui.grid()[0][0] == ("" if answer == "読み直す" else "soil")
    assert gui.cli("autosaves")["data"]["count"] == (answer == "読み直す")


@pytest.mark.parametrize("answer", ["保存", "破棄", "キャンセル"])
def test_closing_dirty_tab(gui, answer):
    before = tree(gui.sandbox.map)
    gui.drag((0, 0))
    gui.answers = [answer]
    gui.key(Qt.Key.Key_W, CTRL)
    assert bool(gui.window.opened) == (answer == "キャンセル") == gui.window.space.holding
    assert (tree(gui.sandbox.map) != before) == (answer == "保存")


def test_quit_with_several_maps(gui):
    window = gui.window
    assert gui.cli("duplicate", "Demo", "--to", "Other")["success"]
    gui.drag((0, 0))
    window.open_map("Other")
    window.perform([dict(op="SetMap", displayName="2")])
    assert not window.close() and len(window.opened) == 2
    gui.fields = [lambda fields: fields[""].item(0).setCheckState(Qt.CheckState.Unchecked)]
    assert window.close()
    assert gui.cli("history", "Demo")["data"]["count"] == 0 and gui.cli("history", "Other")["data"]["count"] == 1
    assert gui.cli("info", "Other")["data"]["displayName"] == "2"


def test_projects_and_maps(blank, sandbox, qtbot, tmp_path, monkeypatch):
    gui = Driver(blank, sandbox, qtbot)
    create_project(tmp_path / "new", 16, "新作")
    monkeypatch.setattr("tile_map_master.gui.start.choose", lambda parent, **options: tmp_path / "new")
    blank.home.requested.emit("open")
    assert blank.space.project.definition["chipSize"] == 16 and settings.recent() == [str(tmp_path / "new")]
    assert blank.windowTitle().startswith("新作　TileMapMaster")
    gui.fields = [lambda fields: fields["ID"].setText("a/b")]
    blank.home.requested.emit("create_map")
    assert "ID は" in gui.asked[-1][1]
    gui.fields = [lambda fields: fields["ID"].setText("first")]
    blank.home.requested.emit("create_map")
    assert gui.tab.session.name == "first" and gui.data.layers[0].grid.shape == (27, 48)
    assert not blank.attribute_buttons["create"].isEnabled()
    blank.tabs.setCurrentIndex(0)
    blank.home.maps.setCurrentRow(0)
    gui.fields = [lambda fields: fields["新しい ID"].setText("copy")]
    blank.home.requested.emit("duplicate_map")
    gui.fields = [lambda fields: fields["新しい ID"].setText("renamed")]
    blank.home.requested.emit("rename_map")
    assert blank.space.project.maps() == ["copy", "renamed"] and [t.session.name for t in blank.opened] == ["renamed"]
    blank.perform([dict(op="SetMap", displayName="x")])
    blank.tabs.setCurrentIndex(0)
    blank.home.maps.setCurrentRow(1)
    gui.answers = ["削除"]
    blank.home.requested.emit("delete_map")
    assert "未保存" in gui.asked[-1][1] and len(blank.space.project.maps()) == 2
    blank.opened[0].session.undo()
    gui.answers = ["削除"]
    blank.home.requested.emit("delete_map")
    assert blank.space.project.maps() == ["copy"] and not blank.opened
    blank.open_project(sandbox.root)
    assert settings.recent() == [str(sandbox.root), str(tmp_path / "new")]


def test_broken_project_and_map(gui, tmp_path):
    gui.window.guard(lambda: gui.window.open_project(tmp_path))
    assert gui.asked[-1][0] == "エラー" and gui.window.space.project.root == gui.sandbox.root
    assert gui.cli("duplicate", "Demo", "--to", "Broken")["success"]
    (gui.sandbox.root / "Maps/Broken/Attributes/soil.json").write_bytes(b"{")
    gui.window.tabs.setCurrentIndex(0)
    assert gui.window.home.maps.count() == 2
    gui.window.home.map_chosen.emit("Broken")
    assert "Attributes/soil.json" in gui.asked[-1][1] and len(gui.window.opened) == 1


@pytest.mark.parametrize("tool", ["pen", "rect", "fill"])
def test_drawing_on_a_deleted_map(gui, tool):
    """監視が気付く前に描き始めても、閉じたマップを触らない。"""
    gui.window.set_tool(tool)
    assert gui.cli("delete", "Demo", "--confirm")["success"]
    canvas, start, end = gui.window.canvas, gui.at(0, 0), gui.at(1, 1)
    QTest.mousePress(canvas, LEFT, NONE, start)
    QTest.mouseMove(canvas, end)
    QTest.mouseRelease(canvas, LEFT, NONE, end)
    QTest.mouseClick(canvas, RIGHT, NONE, end)
    gui.key(Qt.Key.Key_Escape, widget=canvas)
    assert gui.window.tab is None and "削除されたか" in gui.asked[-1][1] and not gui.window.space.holding


def test_unexpected_error_is_shown(gui, capsys):
    gui.drag((0, 0))
    gui.window.unexpected(OSError, OSError("disk"), None)
    assert "OSError: disk" in gui.asked[-1][1] and gui.tab.session.dirty and "disk" in capsys.readouterr().err


def test_work_blocks_editing(gui):
    """作業スレッドの実行中は、キー操作も受け付けない。"""
    import time
    from PySide6.QtCore import QTimer
    seen = []
    QTimer.singleShot(50, lambda: (gui.key(Qt.Key.Key_F3), seen.append((gui.window.player.isVisible(), gui.window.busy))))
    assert gui.window.work("試験", lambda: time.sleep(0.3) or 5) == 5
    assert seen == [(False, True)] and not gui.window.busy
    with pytest.raises(ZeroDivisionError):
        gui.window.work("試験", lambda: 1 // 0)
    assert gui.window.centralWidget().isEnabled()


# ---- 最後に開いていたマップ


def test_last_map_is_opened(gui):
    window, project = gui.window, gui.window.space.project
    root = project.root
    for name in ("Second", "Third"):
        window.home.maps.setCurrentRow(0)
        window.manage(lambda: managing.duplicate(project, "Demo", name, []))
        window.open_map(name)
    window.open_map("Second")
    assert settings.last_map(root) == "Second"

    def start():
        window.drop_all()
        assert window.tab is None
        window.open_project(root)
        return window.tab and window.tab.session.name
    # 閉じる途中や、一覧の表示では変わらない。
    assert start() == "Second" and len(window.opened) == 1
    window.tabs.setCurrentIndex(0)
    assert settings.last_map(root) == "Second"
    # 閉じたまま名前を変えても追う。
    window.drop_all()
    window.replace_map("Second", "Renamed")
    assert start() == "Renamed"
    # なくなっていて、選べるものが複数あれば、一覧を出す。
    window.drop_all()
    window.replace_map("Renamed", None)
    assert start() is None and window.pages.currentWidget() is window.home
    window.replace_map("Third", None)
    assert start() == "Demo"
    settings.save(lastMaps=[1])
    assert settings.last_map(root) is None


def test_broken_last_map_shows_the_list(gui, monkeypatch):
    window, root = gui.window, gui.window.space.project.root
    window.drop_all()
    seen = []
    monkeypatch.setattr(window, "report", lambda problem: seen.append(problem))

    def fail(name):
        raise Problem("INVALID_VALUE", "壊れています")
    monkeypatch.setattr(window.space, "open", fail)
    window.open_project(root)
    assert seen and window.tab is None and window.pages.currentWidget() is window.home
