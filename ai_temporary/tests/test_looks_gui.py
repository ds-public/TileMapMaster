"""配色の切り替えと、TIPS の表示の切り替え。"""

import re
from pathlib import Path

import pytest

pytest.importorskip("pytestqt")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QLineEdit, QPlainTextEdit, QPushButton,
    QSlider, QToolButton)

from tile_map_master.adapters import settings, work
from tile_map_master.gui import start, theme, tips
from tile_map_master.gui.dialogs import Listing
from tile_map_master.gui.tips import Tips
from tile_map_master.gui.widgets import Form

from test_gui import blank, gui  # noqa: F401

THEMES = pytest.mark.parametrize("name", [theme.LIGHT, theme.DARK])


@pytest.fixture(autouse=True)
def restore(qapp, monkeypatch):
    # 試験の画面は、ほかのアプリの後ろにあることが多い。
    monkeypatch.setattr(tips, "active", lambda: True)
    yield
    Tips.set_enabled(True)
    settings.save(theme=None, tips=True)
    theme.restore()


def corner(widget):
    return widget.grab().toImage().pixelColor(3, 3).name().upper()


def contrast(a, b):
    def light(name):
        parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in QColor(name).getRgbF()[:3]]
        return sum(n * v for n, v in zip((0.2126, 0.7152, 0.0722), parts))
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def menu(window):
    return next(action.menu() for action in window.menuBar().actions() if action.text() == "表示")


def enter(widget):
    QApplication.sendEvent(widget, QEvent(QEvent.Type.Enter))


def shown():
    tip = Tips.shared()
    return tip.text if tip.label is not None and tip.label.isVisible() else None


# ---- 配色

def test_switch_and_remember(gui, qtbot):
    window = gui.window
    assert [a.text() for a in menu(window).actions() if not a.isSeparator()][-3:] == ["ライトモード", "ダークモード", "TIPS を表示"]
    dialog = Listing(window, "一覧", ["1"], ["開く"])
    qtbot.addWidget(dialog)
    for name in (theme.LIGHT, theme.DARK, theme.LIGHT):
        window.themes[name].trigger()
        assert window.themes[name].isChecked() and theme.current == settings.theme() == name
        # 開いているダイアログと、自前で描く部品にも及ぶ。
        assert corner(window.centralWidget()) == corner(dialog) == theme.code("window")
        assert window.layers.grab().toImage().pixelColor(1, window.layers.height() - 1).name().upper() in (
            theme.code("field"), theme.code("selected"))
    assert not gui.tab.session.dirty
    # 主画面より先に開く画面にも使う。
    first = start.Start([])
    qtbot.addWidget(first)
    assert corner(first) == theme.COLORS["window"][1]


def test_follow_windows_until_chosen(blank, monkeypatch):
    settings.save(theme="blue")
    assert settings.theme() is None
    blank.show_theme()
    scheme = QApplication.styleHints().colorScheme()
    assert theme.current == (theme.LIGHT if scheme == Qt.ColorScheme.Light else theme.DARK)


@THEMES
@pytest.mark.parametrize("text, back", [
    ("text", "window"), ("text", "panel"), ("text", "field"), ("text", "button"), ("text", "hover"), ("text", "checked"),
    ("text", "tip"), ("notice", "tip"), ("weak", "field"), ("title", "panel"), ("warning", "window"), ("warning", "panel"),
    ("selected_text", "selected"), ("message", "canvas"), ("message", "field"), ("message", "cells")])
def test_text_is_readable(monkeypatch, name, text, back):
    monkeypatch.setattr(theme, "current", name)
    assert contrast(theme.code(text), theme.code(back)) >= 4.5


@THEMES
@pytest.mark.parametrize("mark, back", [
    ("key", "cell"), ("chosen", "cell"), ("chosen", "field"), ("mark", "field"), ("base", "field"), ("accent", "field"),
    ("swatch_edge", "panel"), ("image_edge", "canvas"), ("check_edge", "window"), ("check_edge", "panel"), ("selected_text", "selected")])
def test_marks_are_visible(monkeypatch, name, mark, back):
    monkeypatch.setattr(theme, "current", name)
    assert contrast(theme.code(mark), theme.code(back)) >= 3


def test_names_are_used_and_defined():
    source = "\n".join(p.read_text("utf-8") for p in Path(theme.__file__).parent.glob("*.py") if p.name != "theme.py")
    styled = set(re.findall(r"\$([a-z_]+)", theme.STYLE.template)) - {"check", "down"}
    assert styled <= set(theme.COLORS) <= styled | set(re.findall(r'"([a-z_]+)"', source))


