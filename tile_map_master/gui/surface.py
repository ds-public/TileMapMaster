"""マップ、画像、プレビューの各モードで共通の描画面。画像の 1 画素を、画面の物理 1 画素に対応させる。

右ドラッグの判定のコピー元: SpriteMaster sprite_master/gui/panels.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: スクロールバーの代わりに、移動量を描画面へ渡す。
"""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QWidget

from ..core.rendering import ZOOMS

THRESHOLD = 16


class Surface(QWidget):
    zooms = ZOOMS

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(200, 150)
        self.tab = None
        self.space = False
        # 表示の移動中に使う、押した位置・直前の位置・しきい値を超えたかどうか。
        self.pan_button = None

    # ---- 描画

    def extent(self):
        """物理画素での幅と高さ。"""
        ratio = self.devicePixelRatioF()
        return max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.tab is None:
            painter.fillRect(self.rect(), Qt.GlobalColor.black)
            return
        ratio = self.devicePixelRatioF()
        image = self.picture(*self.extent())
        image.setDevicePixelRatio(ratio)
        painter.drawImage(QPointF(0, 0), image)
        # 以後は物理画素の座標で描く。
        painter.scale(1 / ratio, 1 / ratio)
        self.decorate(painter)
        painter.end()

    def picture(self, width, height):
        """物理画素と同じ寸法の QImage。"""
        pixels = self.render(width, height)
        height, width = pixels.shape[:2]
        image = QImage(pixels.data, width, height, width * 4, QImage.Format.Format_RGBX8888)
        # QImage は画素を複製しないため、描き終わるまで配列を残す。
        self.drawn_pixels = pixels
        return image

    def render(self, width, height):
        raise NotImplementedError

    def decorate(self, painter):
        pass

    # ---- 操作

    def place(self, event):
        position = event.position() * self.devicePixelRatioF()
        return position.x(), position.y()

    def mousePressEvent(self, event):
        button = event.button()
        if self.tab is None or self.pan_button is not None:
            return
        if button == Qt.MouseButton.RightButton or button == Qt.MouseButton.MiddleButton \
                or button == Qt.MouseButton.LeftButton and self.space:
            self.pan_button = button
            self.pan_from = self.pan_last = event.position()
            # 右ボタンだけは、クリックと区別するためにしきい値を設ける。
            self.panned = button != Qt.MouseButton.RightButton
        elif button == Qt.MouseButton.LeftButton:
            self.press(*self.place(event), event.modifiers())

    def mouseMoveEvent(self, event):
        if self.tab is None:
            return
        if self.pan_button is None:
            self.hover(*self.place(event), bool(event.buttons() & Qt.MouseButton.LeftButton))
            return
        position = event.position()
        total = position - self.pan_from
        if not self.panned and total.x() ** 2 + total.y() ** 2 < THRESHOLD ** 2:
            return
        self.panned = True
        moved = (position - self.pan_last) * self.devicePixelRatioF()
        self.pan_last = position
        self.pan(moved.x(), moved.y())
        self.update()

    def mouseReleaseEvent(self, event):
        if self.tab is None:
            return
        if event.button() == self.pan_button:
            self.pan_button = None
            if not self.panned:
                self.pick(*self.place(event))
        elif event.button() == Qt.MouseButton.LeftButton and self.pan_button is None:
            self.release()

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def wheelEvent(self, event):
        steps = event.angleDelta().y()
        if self.tab is None or not steps:
            return
        place = self.zooms.index(self.zoom) + (1 if steps > 0 else -1)
        if 0 <= place < len(self.zooms):
            self.set_zoom(self.zooms[place], self.place(event))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self.space = True
                self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.release_space()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self.release_space()
        super().focusOutEvent(event)

    def release_space(self):
        self.space = False
        self.unsetCursor()

    def press(self, x, y, modifiers):
        pass

    def hover(self, x, y, held):
        pass

    def release(self):
        pass

    def pick(self, x, y):
        pass

    def pan(self, x, y):
        pass
