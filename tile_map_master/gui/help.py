"""ヘルプ。付属の説明書とリリースノートを、OS の既定のブラウザで開く。"""

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from ..core.problem import Problem

ROOT = Path(__file__).resolve().parents[2]


def open_page(name):
    path = ROOT / name
    if not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        raise Problem("READ_FAILED", f"ページを開けません。{path}")