@THEMES
def test_style_images_exist(monkeypatch, name):
    monkeypatch.setattr(theme, "current", name)
    paths = re.findall(r'url\("([^"]+)"\)', theme.style())
    assert len(paths) == 2 and all(Path(path).is_file() for path in paths)


@THEMES
@pytest.mark.parametrize("active", [True, False])
def test_tips_box_shows_its_ground(blank, qtbot, name, active):
    """窓が前面にないときも、チェックの下地と印が見える。"""
    blank.set_theme(name)
    other = QPushButton()
    qtbot.addWidget(other)
    other.show()
    (blank if active else other).activateWindow()
    qtbot.waitUntil(lambda: blank.isActiveWindow() == active)
    counts = []
    for on in (True, False):
        blank.set_tips(on)
        QApplication.processEvents()
        image = blank.tips_box.grab().toImage()
        found = [image.pixelColor(x, y).name().upper() for x in range(18) for y in range(image.height())]
        counts.append([found.count(theme.code(key)) for key in ("selected", "field", "check_edge")])
        if on:
            assert any(contrast(color, theme.code("selected")) >= 3 for color in found if color == "#FFFFFF")
    ground = 13 * 13
    assert counts[0][0] > ground / 3 and counts[1][0] == 0
    assert counts[1][1] >= ground * 0.9 and counts[1][2] >= 40


# ---- TIPS

def test_switches_move_together(blank, qtbot):
    window = blank
    box, action = window.tips_box, window.tips_action
    assert box.isChecked() and action.isChecked() and Tips.enabled
    # 部品は、右下に置く。
    place = box.mapTo(window, QPoint(box.width(), box.height()))
    assert place.x() > window.width() - 40 and place.y() > window.height() - 40
    enter(window.tool_buttons["pen"])
    assert shown()
    QTest.mouseClick(box, Qt.MouseButton.LeftButton, pos=QPoint(8, box.height() // 2))
    assert not (box.isChecked() or action.isChecked() or Tips.enabled or settings.tips()) and shown() is None
    enter(window.tool_buttons["pen"])
    assert shown() is None
    action.trigger()
    assert box.isChecked() and action.isChecked() and Tips.enabled and settings.tips()


def test_every_control_has_tips(gui):
    gui.window.edit_chip(next(iter(gui.data.chips)))
    kinds = QAbstractButton, QComboBox, QLineEdit, QPlainTextEdit, QAbstractSpinBox, QSlider
    found = [widget for kind in kinds for widget in gui.window.findChildren(kind)
             if type(widget) is not QToolButton and not isinstance(widget.parent(), (QComboBox, QAbstractSpinBox))]
    assert len(found) > 100
    assert [(type(w).__name__, getattr(w, "text", str)()) for w in found if not tips.message(w)] == []


def test_shown_at_once_and_hidden(gui):
    window = gui.window
    button = window.delete_button
    enter(button)
    assert shown() == "選んだレイヤーを削除します" + ("" if button.isEnabled() else "\n今は使えません: 最後のレイヤーは削除できません")
    assert Tips.shared().label.textFormat() == Qt.TextFormat.PlainText
    QApplication.sendEvent(button, QEvent(QEvent.Type.Leave))
    assert shown() is None
    enter(window.preview_bar.width_)
    assert shown() == "上下キーで増減できます\n入力できる範囲: 1～4096"
    window.work_lock.suspend(work.Work())
    assert shown() is None


def test_list_rows_and_menus(gui):
    window = gui.window
    view = window.attributes.view
    index = view.model().index(1, 0)
    view.entered.emit(index)
    assert shown() == index.data(Qt.ItemDataRole.ToolTipRole)
    view.viewportEntered.emit()
    assert shown() is None
    items = menu(window)
    items.popup(window.mapToGlobal(QPoint(50, 50)))
    for action, text in ((window.tips_action, tips.SWITCH), (window.actions_["mode_map"], None)):
        place = QPointF(items.actionGeometry(action).center())
        QApplication.sendEvent(items, QMouseEvent(QEvent.Type.MouseMove, place, items.mapToGlobal(place), Qt.MouseButton.NoButton,
                                                  Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        assert shown() == text
    items.close()


def test_dialogs_have_tips(blank, qtbot):
    dialog = Form(blank, "題", [("名前", QLineEdit())])
    qtbot.addWidget(dialog)
    dialog.show()
    for button in dialog.findChildren(QPushButton):
        enter(button)
        assert shown() == tips.BUTTONS[button.text()]
    first = start.Start([])
    qtbot.addWidget(first)
    first.show()
    enter(first.findChild(QCheckBox))
    assert "次の起動から" in shown()
    first.close()
    assert shown() is None


def test_silent_behind_other_apps(blank, monkeypatch):
    monkeypatch.setattr(tips, "active", lambda: False)
    enter(blank.tips_box)
    assert shown() is None
