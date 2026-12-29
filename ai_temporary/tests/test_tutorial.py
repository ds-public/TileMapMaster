"""見本「はじめてのマップ」を、CLI と GUI のそれぞれで最初から作り、同じ結果になることを確かめる。"""

import json
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

from tile_map_master.adapters.png_io import read
from tile_map_master.adapters.project import Project
from tile_map_master.cli import execute
from tile_map_master.core.colors import canonical
from tile_map_master.gui import start
from tile_map_master.gui.widgets import Number

from test_gui import CTRL, LEFT, NONE, Driver as MapDriver, blank  # noqa: F401
from test_gui_image import Driver as ImageDriver
from test_saving import tree

SAMPLE = Path(__file__).resolve().parents[2] / "Samples" / "Tutorial"
OPERATIONS = json.loads((SAMPLE / "Operations.json").read_bytes())["operations"]


def run(root, *args):
    result = execute([*map(str, args), "--project", str(root)])
    assert result["success"], result["errors"]
    return result["data"]


def make_by_cli(folder):
    root = folder / "First"
    assert execute(["create-project", str(root), "--chip-size", "8", "--display-name", "First"])["success"]
    run(root, "create", "first_map", "--width", 48, "--height", 27, "--colors", 16, "--display-name", "はじめてのマップ")
    run(root, "apply", "first_map", "--input", SAMPLE / "Operations.json", "--message", "最初の版")
    run(root, "deploy", "first_map", "--verify")
    return root


def spans(rows, legend):
    """同じ文字が続く範囲。(文字の意味, 開始 X, 終了 X, Y)。"""
    for y, row in enumerate(rows):
        start = 0
        for x in range(1, len(row) + 1):
            if x == len(row) or row[x] != row[start]:
                if legend[row[start]] is not None:
                    yield legend[row[start]], start, x - 1, y
                start = x


class Maker:
    """Operations.json の各操作を、画面の操作に置き換えて行う。"""

    def __init__(self, window, qtbot):
        self.window, self.qtbot = window, qtbot
        self.map = MapDriver(window, None, qtbot)
        self.image = ImageDriver(self.map)
        # デプロイの画面は、表示された内容のまま実行する。
        window.open_dialog = lambda dialog, editing=False: True

    def fill(self, button, **values):
        """ボタンを押し、開いたフォームに入力する。"""
        def enter(fields):
            for label, value in values.items():
                field = fields[label]
                if isinstance(value, tuple):
                    for box, number in zip(field.findChildren(Number), value):
                        box.setValue(number)
                elif hasattr(field, "setText"):
                    field.setText(value)
                else:
                    field.setCurrentIndex(field.findText(value))
        self.map.fields = [enter]
        self.map.button(button) if hasattr(button, "click") else button()
        assert not self.map.fields and all(title != "エラー" for title, _ in self.map.asked), self.map.asked[-1]

    def press(self, box, value):
        box.setCurrentIndex(box.findData(value))
        box.activated.emit(box.currentIndex())

    def type(self, field, text):
        field.setText(text)
        field.editingFinished.emit()

    def CreateChipImage(self, id, name):
        self.window.set_mode("image")
        self.fill(self.window.studio.buttons["create_chip"], ID=id, 名前=name)

    def title(self, chip):
        return self.map.data.chips[chip].definition["name"]

    def CreateElement(self, element):
        self.fill(self.window.studio.buttons["create_element"], ID=element.split("/")[1])

    def SetPixelMap(self, element, legend, rows):
        studio = self.window.studio
        studio.choose_element(element)
        studio.canvas.setFocus()
        self.qtbot.wait(10)
        studio.canvas.fit()
        self.image.key(Qt.Key.Key_B)
        for color, left, right, y in spans(rows, legend):
            if studio.canvas.color != canonical(color):
                self.type(studio.editor.hex, color)
                studio.canvas.setFocus()
            self.image.drag((left, y), (right, y))

    def CreateAnimation(self, chipImage, id, tracks):
        timeline = self.window.studio.timeline
        self.fill(timeline.buttons["create"], ID=id)
        for name, keys in tracks.items():
            for key in keys:
                self.image.keys((name, key["frame"]))
                self.press(timeline.images, key["value"])

    def SetChipImage(self, id, deployAnimation):
        self.window.studio.timeline.deploy.click()

    def CreateAttribute(self, id, name, chipImage, collision=None, strings=()):
        window, panel = self.window, self.window.attribute_settings
        window.set_mode("map")
        self.fill(window.attribute_buttons["create"], ID=id, 名前=name, チップ画像=self.title(chipImage))
        if collision:
            self.press(panel.shape, collision["shape"])
            self.type(panel.numbers, " ".join(str(collision[key]) for key in ("x", "y", "width", "height")))
        for number, text in enumerate(strings):
            panel.add()
            panel.strings.item(number).setText(text)
            self.qtbot.waitUntil(lambda: self.map.data.attributes[id].get("strings", [])[number:] == [text])

    def AddLayer(self, index, width, height, displayName):
        self.fill(self.window.add_button, 名称=displayName, 幅と高さ=(width, height), 位置=f"{index} の位置")

    def SetLayer(self, layer, displayName=None, mode=None, offset=None, factor=None, repeat=None):
        panel = self.window.layer_settings
        self.window.select_layer(layer)
        if displayName:
            self.type(panel.name, displayName)
        if mode:
            self.press(panel.mode, mode)
        for axis, value in (offset or {}).items():
            panel.offset["xy".index(axis)].setValue(value)
        for axis, value in (factor or {}).items():
            panel.factor["xy".index(axis)].setValue(value)
        for axis, value in (repeat or {}).items():
            self.press(panel.repeat["xy".index(axis)], value)

    def paint(self, layer, attribute, start, end):
        window = self.window
        window.set_mode("map")
        window.select_layer(layer)
        self.qtbot.wait(10)
        window.canvas.fit()
        window.pick_attribute(attribute)
        window.canvas.setFocus()
        self.map.key(Qt.Key.Key_U)
        canvas = window.canvas
        # 縮小表示でも狙ったセルに当たるよう、セルの中央の物理画素を使う。
        points = [(QPointF(canvas.box(*cell, 1, 1).center()) / window.devicePixelRatioF()).toPoint() for cell in (start, end)]
        QTest.mousePress(canvas, LEFT, NONE, points[0])
        canvas.hover(*(n * canvas.devicePixelRatioF() for n in points[1].toTuple()), True)
        QTest.mouseRelease(canvas, LEFT, NONE, points[1])

    def FillRect(self, layer, rect, attribute):
        x, y, width, height = rect
        self.paint(layer, attribute, (x, y), (x + width - 1, y + height - 1))

    def SetGrid(self, layer, at, legend, rows):
        for attribute, left, right, y in spans(rows, legend):
            self.paint(layer, attribute, (at[0] + left, at[1] + y), (at[0] + right, at[1] + y))


