"""制作データの PNG の読み書き。

コピー元: SpriteMaster sprite_master/adapters/png_io.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: 制作データ用の読み込みでは形式と寸法を固定した。外部 PNG では、反映しない情報の一覧も返す。
"""

from io import BytesIO
import struct
import zlib

import numpy as np
from PIL import Image

from ..core.problem import Problem


def read_element(raw, size):
    """制作データの要素画像。"""
    return read(raw, size, size)


def read(raw, expected_width, expected_height):
    """RGBA の配列で返す。展開前に形式と寸法を確かめる。"""
    try:
        if raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
            raise ValueError("PNG ではありません")
        width, height, depth, kind, _, _, interlace = struct.unpack(">IIBBBBB", raw[16:29])
        if (depth, kind, interlace) != (8, 6, 0):
            raise Problem("INVALID_IMAGE", "PNG は非インターレースの RGBA 各 8 ビットにしてください。")
        if (width, height) != (expected_width, expected_height):
            raise Problem("INVALID_IMAGE", f"寸法 {width}×{height} が、必要な {expected_width}×{expected_height} と一致しません。")
        with Image.open(BytesIO(raw), formats=["PNG"]) as image:
            _check_still(image)
            image.verify()
        with Image.open(BytesIO(raw), formats=["PNG"]) as image:
            pixels = np.array(image)
    except (struct.error, OSError, SyntaxError, ValueError, EOFError) as exc:
        raise Problem("INVALID_IMAGE", f"PNG を読み込めません。{exc}") from exc
    pixels.flags.writeable = False
    return pixels


def _check_still(image):
    if image.is_animated or "loop" in image.info:
        raise Problem("INVALID_IMAGE", "APNG は使用できません。")


def read_external(raw):
    """外部の PNG を RGBA 各 8 ビットに変換する。反映しない色情報の名前も返す。"""
    try:
        with Image.open(BytesIO(raw), formats=["PNG"]) as image:
            if max(image.size) > 4096:
                raise Problem("INVALID_IMAGE", "画像の各辺は 4,096 px 以下にしてください。", value=list(image.size))
            _check_still(image)
            notes = [label for key, label in (("icc_profile", "ICC プロファイル"), ("gamma", "ガンマ")) if key in image.info]
            image.verify()
        if raw[24] == 16:
            return _decode16(raw, *struct.unpack(">II", raw[16:24])), notes
        with Image.open(BytesIO(raw), formats=["PNG"]) as image:
            return np.array(image.convert("RGBA")), notes
    except (struct.error, zlib.error, OSError, SyntaxError, ValueError, EOFError, IndexError,
            Image.DecompressionBombError) as exc:
        raise Problem("INVALID_IMAGE", f"PNG を読み込めません。{exc}") from exc


def _decode16(raw, width, height):
    """16 ビットの PNG。Pillow は下位バイトを切り捨てる形式があるため、自分で展開して四捨五入する。"""
    channels = {0: 1, 2: 3, 4: 2, 6: 4}[raw[25]]
    steps = [(0, 0, 1, 1)] if not raw[28] else [
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]
    chunks, key = [], None
    position = 8
    while position < len(raw):
        size = int.from_bytes(raw[position:position + 4], "big")
        kind, data = raw[position + 4:position + 8], raw[position + 8:position + 8 + size]
        if kind == b"IDAT":
            chunks.append(data)
        elif kind == b"tRNS":
            key = np.frombuffer(data, ">u2")
        position += size + 12
    stride = channels * 2
    stream = zlib.decompressobj()
    data = stream.decompress(b"".join(chunks), height * (width * stride + 7) + 1)
    if not stream.eof:
        raise ValueError("画像データが途中で終わっています")
    out = np.empty((height, width, channels), np.uint16)
    position = 0
    for x, y, dx, dy in steps:
        view = out[y::dy, x::dx]
        if not view.size:
            continue
        length = stride * view.shape[1]
        prior = bytearray(length)
        for row in view:
            method = data[position]
            line = bytearray(data[position + 1:position + 1 + length])
            position += length + 1
            if method > 4:
                raise ValueError("フィルターの種類が正しくありません")
            if method:
                for i, value in enumerate(line):
                    a = line[i - stride] if i >= stride else 0
                    b = prior[i]
                    c = prior[i - stride] if i >= stride else 0
                    p = a + b - c
                    predict = min((a, b, c), key=lambda k: abs(p - k))
                    line[i] = (value + (0, a, b, (a + b) // 2, predict)[method]) & 255
            row[:] = np.frombuffer(line, ">u2").reshape(-1, channels)
            prior = line
    if position != len(data):
        raise ValueError("画像データの長さが正しくありません")
    result = np.full((height, width, 4), 255, np.uint8)
    values = (out.astype(np.uint32) + 128) // 257
    result[..., :3] = values[..., :1 if channels < 3 else 3]
    if channels in (2, 4):
        result[..., 3] = values[..., -1]
    elif key is not None:
        result[..., 3][(out == key).all(axis=2)] = 0
    return result


def encode(pixels):
    buffer = BytesIO()
    Image.fromarray(pixels).save(buffer, "PNG", compress_level=6, optimize=False)
    return buffer.getvalue()
