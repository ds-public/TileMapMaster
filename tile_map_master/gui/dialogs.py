"""一覧、デプロイ、処理中のダイアログ。"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QListWidget, QProgressBar, QPushButton, QVBoxLayout)

from .tips import Dialog

SIZE_MODES = (("MultipleOf8", "8 の倍数に切り上げる"), ("PowerOfTwo", "2 の累乗に切り上げる"))


class Busy(Dialog):
    """処理中の表示。task があれば、正式データの反映を始めるまで中止できる。"""

    def __init__(self, parent, title, task=None):
        super().__init__(parent, Qt.WindowType.CustomizeWindowHint | Qt.WindowType.WindowTitleHint)
        self.setWindowTitle("処理中")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(360)
        self.task = task
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(title))
        bar = QProgressBar()
        bar.setRange(0, 0)
        layout.addWidget(bar)
        self.button = QPushButton("中止")
        self.button.clicked.connect(self.stop)
        self.button.setVisible(task is not None)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignRight)
        self.timer = QTimer(self, interval=50)
        self.timer.timeout.connect(self.check)
        if task:
            self.timer.start()

    def stop(self):
        self.task.cancel()
        self.check()

    def check(self):
        ready = not (self.task.fixed or self.task.cancelled)
        self.button.setEnabled(ready)
        self.button.setText("中止しています…" if self.task.cancelled else "中止")
        self.button.setToolTip("" if ready else "書き込みを始めたため、中止できません" if self.task.fixed else "")

    def reject(self):
        """Esc では閉じない。"""


class Listing(Dialog):
    """一覧から 1 件を選んで操作する。chosen は (ボタンの番号, 行)。閉じた場合は None。

    allowed は (ボタンの番号, 行) から、使えない理由を返す関数。使えるなら空文字を返す。
    """

    def __init__(self, parent, title, texts, buttons, note="", close="閉じる", allowed=lambda button, row: ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(720, 420)
        self.allowed, self.chosen = allowed, None
        layout = QVBoxLayout(self)
        self.list = QListWidget(wordWrap=True)
        self.list.addItems(texts)
        self.list.currentRowChanged.connect(self.update_buttons)
        self.list.itemActivated.connect(lambda: self.choose(0))
        layout.addWidget(self.list, 1)
        if note:
            layout.addWidget(QLabel(note, objectName="warning", wordWrap=True))
        line = QHBoxLayout()
        line.addStretch(1)
        self.buttons = [QPushButton(text, autoDefault=False) for text in buttons]
        for number, button in enumerate(self.buttons):
            button.clicked.connect(lambda _, number=number: self.choose(number))
            line.addWidget(button)
        leave = QPushButton(close, autoDefault=False)
        leave.clicked.connect(self.reject)
        line.addWidget(leave)
        layout.addLayout(line)
        self.list.setCurrentRow(0 if texts else -1)
        self.update_buttons()

    def update_buttons(self):
        row = self.list.currentRow()
        for number, button in enumerate(self.buttons):
            reason = "項目を選んでください" if row < 0 else self.allowed(number, row)
            button.setEnabled(not reason)
            button.setToolTip(reason)

    def choose(self, number):
        if self.buttons and self.buttons[number].isEnabled():
            self.chosen = number, self.list.currentRow()
            self.accept()


class DeployDialog(Dialog):
    """出力する内容を確かめてから実行する。plan(寸法の切り上げ方) は (結果, 警告の文) を返す。"""

    def __init__(self, parent, name, plan):
        super().__init__(parent)
        self.setWindowTitle(f"{name} のデプロイ")
        self.setMinimumWidth(560)
        self.plan = plan
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.mode = QComboBox()
        for value, text in SIZE_MODES:
            self.mode.addItem(text, value)
        self.mode.currentIndexChanged.connect(self.show_plan)
        form.addRow("アトラスの寸法", self.mode)
        self.counts, self.atlas, self.files = QLabel(wordWrap=True), QLabel(), QLabel()
        form.addRow("出力対象", self.counts)
        form.addRow("アトラス", self.atlas)
        form.addRow("ファイル", self.files)
        self.verify = QCheckBox("出力後の見た目が制作データと同じことを、描き比べて確かめる")
        form.addRow(self.verify)
        self.title = QLabel()
        layout.addWidget(self.title)
        self.warnings = QListWidget(wordWrap=True, maximumHeight=160)
        layout.addWidget(self.warnings)
        line = QHBoxLayout()
        line.addStretch(1)
        self.run = QPushButton("デプロイ", default=True)
        self.run.clicked.connect(self.accept)
        cancel = QPushButton("閉じる", autoDefault=False)
        cancel.clicked.connect(self.reject)
        line.addWidget(self.run)
        line.addWidget(cancel)
        layout.addLayout(line)
        self.result_ = None
        self.show_plan()

    def show_plan(self):
        self.setEnabled(False)
        try:
            found = self.plan(self.mode.currentData())
        finally:
            self.setEnabled(True)
        self.run.setEnabled(found is not None)
        if found is None:
            return
        self.result_, warnings = found
        count, atlas = self.result_["counts"], self.result_["atlas"]
        self.counts.setText(f"レイヤー {count['layers']} 枚、属性 {count['attributes']} 件、チップ画像 {count['chipImages']} 件、"
                            f"要素画像 {count['elements']} 枚、アニメーション {count['animations']} 件")
        self.atlas.setText(f"{atlas['width']}×{atlas['height']} px" if atlas else "なし（配置されたチップがありません）")
        created, modified, deleted = (len(self.result_[f"{name}Files"]) for name in ("created", "modified", "deleted"))
        self.files.setText(f"追加 {created}、更新 {modified}、削除 {deleted}" if self.result_["changed"] else
                           "前回の出力と同じ内容です")
        self.title.setText(f"警告 {len(warnings)} 件" if warnings else "警告はありません")
        self.warnings.clear()
        self.warnings.addItems(warnings)
        self.warnings.setVisible(bool(warnings))
