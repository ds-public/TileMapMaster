"""ヘルプ。付属の説明書を、OS の既定のブラウザで開く。"""

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from ..core.problem import Problem

MANUAL = Path(__file__).resolve().parents[2] / "Manual"


def open_page(name):
    path = MANUAL / name
    if not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        raise Problem("READ_FAILED", f"説明書を開けません。{path}")
