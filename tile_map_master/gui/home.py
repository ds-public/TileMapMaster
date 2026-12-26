"""マップの一覧。"""

from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QWidget

from .widgets import panel

ROLE = Qt.ItemDataRole.UserRole


class Home(QWidget):
    """押されたボタンは、名前で主画面に伝える。"""

    requested = Signal(str)
    map_chosen = Signal(str)

    def __init__(self):
        super().__init__()
        # 画面全体の最小幅にもなる。これより狭いと、画像モードのタイムラインが隠れる。
        self.setMinimumWidth(1090)
        layout = QHBoxLayout(self)
        layout.addStretch(1)
        box, column = panel("マップ（ダブルクリックで開く）")
        box.setFixedWidth(620)
        layout.addWidget(box)
        self.title = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)
        column.addWidget(self.title)
        column.addLayout(self.buttons(("open", "プロジェクトを開く、作る")))
        self.maps = QListWidget()
        self.maps.itemActivated.connect(lambda item: self.map_chosen.emit(item.data(ROLE)))
        self.maps.currentItemChanged.connect(self.update_buttons)
        column.addWidget(self.maps)
        self.map_buttons = {}
        column.addLayout(self.buttons(("open_map", "開く"), ("create_map", "新規作成"), ("duplicate_map", "複製"),
                                      ("rename_map", "ID の変更"), ("delete_map", "削除"), store=self.map_buttons))
        layout.addStretch(1)
        self.space = None

    def buttons(self, *items, store=None):
        line = QHBoxLayout()
        for name, text in items:
            button = QPushButton(text)
            button.clicked.connect(lambda _, name=name: self.requested.emit(name))
            line.addWidget(button)
            if store is not None:
                store[name] = button
        return line

    def selected(self):
        item = self.maps.currentItem()
        return item.data(ROLE) if item else None

    def refresh(self, space):
        self.space = space
        before = self.selected()
        self.maps.clear()
        if space:
            project = space.project
            title = project.definition.get("displayName", "") or project.root.name
            self.title.setText(f"{title}　チップ寸法 {project.definition['chipSize']} px\n{project.root}")
            self.title.setToolTip(escape(project.definition.get("memo", "")).replace("\n", "<br>"))
            for name in project.maps():
                definition, problems = project.summary(name)
                text = f"{name}  {(definition or {}).get('displayName', '')}"
                item = QListWidgetItem(text + (f"\n読み込めません。{problems[0].message}" if problems else ""))
                item.setData(ROLE, name)
                self.maps.addItem(item)
                if name == before:
                    self.maps.setCurrentItem(item)
        else:
            self.title.setText("プロジェクトを開くか、新しく作ってください。")
        self.update_buttons()

    def update_buttons(self):
        for name, button in self.map_buttons.items():
            ready = self.space is not None and (name == "create_map" or self.selected() is not None)
            button.setEnabled(ready)
            button.setToolTip("" if ready else "マップを選んでください" if self.space else "プロジェクトを開いてください")
