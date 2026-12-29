"""主画面。タブごとの状態と、編集・保存の流れを受け持つ。"""

import traceback
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QComboBox, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QTabBar)

from ..adapters import handover, settings
from ..application import managing
from ..application.saving import create_map, describe_project
from ..application.session import Workspace
from ..core.animation import POSE, posed
from ..core.problem import Problem, Problems
from .. import VERSION
from . import start
from .dialogs import Busy
from .frame import COLORS, Frame
from .management import Management
from .sheet import SheetDialog
from .state import Job, Tab
from .tips import attach
from .widgets import Form, Memo, Number, fill_box, hint, row
from .work_lock import WorkLock

OWNERS = dict(GUI="他の GUI", CLI="CLI")
UNSAVED = "画面の変更を保存できなかったため、書き込めません。利用者に確かめてから再実行してください。"


class Window(Management, Frame):
    """画面の組み立ては Frame にある。ここでは操作の流れだけを扱う。"""

    def __init__(self):
        super().__init__()
        self.space = self.tab = None
        self.opened = []
        self.clipboard = None
        self.mode = "map"
        # 作業スレッドの実行中と、確認の表示中は、新しい操作を受け付けない。
        self.busy = self.asking = False
        # 自動退避の ZIP を作っているスレッド。
        self.saving = None
        # 表示中の確認と、その確認に答える相手がまだ待っているかを調べる関数。
        self.box = self.request = None
        self.build()
        self.work_lock = WorkLock(self)
        self.saver = QTimer(self)
        self.saver.timeout.connect(lambda: self.autosave())
        self.apply_settings()
        self.watch = QTimer(self, interval=1000)
        self.watch.timeout.connect(self.check_outside)
        self.watch.start()
        self.door = QTimer(self, interval=300)
        self.door.timeout.connect(self.check_request)
        self.door.start()
        self.home.refresh(None)
        self.show_tab(0)

    # ---- 確認と通知

    def ask(self, title, text, buttons, detail=""):
        """選んだボタンの番号を返す。最後のボタンは取り消しで、Esc と閉じるボタンもこれに当たる。"""
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(text)
        box.setInformativeText(detail)
        made = [box.addButton(label, QMessageBox.ButtonRole.ActionRole) for label in buttons]
        box.setEscapeButton(made[-1])
        self.box = box
        try:
            box.exec()
        finally:
            self.box = None
        return made.index(box.clickedButton()) if box.clickedButton() in made else len(made) - 1

    def form(self, title, rows, note="", accept="OK"):
        dialog = Form(self, title, rows, note, accept)
        # 入力欄の値は、この後で呼び出し元が読む。
        dialog.deleteLater()
        return bool(self.hold(dialog.exec))

    def open_dialog(self, dialog, editing=False):
        """ダイアログを開く。editing なら、開いている間もダイアログからの編集を受け付ける。"""
        try:
            return bool(dialog.exec() if editing else self.hold(dialog.exec))
        finally:
            dialog.deleteLater()

    def notify(self, text):
        self.statusBar().showMessage(text, 6000)

    def guard(self, run):
        """画面からの操作の入口。処理中と確認中は受け付けず、失敗は画面に示す。"""
        if self.busy or self.asking:
            return None
        try:
            return run()
        except (Problem, Problems) as exc:
            self.report(exc)
            return None

    def unexpected(self, kind, exc, trace):
        """想定していない例外。画面に出し、編集中の内容を残したまま続けられるようにする。"""
        traceback.print_exception(kind, exc, trace)
        if not self.asking:
            self.hold(lambda: self.ask("想定外のエラー", f"処理を完了できませんでした。\n{kind.__name__}: {exc}", ["閉じる"],
                                       "未保存の変更は残っています。保存できるかどうかを確かめてください。"))

    def hold(self, run):
        """確認を表示している間に、入力欄の確定などで別の操作が割り込まないようにする。"""
        before, self.asking = self.asking, True
        try:
            return run()
        finally:
            self.asking = before

    def work(self, title, run, stoppable=False):
        """作業スレッドで実行し、終わるまで編集を止める。1 秒以上かかれば進行中の表示を出す。

        stoppable なら、正式データの反映を始めるまでは中止できる。中止すると CANCELLED を送出する。
        """
        focus = self.focusWidget()
        job = Job(self, run)
        loop = QEventLoop()
        job.finished.connect(loop.quit)
        shown = []

        def show():
            # 短い処理で画面の入力の対象が移らないよう、必要になってから作る。
            shown.append(Busy(QApplication.activeModalWidget() or self, title, job.task if stoppable else None))
            shown[0].show()
        timer = QTimer(singleShot=True, interval=1000)
        timer.timeout.connect(show)
        self.busy = True
        self.centralWidget().setEnabled(False)
        timer.start()
        try:
            job.start()
            loop.exec()
            job.wait()
        finally:
            timer.stop()
            for dialog in shown:
                dialog.hide()
                dialog.deleteLater()
            self.centralWidget().setEnabled(True)
            self.busy = False
            if focus:
                focus.setFocus()
            job.deleteLater()
        if job.error:
            raise job.error
        return job.result

    # ---- 編集

    def begin(self):
        """ドラッグで編集を始めてよければ True。"""
        done = bool(self.attempt(lambda: self.tab.session.begin() or True))
        self.update_status()
        return done

    def settle(self):
        """何も変えずに終わった編集の編集権を手放す。"""
        self.space.settle()
        self.update_status()

    def perform(self, items, label="", confirm=False):
        """操作列を適用する。変化があれば True。"""
        if self.busy or self.asking or self.tab is None:
            return False
        session = self.tab.session
        changed = self.attempt(lambda: session.perform(items, label, confirm),
                               lambda: session.perform(items, label, True))
        if changed:
            self.tab.follow(session.moves)
            if session.notes:
                self.notify("  ".join(note.message for note in session.notes))
        # 失敗した場合も、入力欄を実際の値へ戻す。
        self.refresh()
        return bool(changed)

    def attempt(self, run, accepted=None):
        """編集を試み、確認・再試行・読み直しが必要なら利用者に尋ねる。取りやめた場合は None。"""
        while True:
            try:
                return run()
            except (Problem, Problems) as exc:
                items = exc.items if isinstance(exc, Problems) else [exc]
                codes = {item.code for item in items}
                if codes == {"CONFIRMATION_REQUIRED"} and accepted:
                    text = "\n".join(item.message for item in items)
                    if self.hold(lambda: self.ask("確認", text, ["続ける", "キャンセル"])):
                        return None
                    run, accepted = accepted, None
                elif codes == {"SESSION_LOCKED"}:
                    found = items[0].place.get("value") or {}
                    owner = OWNERS.get(found.get("owner"), "他のセッション")
                    detail = f"開始時刻: {found['startedAt'].replace('T', ' ')}" if "startedAt" in found else ""
                    if self.hold(lambda: self.ask("編集できません", f"{owner}が編集中です。", ["再試行", "キャンセル"], detail)):
                        return None
                elif codes == {"EXTERNAL_MODIFICATION"}:
                    self.reload([self.tab])
                    return None
                else:
                    self.report(exc)
                    return None

    def undo(self):
        self.step(self.tab.session.undo)

    def redo(self):
        self.step(self.tab.session.redo)

    @property
    def board(self):
        """現在のモードの編集用キャンバス。"""
        return self.studio.canvas if self.mode == "image" else self.canvas

    def step(self, run):
        if self.board.cancel():
            return
        self.flush()
        if self.attempt(lambda: run() or True):
            self.tab.follow(self.tab.session.moves)
        self.refresh()

    def flush(self):
        """入力中の欄を確定する。"""
        widget = self.focusWidget()
        if isinstance(widget, QAbstractSpinBox):
            widget.interpretText()
        elif isinstance(widget, (QLineEdit, Memo)):
            widget.editingFinished.emit()

    # ---- 編集メニュー

    def cut(self):
        if self.mode == "image":
            self.studio.cut()
            return
        self.copy()
        self.clear("切り取り")

    def copy(self):
        if self.mode == "image":
            self.studio.copy()
            return
        self.clipboard = self.canvas.copied()
        self.update_actions()

    def clear(self, label="消去"):
        if self.mode == "image":
            self.studio.clear()
            return
        self.perform([dict(op="FillRect", layer=self.tab.layer, rect=list(self.tab.selection), attribute=None)], label)

    def paste(self):
        if self.mode == "image":
            self.studio.paste()
            return
        names, block = self.clipboard
        own = {name: number for number, name in enumerate(self.tab.session.data.names, 1) if name}
        used = [int(n) for n in np.unique(block) if n]
        lost = [names[n - 1] for n in used if names[n - 1] not in own]
        if lost:
            raise Problem("UNKNOWN_ID", f"貼り付け先のマップにない属性です。{', '.join(lost)}")
        table = np.zeros(len(names) + 1, np.uint16)
        table[used] = [own[names[n - 1]] for n in used]
        self.canvas.start_paste(table[block])

    def deselect(self):
        self.board.commit_paste()
        self.board.select(None)

    def select_all(self):
        if self.mode == "image":
            self.studio.select_all()
            return
        rows, columns = self.canvas.layer.grid.shape
        self.set_tool("select")
        self.canvas.select((0, 0, columns, rows))

    def map_settings(self):
        definition = self.tab.session.data.definition
        name = QLineEdit(definition.get("displayName", ""))
        colors = self.color_box(definition["maxColors"])
        if self.form("マップの設定", [("表示名", name), ("色数上限", colors)]):
            self.perform([dict(op="SetMap", displayName=name.text(), maxColors=colors.currentData())], "マップの設定")

    @staticmethod
    def color_box(value):
        box = QComboBox()
        for count in COLORS:
            box.addItem(f"{count} 色", count)
        box.setCurrentIndex(COLORS.index(value))
        return box

    # ---- レイヤー

    def select_layer(self, number):
        self.canvas.commit_paste()
        self.tab.layer = number
        self.tab.selection = None
        self.canvas.reveal()
        self.refresh()

    def toggle_layer(self, number):
        self.tab.hidden ^= {number}
        self.refresh()

    def layer_size(self, width, height):
        boxes = [Number(1, 1024) for _ in range(2)]
        for box, value in zip(boxes, (width, height)):
            box.setValue(value)
        return boxes

    def add_layer(self):
        data = self.tab.session.data
        base = data.definition["baseLayer"]
        name, memo = QLineEdit(), Memo()
        boxes = self.layer_size(base["width"], base["height"])
        place = QComboBox()
        place.addItems([f"{n} の位置" for n in range(len(data.layers))] + ["最も手前"])
        place.setCurrentIndex(len(data.layers))
        if self.form("レイヤーの追加", [("名前", name), ("説明", memo), ("幅と高さ", row(*boxes)), ("位置", place)]):
            item = dict(op="AddLayer", index=place.currentIndex(), width=boxes[0].number(), height=boxes[1].number())
            item |= {key: field.text() for key, field in (("name", name), ("memo", memo)) if field.text()}
            if self.perform([item], "レイヤーの追加"):
                self.select_layer(item["index"])

    def delete_layer(self):
        self.perform([dict(op="DeleteLayer", layer=self.tab.layer)], "レイヤーの削除")

    def resize_layer(self):
        rows, columns = self.canvas.layer.grid.shape
        boxes = self.layer_size(columns, rows)
        if self.form("レイヤーのリサイズ", [("幅と高さ", row(*boxes))], "左上を固定し、右と下を増減します。"):
            self.perform([dict(op="ResizeLayer", layer=self.tab.layer, width=boxes[0].number(), height=boxes[1].number())],
                         "リサイズ")

    # ---- 属性

    def chip_tile(self, name):
        data = self.tab.session.data
        definition = data.chips[name].definition
        return posed(data.pixels(name, definition["image"]), POSE | definition.get("pose", {}))

    def show_sheet(self):
        """属性の番号の順に、チップ画像を縦横に並べて示す。どの属性も使わないチップ画像は、番号がないため最後に置く。"""
        data = self.tab.session.data
        attributes = sorted(data.attributes.items(), key=lambda item: item[1]["index"])
        entries = [(hint(name, item), self.chip_tile(item["chipImage"])) for name, item in attributes]
        rest = data.chips.keys() - {item["chipImage"] for _, item in attributes}
        entries += [(f"{hint(name, data.chips[name].definition)}\n番号なし（使う属性がありません）", self.chip_tile(name))
                    for name in sorted(rest)]
        self.open_dialog(SheetDialog(self, self.tab.session.name, entries, data.definition["chipSize"]))

    def choose_attribute(self, name):
        self.tab.attribute = name
        if self.canvas.tool == "erase":
            self.set_tool("pen")
        self.show_attribute()
        self.update_actions()

    def pick_attribute(self, name):
        self.attributes.search.clear()
        self.attributes.mark(name)
        self.catalogs.setCurrentWidget(self.attributes)
        self.choose_attribute(name)

    def create_attribute(self):
        data = self.tab.session.data
        name, title, memo, image = QLineEdit(), QLineEdit(), Memo(), QComboBox()
        fill_box(image, {key: chip.definition for key, chip in data.chips.items()})
        from_chips = self.catalogs.currentWidget() is self.chips
        chosen = self.chips.current if from_chips else \
            data.attributes[self.tab.attribute]["chipImage"] if self.tab.attribute else None
        if chosen in data.chips:
            image.setCurrentIndex(image.findData(chosen))
            if from_chips:
                name.setText(chosen)
        if self.form("属性の作成", [("ID", name), ("名前", title), ("説明", memo), ("チップ画像", image)]):
            item = dict(op="CreateAttribute", id=name.text(), chipImage=image.currentData())
            item |= {key: field.text() for key, field in (("name", title), ("memo", memo)) if field.text()}
            self.add_attribute(item, "属性の作成", name.text())

    def add_attribute(self, item, label, name):
        if self.perform([item], label):
            self.pick_attribute(name)

    def duplicate_attribute(self):
        name = QLineEdit(self.tab.attribute)
        if self.form("属性の複製", [("新しい ID", name)]):
            self.add_attribute(dict(op="DuplicateAttribute", id=self.tab.attribute, to=name.text()), "属性の複製", name.text())

    def rename_attribute(self):
        name = QLineEdit(self.tab.attribute)
        if self.form("属性の ID の変更", [("新しい ID", name)], "配置済みのセルも新しい ID に変わります。") \
                and name.text() != self.tab.attribute:
            self.add_attribute(dict(op="RenameAttribute", id=self.tab.attribute, to=name.text()), "属性の ID の変更",
                               name.text())

    def delete_attribute(self):
        self.perform([dict(op="DeleteAttribute", id=self.tab.attribute)], "属性の削除")

    # ---- プロジェクトとマップ

    def open(self):
        """一覧から選ぶか、新しく作る。"""
        root = self.hold(lambda: start.choose(self, opened=self.space and self.space.project.root,
                                              describe=self.describe_project))
        # 表示名を変えていることがある。
        self.home.refresh(self.space)
        self.update_title()
        if root:
            self.open_project(root)

    def describe_project(self, values):
        """開いているプロジェクトの表示名と説明を変える。"""
        space = self.space
        space.project.definition = describe_project(space.project.root, values, space.holding)

    def update_title(self):
        definition = self.space.project.definition if self.space else {}
        name = definition.get("displayName") or (self.space.project.root.name if self.space else "")
        self.setWindowTitle(f"{name}　TileMapMaster {VERSION}" if name else f"TileMapMaster {VERSION}")

    def open_project(self, root):
        root = Path(root).resolve()
        if self.space and root == self.space.project.root:
            self.reopen()
            return
        space = self.work("プロジェクトを開いています…", lambda: Workspace(root, limit=settings.number("undoLimit")), True)
        if not self.leave(self.opened):
            return
        self.drop_all()
        self.space = space
        self.work_lock.join(root)
        settings.remember(root)
        self.tabs.setCurrentIndex(0)
        self.home.refresh(space)
        self.update_title()
        self.update_actions()
        self.update_status()
        if not self.work_lock.suspended:
            self.offer_recovery()
        self.reopen()

    def reopen(self):
        """マップを表示していなければ、最後に開いていたものを開く。記録がなくても、1 つしかなければそれを開く。"""
        if self.tab:
            return
        root, names = self.space.project.root, self.space.project.maps()
        name = settings.last_map(root)
        if name not in names:
            name = names[0] if len(names) == 1 else None
        if name:
            # 開けなくても、理由を示して一覧から選べるようにする。
            self.guard(lambda: self.open_map(name))

    def open_map(self, name=None):
        name = name or self.home.selected()
        tab = next((tab for tab in self.opened if tab.session.name == name), None)
        if tab is None:
            tab = Tab(self.work(f"{name} を開いています…", lambda: self.space.open(name), True))
            data = tab.session.data
            tab.layer = data.definition["baseLayer"]["number"]
            tab.attribute = min(data.attributes, default=None)
            self.opened.append(tab)
            place = self.tabs.addTab(name)
            # 閉じるボタンは Qt が作る。
            for side in (QTabBar.ButtonPosition.LeftSide, QTabBar.ButtonPosition.RightSide):
                button = self.tabs.tabButton(place, side)
                if button:
                    button.setToolTip("このタブを閉じます  Ctrl+W")
                    attach(button)
        self.tabs.setCurrentIndex(self.opened.index(tab) + 1)

    def create_map(self):
        name, title = QLineEdit(), QLineEdit()
        boxes = self.layer_size(48, 27)
        colors = self.color_box(16)
        if self.form("マップの新規作成", [("ID", name), ("表示名", title), ("幅と高さ", row(*boxes)), ("色数上限", colors)],
                     "", "作成"):
            size, values = [box.number() for box in boxes], (name.text(), colors.currentData(), title.text())
            self.manage(lambda: create_map(self.space.project, values[0], *size, *values[1:]))
            self.open_map(values[0])

    def manage(self, run):
        """マップ単位の操作。編集権を取り直すため、未保存の変更があると実行できない。"""
        if self.space.holding:
            raise Problem("SESSION_LOCKED", "未保存の変更があります。先に保存するか、元に戻してください。")
        result = self.work("マップを更新しています…", run, True)
        self.home.refresh(self.space)
        return result

    def duplicate_map(self):
        name = self.home.selected()
        field = QLineEdit(name)
        if self.form("マップの複製", [("新しい ID", field)], "出力データと保存履歴は複製しません。"):
            to = field.text()
            self.manage(lambda: managing.duplicate(self.space.project, name, to, []))

    def rename_map(self):
        name = self.home.selected()
        field = QLineEdit(name)
        if self.form("マップの ID の変更", [("新しい ID", field)], "これまでの保存履歴は破棄されます。この操作は元に戻せません。"):
            self.replace_map(name, field.text())

    def delete_map(self):
        name = self.home.selected()
        warnings = []
        managing.move(self.space.project, name, None, warnings, dry_run=True)
        text = "\n".join(problem.message for problem in warnings)
        if not self.hold(lambda: self.ask("マップの削除", text, ["削除", "キャンセル"])):
            self.replace_map(name, None)

    def replace_map(self, name, to):
        tab = next((tab for tab in self.opened if tab.session.name == name), None)
        self.manage(lambda: managing.move(self.space.project, name, to, [], confirm=True))
        if tab:
            self.drop(tab)
            if to:
                self.open_map(to)
        elif to and settings.last_map(self.space.project.root) == name:
            settings.remember_map(self.space.project.root, to)

    # ---- 保存と終了

    def save(self):
        self.commit_editing()
        self.save_tabs([self.tab])

    def save_all(self):
        self.commit_editing()
        self.save_tabs([tab for tab in self.opened if tab.session.dirty])

    def commit_editing(self):
        """位置を決めている途中の貼り付けと、入力中の欄を確定する。"""
        if self.tab:
            self.board.commit_paste()
            self.board.cancel()
            self.flush()

    def save_tabs(self, tabs):
        """すべて保存できれば True。"""
        warnings = []
        for tab in tabs:
            if not tab.session.dirty:
                continue
            try:
                self.work(f"{tab.session.name} を保存しています…", lambda: tab.session.save(warnings), True)
            except Problem as exc:
                if exc.code != "EXTERNAL_MODIFICATION":
                    raise
                if not self.resolve(tab, exc, warnings):
                    self.refresh()
                    return False
            self.notify(f"{tab.session.name} を保存しました")
        self.refresh()
        if warnings:
            self.report(Problems(warnings), "警告")
        return True

    def resolve(self, tab, exc, warnings):
        """編集中に、ロックに従わないツールが制作データを書き換えていた場合。"""
        choice = self.hold(lambda: self.ask(
            "外部で変更されています", exc.message, ["読み直す", "上書き保存", "キャンセル"],
            "「読み直す」では、未保存の変更を自動復旧用に退避してから破棄します。"
            "「上書き保存」では、現在の編集内容で保存し、外部の変更は保存履歴に残します。"))
        if choice == 0:
            self.work("退避しています…", tab.session.stash)
            tab.session.discard(keep=True)
            self.reload([tab])
        elif choice == 1:
            self.work("保存しています…", lambda: tab.session.save(warnings, overwrite=True))
            return True
        return False

    def leave(self, tabs):
        """閉じてよければ True。未保存の変更は、保存するか破棄するかを選ばせる。"""
        self.commit_editing()
        dirty = [tab for tab in tabs if tab.session.dirty]
        if not dirty:
            return True
        if len(dirty) == 1:
            choice = self.hold(lambda: self.ask("未保存の変更", f"{dirty[0].session.name} に未保存の変更があります。",
                                                ["保存", "破棄", "キャンセル"]))
            return self.save_tabs(dirty) if choice == 0 else choice == 1
        listing = QListWidget()
        for tab in dirty:
            item = QListWidgetItem(tab.session.name)
            item.setCheckState(Qt.CheckState.Checked)
            listing.addItem(item)
        if not self.form("未保存の変更", [("", listing)], "印を付けたマップを保存します。付けていないマップの変更は破棄されます。",
                         "閉じる"):
            return False
        return self.save_tabs([tab for n, tab in enumerate(dirty) if listing.item(n).checkState() == Qt.CheckState.Checked])

    def close_tab(self, tab):
        if self.leave([tab]):
            self.drop(tab)

    def drop(self, tab):
        """タブを閉じる。未保存の変更は破棄する。"""
        place = self.opened.index(tab)
        if self.tab is tab:
            # 先に表示先を外し、閉じたマップを描かないようにする。
            self.attach(None)
        self.opened.remove(tab)
        self.space.close(tab.session.name)
        self.tabs.blockSignals(True)
        self.tabs.removeTab(place + 1)
        self.tabs.blockSignals(False)
        self.show_tab(self.tabs.currentIndex())

    def drop_all(self):
        """先に一覧へ戻る。閉じる途中で表示したマップを、最後に開いていたものとして記録しないため。"""
        self.tabs.setCurrentIndex(0)
        for tab in list(self.opened):
            self.drop(tab)

    def closeEvent(self, event):
        event.ignore()
        if self.guard(lambda: self.leave(self.opened)):
            self.drop_all()
            self.watch.stop()
            self.door.stop()
            self.saver.stop()
            self.work_lock.leave()
            if self.saving:
                # 未保存の変更は、保存か破棄を選び終えている。
                self.saving.task.cancel()
                self.saving.wait()
            self.player.close()
            settings.save(window=bytes(self.saveGeometry().toBase64()).decode())
            event.accept()

    # ---- AI への引き渡し

    def check_request(self):
        """AI が作業か書き込みを始めようとして待っていれば、未保存の変更の扱いを尋ねる。"""
        if not self.space:
            return
        root = self.space.project.root
        try:
            if self.request:
                if not self.request() and self.box:
                    # AI が待つのをやめた。
                    self.box.done(0)
                return
            if current := self.work_lock.check():
                waits, run = lambda: self.work_lock.waits(current), lambda: self.start_work(current)
            elif self.space.holding and (request := handover.waiting(root)):
                if request["state"] == handover.REQUESTED:
                    handover.answer(root, request, handover.SEEN)
                waits, run = lambda: self.still_waiting(root, request), lambda: self.hand_over(root, request)
            else:
                return
        except (OSError, Problem):
            return  # 書き換えの途中で読めなかった場合と、AI の書き込み中は、次の機会に確かめる。
        if self.busy or self.asking or self.board.drag or QApplication.activeModalWidget() \
                or QApplication.activePopupWidget() or QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            return
        self.request = waits
        # 同じタイマーは処理を終えるまで次の回を知らせないので、確認の表示は切り離す。
        QTimer.singleShot(0, lambda: self.answer_request(run))

    def answer_request(self, run):
        try:
            self.guard(run)
        finally:
            self.request = None

    @staticmethod
    def still_waiting(root, request):
        found = handover.waiting(root)
        return found is not None and found["token"] == request["token"]

    def hand_over(self, root, request):
        """作業を宣言しない書き込み 1 回のために、編集権を手放す。"""
        reason = UNSAVED
        try:
            reason = self.make_way(request["command"])
        finally:
            if reason:
                handover.answer(root, request, handover.REFUSED, reason)

    def start_work(self, current):
        """AI の作業が終わるまで、画面の操作を止める。"""
        reason = UNSAVED
        try:
            reason = self.make_way(current.text)
        finally:
            if reason:
                self.work_lock.refuse(current, reason)
        if reason == "":
            self.work_lock.give(current)

    def make_way(self, text):
        """未保存の変更をなくして、編集権を手放す。できなければ理由を返す。AI が待つのをやめていれば None。"""
        self.commit_editing()
        dirty = [tab for tab in self.opened if tab.session.dirty]
        if dirty:
            names = "、".join(tab.session.name for tab in dirty)
            choice = self.hold(lambda: self.ask(
                "AI の作業の開始", "AI が作業を始めようとしていますが、保存していない変更があります。\n保存しますか？",
                ["保存して始める", "保存せずに始める", "始めさせない"],
                f"AI の作業: {text}\n保存していない変更: {names}\n\n「保存せずに始める」を選ぶと、"
                "保存していない変更は画面から消え、AI は最後に保存した内容から作業します。"))
            if not self.request():
                self.notify("AI が待つのをやめたため、作業は始まっていません")
                return None
            if choice == 2:
                self.notify("AI の作業を始めさせませんでした")
                return "画面で、作業の開始が取り消されました。利用者に確かめてから再実行してください。"
            if choice == 0:
                if not self.save_tabs(dirty):
                    return UNSAVED
            else:
                for tab in dirty:
                    tab.session.discard()
                    tab.fit()
                self.refresh()
        self.settle()
        return UNSAVED if self.space.holding else ""

    def resumed(self, title):
        """AI の作業が終わり、操作できるようになった。変わったマップだけを読み直す。"""
        self.statusBar().clearMessage()
        self.check_outside()
        self.update_status()
        self.notify("　".join(filter(None, (title, self.statusBar().currentMessage()))))

    # ---- 外部変更

    def check_outside(self):
        if not self.space or self.work_lock.suspended or self.busy or self.asking or self.board.drag or self.board.floating \
                or QApplication.activeModalWidget():
            return
        try:
            if not self.space.moved():
                return
            changed = self.work("外部の変更を確かめています…", self.space.outdated)
        except (OSError, Problem):
            return  # 置き換えの途中で読めなかった場合は、次の機会に確かめる。
        self.guard(lambda: self.reload([tab for tab in self.opened if tab.session in changed]))
        if self.tab is None:
            self.home.refresh(self.space)
        else:
            # 制作データが変わらなくても、デプロイされていることがある。
            self.update_status()
            self.load_output()

    def reload(self, tabs):
        """正式データを読み直す。倍率、カメラ、選択は、対象が残っていれば維持する。"""
        names = []
        for tab in tabs:
            name = tab.session.name
            if name not in self.space.project.maps():
                self.drop(tab)
                self.hold(lambda: self.ask("マップがなくなりました", f"{name} は外部で削除されたか、ID が変更されました。", ["閉じる"]))
                continue
            try:
                self.work(f"{name} を読み直しています…", tab.session.load)
            except (Problem, Problems) as exc:
                self.drop(tab)
                self.report(exc)
                continue
            tab.fit()
            names.append(name)
        if names:
            self.notify(f"外部の変更を読み直しました。{', '.join(names)}")
        self.refresh()

    # ---- 表示の切り替え

    def show_tab(self, place):
        tab = self.opened[place - 1] if 0 < place <= len(self.opened) else None
        if tab is not self.tab:
            self.commit_editing()
            self.attach(tab)
        self.show_page()
        if tab:
            settings.remember_map(self.space.project.root, tab.session.name)
        elif self.space:
            self.home.refresh(self.space)
        self.refresh()
        QTimer.singleShot(0, self.load_output)

    def attach(self, tab):
        """表示するマップを切り替える。"""
        if self.tab:
            self.canvas.cancel()
        self.studio.attach(tab)
        self.tab = self.canvas.tab = tab
        self.player.attach_tab(tab)
        self.canvas.cell = None
        if tab:
            tab.fit()

    def show_page(self):
        if self.tab is None:
            self.player.close()
        self.pages.setCurrentWidget(self.home if self.tab is None else self.studio if self.mode == "image" else self.columns)

    def set_mode(self, mode):
        self.commit_editing()
        self.mode = mode
        self.studio.leave()
        self.show_page()
        self.show_cell(None)
        self.refresh()

    def show_preview(self):
        """主画面の手前にプレビューを出す。編集を続けると、その内容を映す。"""
        self.commit_editing()
        self.player.open()
        self.load_output()

    def set_whole(self, on):
        """マップモードの表示を、選択レイヤーだけか、全レイヤーかに切り替える。"""
        self.commit_editing()
        self.canvas.set_whole(on)
        self.refresh()

    def edit_chip(self, name):
        """チップ画像を画像モードで開く。"""
        self.set_mode("image")
        self.studio.choose_chip(name)

    def set_tool(self, name):
        if self.mode == "image":
            self.studio.set_tool(name)
            return
        self.canvas.commit_paste()
        self.canvas.cancel()
        self.canvas.tool = name
        self.tool_buttons[name].setChecked(True)

    def set_option(self, name, on):
        setattr(self.canvas, name, on)
        if self.canvas.floating:
            self.canvas.move_paste(*self.canvas.floating[1:])
        self.canvas.update()