def make_by_gui(folder, window, qtbot):
    maker = Maker(window, qtbot)

    dialog = start.NewProject(window, folder)
    dialog.name.setText("First")
    dialog.folder.setText("First")
    dialog.size.setCurrentText("8 px")
    dialog.finish()
    window.open_project(dialog.path)
    maker.fill(lambda: window.home.requested.emit("create_map"), ID="first_map", 表示名="はじめてのマップ", 幅と高さ=(48, 27),
               色数上限="16 色")
    qtbot.wait(30)
    for item in OPERATIONS:
        getattr(maker, item["op"])(**{key: value for key, value in item.items() if key != "op"})
    maker.map.key(Qt.Key.Key_S, CTRL)
    maker.map.key(Qt.Key.Key_D, CTRL | Qt.KeyboardModifier.ShiftModifier)
    assert window.output_label.text() == "出力は最新" and not maker.map.asked[0][0] == "エラー"
    return folder / "First"


def test_same_map_from_scratch(blank, qtbot, tmp_path):  # noqa: F811
    (tmp_path / "cli").mkdir()
    (tmp_path / "gui").mkdir()
    cli, gui = make_by_cli(tmp_path / "cli"), make_by_gui(tmp_path / "gui", blank, qtbot)
    one, other = tree(cli / "Maps"), tree(gui / "Maps")
    assert one.keys() == other.keys()
    assert [file for file in one if one[file] != other[file]] == []
    one, other = (Project(root).definition for root in (cli, gui))
    assert one | dict(savedAt="") == other | dict(savedAt="")


def test_tutorial_picture(tmp_path):
    """ガイドに載せた見本の画像と一致する。"""
    root, output = make_by_cli(tmp_path), tmp_path / "Preview.png"
    for source in ("authoring", "deployed"):
        run(root, "render", "first_map", "--source", source, "--time", "0.2", "--zoom", 200, "--output", output)
        assert np.array_equal(read(output.read_bytes(), 768, 432), read((SAMPLE / "Preview.png").read_bytes(), 768, 432))
