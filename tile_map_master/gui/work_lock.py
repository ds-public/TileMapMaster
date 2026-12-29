"""AI の作業中に画面を暗くして操作を止め、終わったら変更を読み直す。

コピー元: SpriteMaster sprite_master/gui/work_lock.py
コミット: 9608e51
変更点: 未保存の変更の確認は、作業を宣言しない書き込みと同じ処理（Window.make_way）を使う。
"""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..adapters import work
from ..adapters.locking import editing
from ..application.saving import reclaim
from ..core.problem import Problem
from .tips import Tips

# この秒数 AI の操作がなければ、止まっている可能性を知らせる。
QUIET = 120
E = QEvent.Type
BLOCKED = frozenset((
    E.MouseButtonPress, E.MouseButtonRelease, E.MouseButtonDblClick, E.MouseMove, E.Wheel, E.KeyPress, E.KeyRelease,
    E.InputMethod, E.ShortcutOverride, E.Shortcut, E.ContextMenu, E.DragEnter, E.DragMove, E.Drop,
    E.TouchBegin, E.TouchUpdate, E.TouchEnd, E.TabletPress, E.TabletMove, E.TabletRelease))


class Guard(QObject):
    """許した部品のほかへの入力を捨てる。"""

    def __init__(self, parent, allowed):
        super().__init__(parent)
        self.allowed = allowed

    def eventFilter(self, target, event):
        if event.type() not in BLOCKED or QApplication.activeModalWidget():
            return False
        # ショートカットは部品以外にも届く。それ以外は、部品に届いた時点で止める。
        return event.type() == E.Shortcut or isinstance(target, QWidget) and target not in self.allowed


class Curtain(QWidget):
    """窓全体を覆う暗い幕。強制解除だけを受け付ける。"""

    def __init__(self, window, release):
        super().__init__(window)
        self.confirming, self.problem = False, ""
        self.work = work.Work()
        # 画面全体のスタイルで塗られる背景を消し、下の画面を透かす。
        self.setObjectName("curtain")
        self.setStyleSheet("QLabel { background: transparent; }")
        layout = QVBoxLayout(self)
        layout.addStretch()
        self.title, self.text, self.detail = QLabel("AI が作業中です"), QLabel(), QLabel()
        for label, style in ((self.title, "font-size: 38px; font-weight: bold; color: white;"),
                             (self.text, "font-size: 18px; color: white;"), (self.detail, "")):
            # AI が渡した文字列を、書式として解釈させない。
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setStyleSheet(style)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setWordWrap(True)
            layout.addWidget(label)
        layout.addSpacing(24)
        line = QHBoxLayout()
        layout.addLayout(line)
        layout.addStretch()
        line.addStretch()
        self.ask, self.accept, self.cancel = (QPushButton(text) for text in ("強制解除", "解除する", "やめる"))
        for button in (self.ask, self.accept, self.cancel):
            button.setMinimumSize(120, 34)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            line.addWidget(button)
        line.addStretch()
        self.ask.clicked.connect(lambda: self.confirm(True))
        self.accept.clicked.connect(release)
        self.cancel.clicked.connect(lambda: self.confirm(False))
        self.guard = Guard(self, (self.ask, self.accept, self.cancel))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        window.installEventFilter(self)
        self.hide()

    def eventFilter(self, target, event):
        if event.type() == E.Resize:
            self.setGeometry(self.parentWidget().rect())
        return False

    def start(self, current):
        self.confirming, self.problem = False, ""
        self.setGeometry(self.parentWidget().rect())
        self.display(current)
        self.show()
        self.raise_()
        self.setFocus()
        # すべての部品の入力が通るため、必要な間だけ組み込む。
        QApplication.instance().installEventFilter(self.guard)

    def stop(self):
        QApplication.instance().removeEventFilter(self.guard)
        self.hide()

    def confirm(self, on):
        self.confirming, self.problem = on, ""
        self.display(self.work)

    def fail(self, text):
        self.confirming, self.problem = False, text
        self.display(self.work)

    def display(self, current):
        self.work = current
        self.text.setText(current.text)
        quiet = current.quiet >= QUIET
        if self.problem:
            detail = self.problem
        elif self.confirming:
            detail = "解除すると、AI は作業を始め直すまで変更できません。\n途中まで進んだ作業が残る場合があります。解除しますか？"
        else:
            detail = f"経過 {int(current.elapsed) // 60} 分 {int(current.elapsed) % 60:02d} 秒"
            if quiet:
                detail += (f"\nAI の最後の操作から {int(current.quiet) // 60} 分が過ぎました。"
                           f"{work.TIMEOUT // 60} 分になると、自動で解除します。")
        self.detail.setText(detail)
        color = "#FFB454" if quiet or self.confirming or self.problem else "#CCCCCC"
        self.detail.setStyleSheet(f"font-size: 14px; color: {color};")
        self.ask.setVisible(not self.confirming)
        self.accept.setVisible(self.confirming)
        self.cancel.setVisible(self.confirming)

    def paintEvent(self, event):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 185))


