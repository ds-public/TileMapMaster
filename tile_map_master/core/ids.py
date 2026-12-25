"""ID の規則。"""

import re

from .problem import Problem

RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"{p}{n}" for p in ("COM", "LPT") for n in range(10))}


def check_id(text, kind=None):
    """使えない ID なら INVALID_ID。kind が chip のときは固定フォルダ名も禁じる。"""
    if not isinstance(text, str) or not re.fullmatch("[A-Za-z0-9_-]{1,64}", text):
        raise Problem("INVALID_ID", f"ID は半角英数字・_・- の 1～64 文字で指定してください。{text}", value=text)
    if text.upper() in RESERVED or (kind == "chip" and text.casefold() == "palettes"):
        raise Problem("INVALID_ID", f"{text} は予約されているため使えません。", value=text)
    return text


def clashes(names):
    """大文字小文字だけが異なる名前の組を返す。"""
    groups = {}
    for name in names:
        groups.setdefault(name.casefold(), []).append(name)
    return [group for group in groups.values() if len(group) > 1]
