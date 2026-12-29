"""アニメーションのタイムラインと試し再生。

操作方法のコピー元: SpriteMaster sprite_master/gui/timeline.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: 項目を 6 種に固定し、階層・補間・イベントを除いた。表は、長いアニメーションでも軽いように自前で描く。
"""

import time

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollBar, QVBoxLayout, QWidget)

from ..core.animation import POSE, evaluate, frame_at, posed
from ..core.colors import canonical
from ..core.problem import Problem
from . import theme
from .tips import live
from .widgets import Flow, Memo, Number, checker, fill_box, identity, named, picture, quiet

TRACKS = dict(image="画像", rotation="回転", flipX="左右反転", flipY="上下反転", color="乗算色", visible="表示")
NAMES = list(TRACKS)
SPEEDS = ("0.1", "0.25", "0.5", "1", "2", "4")


def initial(chip):
    """キーがない項目に使う、初期姿勢と静止画像。"""
    return POSE | chip.definition.get("pose", {}) | dict(image=chip.definition["image"])


def describe_value(name, value):
    if name == "image":
        return "/".join(filter(None, (value.get("chipImage"), value["element"])))
    return {True: "はい", False: "いいえ"}.get(value, str(value)) if isinstance(value, bool) else str(value)


class KeyTable(QWidget):
    """縦に項目、横にフレームを並べた表。"""

    sought = Signal(int)
    picked = Signal()
    added = Signal()
    entered = Signal()
    moved = Signal(int, bool)

    LABEL, HEAD, ROW, STEP = 74, 20, 21, 14

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        live(self)
        self.bar = QScrollBar(Qt.Orientation.Horizontal, self)
        self.bar.valueChanged.connect(self.update)
        self.setFixedHeight(self.HEAD + self.ROW * len(NAMES) + 13)
        self.setMinimumWidth(200)
        self.tracks, self.duration, self.frame = {}, 0, 0
        # 選んだキーの (項目, フレーム) と、編集対象の項目。
        self.chosen = set()
        self.row = "image"
        self.drag = None

    def show_tracks(self, tracks, duration, frame):
        self.tracks = {name: {key["frame"]: key["value"] for key in tracks.get(name, [])} for name in NAMES}
        self.duration, self.frame = duration, frame
        self.chosen = {(name, at) for name, at in self.chosen if at in self.tracks[name]}
        self.arrange()
        self.update()

    def arrange(self):
        room = self.width() - self.LABEL
        self.bar.setGeometry(self.LABEL, self.height() - 12, room, 12)
        self.bar.setPageStep(max(room, 1))
        self.bar.setRange(0, max(self.duration * self.STEP - room, 0))
        self.bar.setVisible(bool(self.duration))

    def resizeEvent(self, event):
        self.arrange()

    def reveal(self, frame):
        """フレームが見えるように、表を動かす。"""
        left, room = frame * self.STEP, self.width() - self.LABEL - self.STEP
        if not self.bar.value() <= left <= self.bar.value() + room:
            self.bar.setValue(left - room // 2)

    def left(self, frame):
        return self.LABEL + frame * self.STEP - self.bar.value()

    def cell(self, position):
        """位置にある (項目または None, フレーム)。見出しの行では項目が None。"""
        x, y = int(position.x()), int(position.y())
        row = (y - self.HEAD) // self.ROW
        frame = min(max((x - self.LABEL + self.bar.value()) // self.STEP, 0), self.duration - 1)
        return NAMES[min(row, len(NAMES) - 1)] if row >= 0 else None, frame

    def center(self, name, frame):
        """マスの中央の位置。"""
        return QPoint(self.left(frame) + self.STEP // 2, self.HEAD + NAMES.index(name) * self.ROW + self.ROW // 2)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color("cells"))
        first = self.bar.value() // self.STEP
        last = min((self.bar.value() + self.width() - self.LABEL) // self.STEP + 1, self.duration)
        bottom = self.HEAD + self.ROW * len(NAMES)
        for frame in range(first, last):
            color = "cell_head" if frame == self.frame else "cell_five" if frame % 5 == 0 else "cell"
            painter.fillRect(self.left(frame), self.HEAD, self.STEP - 1, bottom - self.HEAD, theme.color(color))
        painter.setPen(theme.color("message"))
        for frame in range(first - first % 5, last, 5):
            painter.drawText(QRect(self.left(frame) - 14, 0, self.STEP + 28, self.HEAD), Qt.AlignmentFlag.AlignCenter, str(frame))
        shift = self.drag["delta"] if self.drag and self.drag["kind"] == "move" else 0
        for row, name in enumerate(NAMES):
            top = self.HEAD + row * self.ROW
            painter.setPen(theme.color("cells"))
            painter.drawLine(self.LABEL, top, self.width(), top)
            for frame in self.tracks.get(name, {}):
                chosen = (name, frame) in self.chosen
                if first <= frame < last and not (chosen and shift):
                    self.diamond(painter, name, frame, "chosen" if chosen else "key")
            if shift:
                for other, frame in self.chosen:
                    if other == name:
                        self.diamond(painter, name, frame + shift, "chosen")
        if self.drag and self.drag["kind"] == "band":
            painter.setPen(QPen(theme.color("accent"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(QRect(self.drag["from"], self.drag["to"]).normalized())
        painter.fillRect(0, 0, self.LABEL, self.height(), theme.color("panel"))
        for row, (name, text) in enumerate(TRACKS.items()):
            rect = QRect(0, self.HEAD + row * self.ROW, self.LABEL - 2, self.ROW)
            if name == self.row and self.duration:
                painter.fillRect(rect, theme.color("checked"))
            painter.setPen(theme.color("text" if self.duration else "off_text"))
            painter.drawText(rect.adjusted(6, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)

    def diamond(self, painter, name, frame, color):
        x, y = self.center(name, frame).toTuple()
        painter.setPen(theme.color("field"))
        painter.setBrush(theme.color(color))
        painter.drawPolygon(QPolygonF([QPointF(x, y - 6), QPointF(x + 5, y), QPointF(x, y + 6), QPointF(x - 5, y)]))

    # ---- 操作

    def mousePressEvent(self, event):
        if not self.duration or event.button() != Qt.MouseButton.LeftButton:
            return
        position = event.position().toPoint()
        name, frame = self.cell(position)
        more = event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        if position.x() < self.LABEL:
            self.row = name or self.row
            self.update()
            self.picked.emit()
            return
        if name is None:
            self.drag = dict(kind="seek")
            self.sought.emit(frame)
            return
        self.row = name
        key = name, frame
        if frame in self.tracks[name]:
            held = key in self.chosen
            if not held:
                self.chosen = self.chosen | {key} if more else {key}
            # Ctrl は複製のドラッグにも使うため、選択の解除はボタンを離すまで待つ。
            self.drag = dict(kind="move", start=frame, delta=0, drop=key if held and more else None,
                             only=key if held and not more else None)
        else:
            before = self.chosen if more else set()
            self.chosen = set(before)
            self.drag = {"kind": "band", "from": position, "to": position, "before": before}
        self.update()
        self.sought.emit(frame)
        self.picked.emit()

    def mouseMoveEvent(self, event):
        if not self.duration:
            return
        position = event.position().toPoint()
        name, frame = self.cell(position)
        if not self.drag:
            value = self.tracks[name].get(frame) if name and position.x() >= self.LABEL else None
            self.setToolTip("" if value is None else f"{frame} フレーム  {describe_value(name, value)}")
            return
        if self.drag["kind"] == "seek":
            self.sought.emit(frame)
        elif self.drag["kind"] == "move":
            frames = [at for _, at in self.chosen]
            self.drag["delta"] = min(max(frame - self.drag["start"], -min(frames)), self.duration - 1 - max(frames))
        else:
            self.drag["to"] = position
            rect = QRect(self.drag["from"], position).normalized()
            # 押しただけで動かしていない間は、何も選ばない。
            found = {(name, at) for name, keys in self.tracks.items() for at in keys
                     if rect.contains(self.center(name, at))} if rect.width() > 4 else set()
            self.chosen = self.drag["before"] | found
        self.update()

    def mouseReleaseEvent(self, event):
        drag, self.drag = self.drag, None
        if not drag or event.button() != Qt.MouseButton.LeftButton:
            return
        if drag["kind"] == "move":
            if drag["delta"]:
                self.moved.emit(drag["delta"], bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
            elif drag["drop"]:
                self.chosen -= {drag["drop"]}
            elif drag["only"]:
                self.chosen = {drag["only"]}
        self.update()
        if drag["kind"] != "seek":
            self.picked.emit()

    def mouseDoubleClickEvent(self, event):
        position = event.position().toPoint()
        name, frame = self.cell(position)
        if event.button() != Qt.MouseButton.LeftButton or not self.duration or name is None or position.x() < self.LABEL:
            return
        self.drag = None
        self.row = name
        if frame in self.tracks[name]:
            self.entered.emit()
        else:
            self.sought.emit(frame)
            self.added.emit()

    def wheelEvent(self, event):
        self.bar.setValue(self.bar.value() - event.angleDelta().y() // 120 * self.STEP * 5)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.drag:
            if self.drag["kind"] == "band":
                self.chosen = self.drag["before"]
            self.drag = None
            self.update()
        else:
            super().keyPressEvent(event)


class PoseView(QWidget):
    """初期姿勢とアニメーションを適用した見た目。"""

    def __init__(self):
        super().__init__()
        self.setFixedSize(112, 112)
        self.pixels = None
        self.tile = checker(8)
        self.setToolTip("初期姿勢と、選んだアニメーションを適用した見た目")

    def show_pixels(self, pixels):
        self.pixels = pixels
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color("field"))
        if self.pixels is None:
            return
        side = self.width() // len(self.pixels) * len(self.pixels)
        area = QRect((self.width() - side) // 2, (self.height() - side) // 2, side, side)
        painter.drawTiledPixmap(area, self.tile)
        painter.drawImage(area, picture(self.pixels))


class Timeline(QWidget):
    """studio は、選択中のチップ画像と編集の入口を持つ画像モードの画面。"""

    def __init__(self, studio):
        super().__init__(objectName="panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.studio = studio
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        bar = self.bar = Flow()
        layout.addWidget(bar)
        self.names = QComboBox()
        self.names.setMinimumWidth(150)
        self.names.activated.connect(lambda: self.choose(self.names.currentData()))
        bar.add(self.names)
        self.buttons = {}
        for name, text in (("create", "作成"), ("duplicate", "複製"), ("rename", "ID 変更"), ("describe", "名前と説明"), ("delete", "削除")):
            button = self.buttons[name] = QPushButton(text)
            button.setToolTip(f"アニメーションの{text}")
            button.clicked.connect(lambda _, name=name: studio.window_.guard(getattr(self, name)))
            bar.add(button)
        self.deploy = QCheckBox("ランタイムで使う")
        self.deploy.setToolTip("ゲームとマップのプレビューで使うアニメーションです。1 件だけ選べます")
        self.deploy.clicked.connect(self.choose_deploy)
        self.play_button = QPushButton("再生", checkable=True)
        self.play_button.toggled.connect(self.play)
        self.frame_box = Number(0, 0)
        self.frame_box.setFixedWidth(64)
        self.frame_box.valueChanged.connect(lambda value: self.seek(round(value)))
        self.length, self.rate = Number(1, 216000), Number(1, 120)
        self.length.valueChanged.connect(lambda: self.set_animation("アニメーションの長さ", durationFrames=self.length.number()))
        self.rate.valueChanged.connect(lambda: self.set_animation("フレームレート", frameRate=self.rate.number()))
        for box in (self.length, self.rate):
            box.setFixedWidth(64)
        self.speed = QComboBox()
        for text in SPEEDS:
            self.speed.addItem(f"{text} 倍", float(text))
        self.speed.setCurrentIndex(SPEEDS.index("1"))
        self.speed.setToolTip("試し再生の速さ。マップのプレビューには影響しません")
        self.speed.activated.connect(self.restart)
        self.seconds = QLabel()
        bar.add(self.deploy, QLabel("長さ"), self.length, QLabel("毎秒"), self.rate, self.seconds)
        body = QHBoxLayout()
        layout.addLayout(body)
        self.table = KeyTable()
        self.table.sought.connect(self.seek)
        self.table.picked.connect(self.pick_key)
        self.table.added.connect(self.add_key)
        self.table.entered.connect(self.focus_value)
        self.table.moved.connect(self.move_keys)
        body.addWidget(self.table, 1)
        self.view = PoseView()
        body.addWidget(self.view, 0, Qt.AlignmentFlag.AlignTop)
        editor = Flow()
        layout.addWidget(editor)
        self.caption = QLabel()
        self.caption.setFixedWidth(180)
        self.images, self.angles, self.flags, self.color = QComboBox(), QComboBox(), QComboBox(), QLineEdit()
        self.images.setFixedWidth(190)
        for angle in (0, 90, 180, 270):
            self.angles.addItem(f"{angle}°", angle)
        for value, text in ((False, "いいえ"), (True, "はい")):
            self.flags.addItem(text, value)
        self.color.setFixedWidth(100)
        for box in (self.images, self.angles, self.flags):
            box.activated.connect(lambda _, box=box: self.set_value(box.currentData()))
        self.color.editingFinished.connect(self.type_color)
        self.add_button, self.delete_button = QPushButton("キーを追加"), QPushButton("キーを削除")
        self.add_button.clicked.connect(self.add_key)
        self.delete_button.clicked.connect(self.delete_keys)
        editor.add(self.play_button, self.speed, QLabel("フレーム"), self.frame_box, self.caption, self.images, self.angles, self.flags, self.color, self.add_button, self.delete_button)
        self.editor = editor
        self.timer = QTimer(self, interval=16, timerType=Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.sources = None

    # ---- 表示

    @property
    def tab(self):
        return self.studio.tab

    @property
    def chip(self):
        return self.tab.session.data.chips.get(self.tab.chip) if self.tab else None

    @property
    def animation(self):
        return self.chip.animations[self.tab.animation] if self.chip and self.tab.animation else None

    def refresh(self):
        chip, animation = self.chip, self.animation
        deployed = chip.definition.get("deployAnimation") if chip else None
        if animation is None:
            self.play_button.setChecked(False)
        with quiet(self.names):
            self.names.clear()
            self.names.addItem("アニメーションなし", None)
            if chip:
                fill_box(self.names, chip.animations, {
                    deployed: f"{named(deployed, chip.animations[deployed])}（ランタイム）"} if deployed else {})
            self.names.setCurrentIndex(max(self.names.findData(self.tab.animation), 0) if chip else 0)
        self.names.setEnabled(chip is not None)
        self.names.setToolTip(identity(self.tab.animation, animation) if animation else "")
        self.deploy.setChecked(animation is not None and self.tab.animation == deployed)
        for widget in (self.deploy, self.play_button, self.frame_box, self.length, self.rate, self.speed, self.editor,
                       *(self.buttons[name] for name in ("duplicate", "rename", "describe", "delete"))):
            widget.setEnabled(animation is not None)
        self.buttons["create"].setEnabled(chip is not None)
        if animation is not None and self.deploy.isChecked():
            self.buttons["delete"].setEnabled(False)
            self.buttons["delete"].setToolTip("ランタイムで使うアニメーションは、指定を外すまで削除できません")
        else:
            self.buttons["delete"].setToolTip("アニメーションの削除")
        duration, rate = (animation["durationFrames"], animation["frameRate"]) if animation else (0, 60)
        for box, value in ((self.length, max(duration, 1)), (self.rate, rate)):
            with quiet(box):
                box.setValue(value)
        self.seconds.setText(f"{duration / rate:.2f} 秒" if animation else "")
        self.bar.arrange()
        self.show_sources()
        self.table.show_tracks(animation["tracks"] if animation else {}, duration, self.tab.frame if self.tab else 0)
        self.show_frame()

    def show_sources(self):
        """画像のキーに使える要素画像。自分のものを先に並べる。"""
        chips = self.tab.session.data.chips if self.tab else {}
        key = chips, self.tab and self.tab.chip
        if self.sources and all(a is b for a, b in zip(self.sources, key)):
            return
        self.sources = key
        own = key[1]
        self.images.clear()
        for owner in sorted(chips, key=lambda name: (name != own, name)):
            for element in sorted(chips[owner].elements):
                value = dict(element=element) if owner == own else dict(chipImage=owner, element=element)
                self.images.addItem(describe_value("image", value), value)

    def state(self):
        """現在のフレームでの値。"""
        values = initial(self.chip)
        return evaluate(values, self.animation, self.tab.frame) if self.animation else values

    def show_frame(self):
        """現在のフレームの見た目と、編集欄の値を表示する。"""
        if not self.chip:
            self.view.show_pixels(None)
            self.show_value(None)
            return
        state = self.state()
        pixels = self.tab.session.data.pixels(self.tab.chip, state["image"])
        self.view.show_pixels(posed(pixels, state) if state["visible"] else None)
        with quiet(self.frame_box):
            self.frame_box.setRange(0, max(self.table.duration - 1, 0))
            self.frame_box.setValue(self.tab.frame)
        if self.table.frame != self.tab.frame:
            self.table.frame = self.tab.frame
            self.table.update()
        if self.animation and not self.timer.isActive():
            self.show_value(state)

    def show_value(self, state):
        name, boxes = self.table.row, dict(image=self.images, rotation=self.angles, color=self.color)
        box = boxes.get(name, self.flags)
        for other in (self.images, self.angles, self.flags, self.color):
            other.setVisible(other is box)
        self.editor.arrange()
        if state is None or not self.animation:
            self.caption.setText("")
            self.add_button.setEnabled(False)
            self.delete_button.setEnabled(False)
            return
        frame = self.tab.frame
        exists = frame in self.table.tracks[name]
        count = len(self.table.chosen)
        self.caption.setText(f"{TRACKS[name]}  {count} 個のキー" if count > 1 else
                             f"{TRACKS[name]}  {frame} フレーム{'' if exists else '（キーなし）'}")
        self.add_button.setEnabled(not exists)
        self.delete_button.setEnabled(bool(count))
        if name == "color":
            self.color.setText(state["color"])
        else:
            box.setCurrentIndex(next((n for n in range(box.count()) if box.itemData(n) == state[name]), -1))

    # ---- アニメーション

    def perform(self, items, label):
        self.play_button.setChecked(False)
        return self.studio.window_.perform(items, label)

    def choose(self, name):
        self.play_button.setChecked(False)
        self.tab.animation, self.tab.frame = name, 0
        self.table.chosen = set()
        self.table.bar.setValue(0)
        self.studio.window_.refresh()

    def base(self):
        return dict(chipImage=self.tab.chip, id=self.tab.animation)

    def ask_name(self, title, name, note=""):
        field = QLineEdit(name)
        return field.text() if self.studio.window_.form(title, [("ID", field)], note) else None

    def free_name(self):
        return next(name for n in range(len(self.chip.animations) + 1)
                    if (name := f"animation_{n}") not in self.chip.animations)

    def create(self):
        name = self.ask_name("アニメーションの作成", self.free_name(), "毎秒 60 フレーム、長さ 60 フレームで作成します。")
        if name is not None and self.perform([dict(op="CreateAnimation", chipImage=self.tab.chip, id=name)], "アニメーションの作成"):
            self.choose(name)

    def duplicate(self):
        name = self.ask_name("アニメーションの複製", self.free_name())
        if name is not None and self.perform([dict(op="DuplicateAnimation", **self.base(), to=name)], "アニメーションの複製"):
            self.choose(name)

    def rename(self):
        name = self.ask_name("アニメーションの ID の変更", self.tab.animation)
        if name not in (None, self.tab.animation) \
                and self.perform([dict(op="RenameAnimation", **self.base(), to=name)], "アニメーションの ID の変更"):
            self.choose(name)

    def describe(self):
        old = {key: self.animation.get(key, "") for key in ("name", "memo")}
        name, memo = QLineEdit(old["name"]), Memo(old["memo"])
        if self.studio.window_.form("アニメーションの名前と説明", [("名前", name), ("説明", memo)]):
            changed = {key: field.text() for key, field in (("name", name), ("memo", memo)) if field.text() != old[key]}
            if changed:
                self.set_animation("アニメーションの名前と説明", **changed)

    def delete(self):
        self.perform([dict(op="DeleteAnimation", **self.base())], "アニメーションの削除")

    def set_animation(self, label, **items):
        self.perform([dict(op="SetAnimation", **self.base(), **items)], label)

    def choose_deploy(self, on):
        self.perform([dict(op="SetChipImage", id=self.tab.chip, deployAnimation=self.tab.animation if on else None)],
                     "ランタイムのアニメーション")

    # ---- キー

    def seek(self, frame):
        if not self.animation:
            return
        self.play_button.setChecked(False)
        self.tab.frame = min(max(frame, 0), self.animation["durationFrames"] - 1)
        self.table.frame = self.tab.frame
        self.table.reveal(self.tab.frame)
        self.table.update()
        self.show_frame()

    def pick_key(self):
        """画像のキーを選んだときは、その要素画像を編集対象にする。"""
        key = self.table.row, self.tab.frame
        if self.table.chosen == {key} and key[0] == "image" and not self.table.drag:
            value = self.table.tracks["image"][key[1]]
            self.studio.choose_element(f"{value.get('chipImage', self.tab.chip)}/{value['element']}")
        self.show_frame()
        self.studio.window_.update_actions()

    def focus_value(self):
        self.show_frame()
        next(box for box in (self.images, self.angles, self.flags, self.color) if not box.isHidden()).setFocus()

    def set_keys(self, places, value, label):
        rows = {}
        for name, frame in places:
            rows.setdefault(name, []).append(dict(frame=frame, value=value))
        if self.perform([dict(op="SetKeys", **self.base(), property=name, keys=keys) for name, keys in rows.items()], label):
            self.table.chosen = set(places)
            self.table.update()
            self.show_frame()

    def add_key(self):
        """現在の値でキーを追加する。画像の項目では、編集中の要素画像を使う。"""
        name, frame = self.table.row, self.tab.frame
        value = self.state()[name]
        if name == "image":
            owner, element = self.tab.element.split("/")
            value = dict(element=element) if owner == self.tab.chip else dict(chipImage=owner, element=element)
        self.set_keys([(name, frame)], value, "キーの追加")

    def set_value(self, value):
        """選んだキーの値を変える。キーがなければ、現在のフレームに追加する。"""
        name = self.table.row
        places = [key for key in self.table.chosen if key[0] == name] or [(name, self.tab.frame)]
        self.set_keys(sorted(places), value, "キーの編集")

    def type_color(self):
        text = self.color.text().strip()
        now = self.state()["color"] if self.animation else None
        if now is None or text == now:
            return
        try:
            self.set_value(canonical(text))
        except Problem as exc:
            self.color.setText(now)
            self.studio.window_.report(exc)

    def by_row(self):
        rows = {}
        for name, frame in sorted(self.table.chosen):
            rows.setdefault(name, []).append(frame)
        return rows.items()

    def delete_keys(self):
        if self.table.chosen:
            self.perform([dict(op="DeleteKeys", **self.base(), property=name, frames=frames) for name, frames in self.by_row()],
                         "キーの削除")

    def move_keys(self, delta, copy):
        chosen = {(name, frame + delta) for name, frame in self.table.chosen}
        items = [dict(op="MoveKeys", **self.base(), property=name, frames=frames, delta=delta, copy=copy)
                 for name, frames in self.by_row()]
        if self.perform(items, "キーの複製" if copy else "キーの移動"):
            self.table.chosen = chosen
            self.seek(min(max(self.tab.frame + delta, 0), self.table.duration - 1))
            self.table.update()

    # ---- 再生

    def play(self, on):
        self.play_button.setText("一時停止" if on else "再生")
        if on and self.animation:
            self.restart()
            self.timer.start()
        else:
            self.timer.stop()
            if self.animation:
                self.show_frame()

    def restart(self):
        """現在のフレームの先頭から数え直す。"""
        if self.animation:
            # フレームが変わる時刻は割り切れないことがあるため、切り上げる。
            self.origin = -(-self.tab.frame * 1_000_000 // self.animation["frameRate"])
            self.started = time.perf_counter()

    def tick(self):
        if not self.animation:
            self.play_button.setChecked(False)
            return
        passed = (time.perf_counter() - self.started) * self.speed.currentData()
        frame = frame_at(self.animation, self.origin + int(passed * 1_000_000))
        if frame != self.tab.frame:
            self.tab.frame = frame
            self.table.reveal(frame)
            self.show_frame()

    def keyPressEvent(self, event):
        """表とボタンのどこにいても、再生とコマ送りを使える。"""
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        if not self.animation:
            super().keyPressEvent(event)
        elif event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self.play_button.toggle()
        elif step:
            # 両端では、次の周回と同じようにつながる。
            self.seek((self.tab.frame + step) % self.animation["durationFrames"])
        else:
            super().keyPressEvent(event)
