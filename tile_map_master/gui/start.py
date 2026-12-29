"""プロジェクトの選択と作成。起動時と「プロジェクトを開く」で使う。

手順の参考: SpriteMaster sprite_master/gui/start.py
コミット: 0e748e06387244224fe918f501c840e22a612c3c
変更点: フォルダを作るときに、チップ寸法を決めて管理ファイルも書く。
"""

from datetime import datetime
from pathlib import Path
import re
import sys
from typing import NamedTuple

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QPlainTextEdit, QPushButton, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout,
    QWidget)

from ..adapters import settings
from ..adapters.files import safe
from ..adapters.project import LEGACY, SUFFIX, project_file, project_files, read_definition, saved_at
from ..application.saving import create_project, describe_project
from ..core.problem import Problem, Problems
from . import menu_icons, theme
from .qt_dialogs import FileDialog
from .tips import Dialog, Tips, attach

PATH, PARTS, FOUND = (Qt.ItemDataRole.UserRole + i for i in range(3))
MORE, MORE_WIDTH = "⋯", 34
NAME_LENGTH, MEMO_LENGTH, MEMO_LINES = 100, 1000, 15
FILTER = f"TileMapMaster のプロジェクト (*{SUFFIX} {Path(LEGACY).name})"


def message(exc):
    return "\n".join(item.message for item in exc.items) if isinstance(exc, Problems) else str(exc)


class Found(NamedTuple):
    """管理ファイルから読んだ内容。problem は開けない理由、broken は一覧から除くべきか。"""

    name: str = ""
    memo: str = ""
    saved: datetime | None = None
    problem: str = ""
    broken: bool = False


def examine(path):
    root = Path(path)
    try:
        if not root.is_dir():
            # 外したドライブのように、置き場所ごと見えないものは、削除されたとみなさない。
            return Found(problem="見つかりません", broken=Path(root.anchor).is_dir())
        if not project_files(root):
            return Found(problem="プロジェクトの管理ファイルがありません", broken=True)
        definition = read_definition(root)
        return Found(definition.get("displayName", ""), definition.get("memo", ""), saved_at(root))
    except Problem as exc:
        # 一時的に読めないだけのものは残す。
        return Found(problem=exc.message, broken=exc.code != "READ_FAILED")
    except (OSError, ValueError) as exc:
        return Found(problem=f"読み込めません　{exc}")


def existing():
    """削除されたものと、管理ファイルを正しく読めないものを、記録から除いた一覧。"""
    names = settings.recent()
    kept = [name for name in names if not examine(name).broken]
    if kept != names:
        settings.save(recentProjects=kept)
    return kept


def last():
    """自動で開くプロジェクト。設定がオフか、開いたことがなければ None。"""
    return next(iter(settings.recent()), None) if settings.auto_open() else None


def filer():
    """フォルダを表示する、OS のアプリの呼び名。"""
    return {"win32": "エクスプローラー", "darwin": "Finder"}.get(sys.platform, "ファイルマネージャー")