class WorkLock:
    """開いているプロジェクトの作業状態を見て、操作を止める、戻す。"""

    def __init__(self, window):
        self.window = window
        self.root = self.presence = None
        self.suspended = False
        self.curtain = Curtain(window, self.release)

    def join(self, root):
        """プロジェクトを開いたことを記録する。AI の作業中なら、操作を止めた状態で始める。"""
        self.leave()
        presence = work.screen(root)
        presence.__enter__()
        self.root, self.presence = root, presence
        current = work.read(root)
        if current.state == work.ACTIVE:
            self.suspend(current)

    def leave(self):
        presence, self.root, self.presence = self.presence, None, None
        if self.suspended:
            self.suspended = False
            self.curtain.stop()
        if presence:
            presence.__exit__(None, None, None)

    def suspend(self, current):
        self.suspended = True
        Tips.shared().hide()
        self.window.player.close()
        self.curtain.start(current)
        self.window.update_status()

    def check(self):
        """状態の変化に応じる。未保存の変更の扱いを決める必要があれば、その要求を返す。"""
        current = work.read(self.root)
        if self.suspended:
            if current.state == work.ACTIVE:
                self.curtain.display(current)
            else:
                try:
                    self.finish(current)
                except (Problem, OSError) as exc:
                    # AI の書き込みが終わるのを待つ場合のほかは、戻せない理由を示して、次の確認でやり直す。
                    if getattr(exc, "code", "") not in ("SESSION_LOCKED", "SESSION_BUSY"):
                        self.curtain.fail(str(exc))
        elif current.state in (work.REQUESTED, work.ACTIVE):
            return current
        elif current.state == work.EXPIRED:
            work.answer(self.root, current, work.IDLE)
        return None

    def waits(self, current):
        return work.read(self.root).same(current)

    def give(self, current):
        """操作を AI に渡す。ほかの画面が編集中なら、その画面が答えるのを待つ。"""
        try:
            with editing(self.root, "GUI"):
                if not work.answer(self.root, current, work.ACTIVE):
                    return
        except Problem as exc:
            if exc.code != "SESSION_LOCKED":
                raise
            return
        self.suspend(current)

    def refuse(self, current, reason):
        work.answer(self.root, current, work.REFUSED, reason)

    def release(self):
        try:
            self.finish(work.read(self.root), forced=True)
        except (Problem, OSError) as exc:
            locked = getattr(exc, "code", "") in ("SESSION_LOCKED", "SESSION_BUSY")
            self.curtain.fail("AI がファイルを書き込んでいるため、まだ解除できません。少し待ってからやり直してください。"
                              if locked else str(exc))

    def finish(self, current, forced=False):
        """AI の書き込みが終わっていることを確かめてから、操作を戻す。書き込み中なら例外になり、止めたままにする。"""
        forced = forced and current.state == work.ACTIVE
        reclaim(self.root, current, work.RELEASED if forced else work.IDLE if current.state == work.EXPIRED else None)
        self.suspended = False
        self.curtain.stop()
        self.window.resumed("強制解除しました" if forced else "AI の操作が途絶えたため、操作できるように戻しました"
                            if current.state == work.EXPIRED else "AI の作業が終わりました")
