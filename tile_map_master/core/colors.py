"""色の文字列表記。#AARRGGBB と #RRGGBB を読み、#AARRGGBB（大文字 8 桁）で書く。

画素配列と計算は RGBA 順で、文字列の並びを知るのはこのモジュールだけにする。

コピー元: SpriteMaster sprite_master/core/colors.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: 旧形式の変換を除き、エラーコードを TileMapMaster に合わせた。
"""

import re

import numpy as np

from .problem import Problem

NOTATION = "色は #AARRGGBB か #RRGGBB で指定してください"
PATTERN = "#(?:[0-9A-Fa-f]{2})?[0-9A-Fa-f]{6}"


def canonical(text):
    """6 桁には A=FF を補い、大文字 8 桁へ揃える。"""
    if not isinstance(text, str) or not re.fullmatch(PATTERN, text):
        raise Problem("INVALID_VALUE", f"{text}　{NOTATION}", value=text)
    return "#" + text[1:].upper().rjust(8, "F")


def rgba(text):
    """RGBA 順の uint8 配列。"""
    value = np.frombuffer(bytes.fromhex(canonical(text)[1:]), dtype=np.uint8)
    return value[[1, 2, 3, 0]]


def hex_color(pixel):
    """RGBA 順の 4 成分（0～255 の整数）から正式表記を作る。"""
    r, g, b, a = (int(n) for n in pixel)
    return f"#{a:02X}{r:02X}{g:02X}{b:02X}"