class Describe(Dialog):
    """プロジェクトの名前と説明。"""

    title, accept_text = "プロジェクトの表示名を設定", "設定する"

    def __init__(self, parent, name="", memo=""):
        super().__init__(parent)
        self.setWindowTitle(self.title)
        self.resize(560, 0)
        self.layout_ = layout = QFormLayout(self)
        self.name = QLineEdit(name, maxLength=NAME_LENGTH, placeholderText="日本語も使えます")
        self.memo = QPlainTextEdit(memo, placeholderText="省略できます。プロジェクトのリストで、マウスを重ねると表示します",
                                   tabChangesFocus=True)
        self.memo.setFixedHeight(96)
        self.notice = QLabel(objectName="warning", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        layout.addRow("プロジェクト名", self.name)
        self.add_rows()
        layout.addRow(self.notice)
        buttons = QDialogButtonBox()
        self.accept_button = buttons.addButton(self.accept_text, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("キャンセル", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.finish)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
        self.name.textChanged.connect(self.check)
        self.memo.textChanged.connect(self.check)
        self.check()

    def add_rows(self):
        self.layout_.addRow("説明", self.memo)

    def problem(self):
        if not self.name.text().strip():
            return "プロジェクト名を入力してください"
        length = len(self.memo.toPlainText())
        return f"説明を {MEMO_LENGTH} 文字以内にしてください（現在 {length} 文字）" if length > MEMO_LENGTH else ""

    def check(self):
        text = self.problem()
        self.notice.setText(text)
        self.accept_button.setEnabled(not text)

    def finish(self):
        self.accept()

    def values(self):
        return dict(displayName=self.name.text().strip(), memo=self.memo.toPlainText().strip())


class NewProject(Describe):
    """プロジェクト名、フォルダ名、チップ寸法を決めて作る。"""

    title, accept_text = "新規にプロジェクトを作成する", "プロジェクト作成"

    def __init__(self, parent, place):
        self.place, self.path = Path(place), None
        super().__init__(parent)

    def add_rows(self):
        self.folder = QLineEdit(maxLength=NAME_LENGTH, placeholderText="半角英数字、ハイフン、アンダースコア")
        self.size = QComboBox()
        self.size.addItems([f"{n} px" for n in (8, 16, 24, 32)])
        self.size.setCurrentIndex(1)
        self.target = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        for label, widget in (("プロジェクトフォルダ名", self.folder), ("説明", self.memo), ("チップ寸法", self.size),
                              ("", QLabel("チップ寸法は、作った後に変更できません。")), ("作成先", self.target)):
            self.layout_.addRow(label, widget)
        self.folder.textChanged.connect(self.check)

    def problem(self):
        if text := super().problem():
            return text
        folder = self.folder.text()
        if not re.fullmatch("[A-Za-z0-9_-]+", folder):
            return "プロジェクトフォルダ名を、半角英数字、ハイフン、アンダースコアで入力してください"
        if re.fullmatch("con|prn|aux|nul|(com|lpt)[0-9]", folder, re.IGNORECASE):
            return "この名前は使えません。別の名前にしてください"
        try:
            path = safe(self.place, folder)
            if path.exists() and (not path.is_dir() or any(path.iterdir())):
                return "同じ名前のフォルダかファイルがあります。別の名前にしてください"
        except (Problem, OSError) as exc:
            return str(exc)
        return ""

    def check(self):
        self.target.setText(str(self.place / self.folder.text()))
        super().check()

    def finish(self):
        values, path = self.values(), self.place / self.folder.text()
        try:
            create_project(path, int(self.size.currentText().split()[0]), values["displayName"], memo=values["memo"])
        except (Problem, Problems, OSError) as exc:
            self.notice.setText(f"プロジェクトを作れません\n{message(exc)}")
            return
        self.path = str(path)
        self.accept()


class Row(QStyledItemDelegate):
    """名前と保存した日時を 1 行目、パスを 2 行目に描く。右端は、メニューのボタンのために空ける。"""

    def sizeHint(self, option, index):
        return QSize(0, option.fontMetrics.height() * 2 + 18)

    def paint(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        option.text = ""
        option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        title, date, path = index.data(PARTS)
        selected = option.state & QStyle.StateFlag.State_Selected
        enabled = option.state & QStyle.StateFlag.State_Enabled
        weak = theme.color("selected_text" if selected else "weak")
        area = option.rect.adjusted(10, 7, -MORE_WIDTH - 20, -7)
        metrics, line = option.fontMetrics, option.fontMetrics.height() + 4
        top, left = Qt.AlignmentFlag.AlignTop, Qt.AlignmentFlag.AlignLeft
        painter.save()
        painter.setPen(weak)
        painter.drawText(area, Qt.AlignmentFlag.AlignRight | top, date)
        painter.drawText(area.adjusted(0, line, 0, 0), left | top,
                         metrics.elidedText(path, Qt.TextElideMode.ElideMiddle, area.width()))
        painter.setPen(theme.color("text") if enabled and not selected else weak)
        painter.drawText(area, left | top, metrics.elidedText(
            title, Qt.TextElideMode.ElideRight, area.width() - metrics.horizontalAdvance(date) - 16))
        painter.restore()


class Start(Dialog):
    """最近開いたプロジェクトから選ぶか、作るか、一覧にないものを探す。結果は path。

    opened は開いているプロジェクトのフォルダ、describe はその名前と説明を変える関数。
    """

    def __init__(self, names, parent=None, notice="", opened=None, describe=None):
        super().__init__(parent)
        if parent is None:
            theme.restore()
            self.setStyleSheet(theme.style())
            Tips.enabled = settings.tips()
        self.setWindowTitle("TileMapMaster　プロジェクトを開く")
        self.resize(720, 500)
        self.path, self.opened, self.describe = None, opened, describe
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("プロジェクトを選んでください。プロジェクトは、マップをまとめるフォルダです。", wordWrap=True))
        self.rows = QListWidget()
        self.rows.setItemDelegate(Row(self.rows))
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rows.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        layout.addWidget(self.rows, 1)
        self.notice = QLabel(objectName="warning", wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        layout.addWidget(self.notice)
        for text, tip, action in (
                ("新規にプロジェクトを作成する", "フォルダを作る場所を選び、プロジェクトの名前とチップ寸法を決めます", self.create),
                ("リストに無い既存のプロジェクトフォルダを選ぶ",
                 f"プロジェクトフォルダの中の *{SUFFIX} を選びます。開いたものは、次からリストに出ます", self.browse)):
            button = QPushButton(text, autoDefault=False, toolTip=tip)
            button.clicked.connect(action)
            layout.addWidget(button)
        self.auto = QCheckBox("最後に開いたプロジェクトを自動で開く", checked=settings.auto_open())
        self.auto.setToolTip("次の起動から、この画面を出さずに開きます\nこの画面は「ファイル」の「プロジェクトを開く」でも出せます")
        self.auto.toggled.connect(lambda on: settings.save(autoOpen=on))
        layout.addWidget(self.auto)
        buttons = QDialogButtonBox()
        self.open_button = buttons.addButton("開く", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("キャンセル", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.rows.itemActivated.connect(lambda _: self.path and self.accept())
        self.rows.currentItemChanged.connect(lambda *_: self.sync())
        self.rows.customContextMenuRequested.connect(self.context_menu)
        self.fill(names)
        self.show_notice(notice)

    def fill(self, names, selected=None):
        """一覧を作り直す。selected がなければ、開ける最初のものを選ぶ。"""
        self.rows.clear()
        for name in names:
            self.add_row(name)
        usable = [row for row in map(self.rows.item, range(self.rows.count())) if row.flags()]
        chosen = [row for row in usable if row.data(PATH) == selected] or usable
        if chosen:
            self.rows.setCurrentItem(chosen[0])
        self.sync()

    def add_row(self, name):
        found = examine(name)
        title = found.name or Path(name).name or name
        is_open = self.opened is not None and Path(name) == Path(self.opened)
        mark = f"　（{found.problem}）" if found.problem else "　（開いています）" if is_open else ""
        date = f"保存 {found.saved:%Y/%m/%d %H:%M}" if found.saved else ""
        row = QListWidgetItem("\n".join((title + mark, date, name)))
        for role, value in ((PATH, name), (PARTS, (title + mark, date, name)), (FOUND, found._replace(name=title))):
            row.setData(role, value)
        lines = found.memo.splitlines()
        if lines:
            shown = lines[:MEMO_LINES] + ["…"] * (len(lines) > MEMO_LINES)
            row.setToolTip("\n".join(shown))
        if found.problem:
            row.setFlags(Qt.ItemFlag.NoItemFlags)
        self.rows.addItem(row)
        box = QWidget(objectName="more")
        box.setStyleSheet("QWidget#more { background:transparent; }")
        side = QHBoxLayout(box)
        side.setContentsMargins(0, 0, 6, 0)
        side.addStretch()
        button = QPushButton(MORE, autoDefault=False, toolTip="このプロジェクトのメニューを開きます。右クリックでも開けます")
        button.setFixedSize(MORE_WIDTH, 28)
        button.setStyleSheet("font-size:18px; font-weight:bold; padding:0;")
        button.clicked.connect(lambda: self.open_menu(row, button.mapToGlobal(button.rect().bottomLeft())))
        side.addWidget(button)
        self.rows.setItemWidget(row, box)
        attach(box)

    def context_menu(self, point):
        row = self.rows.itemAt(point)
        if row:
            self.open_menu(row, self.rows.viewport().mapToGlobal(point))

    def open_menu(self, row, point):
        self.rows.setCurrentItem(row)
        self.menu(row).exec(point)

    def menu(self, row):
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        name, usable = row.data(PATH), bool(row.flags())
        for draw, text, action, enabled in (
                (menu_icons.folder, f"{filer()}で表示", self.reveal, usable),
                (menu_icons.pen, "プロジェクトの表示名を設定", self.rename, usable),
                (menu_icons.trash, "リストからプロジェクトを削除", self.remove, True)):
            entry = menu.addAction(menu_icons.menu_icon(draw, theme.code("text")), text)
            entry.setEnabled(enabled)
            # メニューを閉じてから動かす。一覧を作り直すと、押したボタンも消えるため。
            entry.triggered.connect(lambda _, run=action: QTimer.singleShot(0, self, lambda: run(name)))
        return menu

    def reveal(self, name):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(name)):
            self.show_notice(f"フォルダを表示できません\n{name}")

    def names(self):
        return [self.rows.item(i).data(PATH) for i in range(self.rows.count())]

    def remove(self, name):
        settings.forget(name)
        self.fill([item for item in self.names() if item != name])

    def rename(self, name):
        found = self.rows.item(self.names().index(name)).data(FOUND)
        dialog = Describe(self, found.name, found.memo)
        if not dialog.exec():
            return
        notice = ""
        try:
            if self.opened is not None and Path(name) == Path(self.opened):
                self.describe(dialog.values())
            else:
                describe_project(name, dialog.values())
        except (OSError, ValueError, Problem, Problems) as exc:
            notice = f"名前と説明を設定できません\n{message(exc)}"
        self.fill(self.names(), name)
        self.show_notice(notice)

    def sync(self):
        """選んだ行に合わせる。"""
        row = self.rows.currentItem()
        self.path = row.data(PATH) if row and row.flags() else None
        self.show_notice("")
        self.open_button.setEnabled(self.path is not None)

    def show_notice(self, text):
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def create(self):
        place = FileDialog.getExistingDirectory(self, "プロジェクトフォルダを作る場所を選ぶ", self.place())
        if not place:
            return
        dialog = NewProject(self, place)
        if dialog.exec():
            self.path = dialog.path
            self.accept()

    def browse(self):
        picked, _ = FileDialog.getOpenFileName(self, "既存のプロジェクトを開く", self.place(), FILTER)
        if not picked:
            return
        path = Path(picked)
        # 以前の版の管理ファイルは、1 つ下のフォルダにある。
        root = path.parent.parent if path.name.casefold() == Path(LEGACY).name.casefold() else path.parent
        problem = examine(root).problem
        if not problem and (root / project_file(root)) != path:
            problem = f"このフォルダでは {project_file(root)} を使います"
        if problem:
            self.show_notice(f"プロジェクトを開けません\n{path}\n{problem}")
            return
        self.path = str(root)
        self.accept()

    def place(self):
        """フォルダとファイルの選択を始める場所。並べて置くことが多いため、選択中のプロジェクトの隣とする。"""
        row = self.rows.currentItem() or self.rows.item(0)
        return str(Path(row.data(PATH)).parent) if row else ""


def choose(parent=None, **options):
    """選んだプロジェクトのフォルダ。やめたら None。"""
    dialog = Start(existing(), parent, **options)
    path = dialog.path if dialog.exec() else None
    dialog.deleteLater()
    return path


def begin(window, given=None):
    """プロジェクトを決めて、画面を表示する。やめたら False。開けなければ、理由を添えて選び直す。"""
    root, notice = given or last(), ""
    while True:
        found = examine(root) if root else None
        if found is None or found.problem:
            if found:
                notice = f"プロジェクトを開けませんでした\n{root}\n{found.problem}"
            root = choose(notice=notice)
            if not root:
                return False
        window.show()
        try:
            window.open_project(root)
            return True
        except (Problem, Problems, OSError) as exc:
            notice, root = f"プロジェクトを開けませんでした\n{root}\n{message(exc)}", None
            window.hide()
