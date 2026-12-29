"""見本のプロジェクト Samples/Ruins を、CLI の操作だけで作り直す。

絵をまとまり（柱、床など）ごとに描き、8×8 px のチップに切り分けて登録し、レイヤーへ並べる。
使い方: python ai_temporary/tools/make_ruins.py 作る場所
作る場所は、空か、まだないフォルダに限る。
"""

import json
from math import atan2, cos, hypot, pi, sin
from pathlib import Path
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tile_map_master.cli import execute  # noqa: E402

MAP = "ruins_01"
SIZE = 8
# 384×216 px の画面で、横 4 画面、縦 2 画面。
WIDTH, HEIGHT = 192, 54
# 下の階の天井（上の階の床の下）と、水面の行。
CEILING, WATER = 27, 52
# 明るさの段階。暗い順に並べる。
RAMPS = dict(
    stone=("石", "040A08 0A1A10 12301A 1A4622 296429 3B7C30 4E963A 6DB44A 9BD065 CDEE96"),
    brick=("煉瓦", "070B06 10160A 1B2210 283015 384019 4A5220 60682C 7C843E"),
    ruin=("遠い遺跡", "050B0A 08130F 0D1F16 14301F 1D432A 295A38 3B7348"),
    far=("最も遠い壁", "030607 050B0B 08110F 0B1814 0F211A 142C22"),
    fall=("滝", "0A2A2C 114246 1C6264 2F8A86 5DB8AE A8E6DA"),
    water=("水面", "02090B 041215 071D20 0C2C2E 144442 236660 4C9C90 9ADCCB"),
    leaf=("つた", "0C1C08 1C3C0C 34660F 58941A 86C82A C4F052"),
    metal=("金具", "140C08 2E1E10 5A4020 8E6C38 C8A262 F4DCA0"),
    fire=("炎", "7A1808 C83C0A F07C16 FFBC34 FFF0A0 FFFFFF"),
    shade=("手前の影", "010302 030806 07120C 0E2114"),
)
RAMPS = {key: (name, [tuple(bytes.fromhex(c)) for c in colors.split()]) for key, (name, colors) in RAMPS.items()}


class Picture:
    """描く面。段階で塗り、色は RAMPS から取る。"""

    def __init__(self, columns, rows, frames=1):
        self.pixels = np.zeros((frames, rows * SIZE, columns * SIZE, 4), np.uint8)

    def dot(self, x, y, ramp, level, frame=None, alpha=255):
        if 0 <= x < self.pixels.shape[2] and 0 <= y < self.pixels.shape[1]:
            colors = RAMPS[ramp][1]
            level = min(max(int(round(level)), 0), len(colors) - 1)
            self.pixels[slice(None) if frame is None else frame, y, x] = (*colors[level], alpha)

    def erase(self, x, y):
        if 0 <= x < self.pixels.shape[2] and 0 <= y < self.pixels.shape[1]:
            self.pixels[:, y, x] = 0


def noise(seed, width=32, height=32, coarse=3):
    """上下左右につながる、-1〜1 のむら。"""
    values = np.random.default_rng(seed).random((height, width))
    for _ in range(coarse):
        values = (values * 2 + sum(np.roll(values, 1, axis) + np.roll(values, -1, axis) for axis in (0, 1))) / 6
    values -= values.mean()
    return values / np.abs(values).max()


ROUGH = noise(3, coarse=2)
FINE = noise(9, coarse=1)


def block(pic, x, y, width, height, ramp="stone", base=5.0, seed=0, shade=lambda x: 0, bright=1.6):
    """角の欠けた石。上と左が明るく、右と下に 1 px の目地を残す。"""
    for v in range(height):
        for u in range(width):
            right, bottom = u == width - 1, v == height - 1
            corner = (u in (0, width - 2)) and (v in (0, height - 2))
            mottle = ROUGH[(v + seed * 7) % 32, (u + seed * 11) % 32]
            level = base + mottle * 1.7 + FINE[(v + seed * 5) % 32, (u + seed * 3) % 32] * 0.8
            if right or bottom or corner:
                level = base * 0.12
            elif v == 0:
                level = base + bright + mottle * 1.5
            elif v == 1:
                level += bright * 0.45
            elif u == 0:
                level += bright * 0.35
            elif v == height - 2:
                level -= 1.6
            elif v == height - 3 or u == width - 2:
                level -= 0.9
            pic.dot(x + u, y + v, ramp, level + shade(x + u))


def bricks(pic, inside, ramp, base, width=16, height=8, bright=0.9):
    """inside(x, y) が真の画素に、段ごとに半分ずらした煉瓦を敷く。32 px 四方で繰り返す。"""
    _, rows, columns, _ = pic.pixels.shape
    for y in range(rows):
        for x in range(columns):
            if not inside(x, y):
                continue
            line = y // height
            u, v = (x + line % 2 * (width // 2)) % width, y % height
            which = ((x + line % 2 * (width // 2)) // width % (32 // width) * 5 + line % (32 // height) * 3) % 7
            level = base + (which - 3) * 0.22 + ROUGH[y % 32, x % 32] * 1.2 + FINE[y % 32, x % 32] * 0.5
            if u == width - 1 or v == height - 1:
                level = base * 0.2
            elif v == 0:
                level += bright
            elif v == height - 2 or u == width - 2:
                level -= 0.8
            pic.dot(x, y, ramp, level)


# ---- 近景


def pillar(panel):
    """幅 40 px、高さ 168 px の柱。panel なら、中ほどを彫り込みのある石にする。"""
    pic = Picture(5, 21)

    def round_(x):
        # 丸みを出すため、左右の端を暗くする。
        side = abs(x - 17.5) / 16
        return 0.5 - 2.6 * max(0, side - 0.45) - (0.5 if x > 24 else 0)

    def shaft(y, height, seed, split=0, base=4.6):
        block(pic, 6, y, 6, height, base=base - 1.7, seed=seed + 1, bright=0.7)
        block(pic, 28, y, 6, height, base=base - 2.1, seed=seed + 2, bright=0.5)
        if split:
            block(pic, 11, y, split, height, base=base, seed=seed + 3)
            block(pic, 11 + split, y, 18 - split, height, base=base - 0.3, seed=seed + 4)
        else:
            block(pic, 11, y, 18, height, base=base, seed=seed)

    def band(y, height, left, width, seed, cuts, base=5.4):
        edges = [0, *cuts, width]
        for number, (start, end) in enumerate(zip(edges, edges[1:])):
            block(pic, left + start, y, end - start, height, base=base - 0.25 * number, seed=seed + number, shade=round_, bright=2.2)

    shaft(0, 13, 20)
    band(13, 13, 0, 40, 3, (13, 27), 5.6)
    # 柱頭の下は、下へ向かって細くなる。
    for step, height in enumerate((4, 4, 4)):
        block(pic, 4 + step * 2, 26 + step * 4, 32 - step * 4, height + 1, base=4.4 - step * 0.7, seed=30 + step, shade=round_, bright=1)
    shaft(38, 16, 12)
    band(54, 10, 4, 32, 40, (15,))
    if panel:
        shaft(64, 14, 7)
        shaft(78, 34, 15, base=4.2)
        for y in range(82, 107):
            for x in range(14, 26):
                edge = x in (14, 25) or y in (82, 106)
                pic.dot(x, y, "stone", 1.2 if edge else 3.6 + ROUGH[y % 32, x % 32] * 1.6 + (1.4 if x == 15 or y == 105 else 0))
    else:
        shaft(64, 17, 23, 11)
        shaft(81, 15, 17)
        shaft(96, 16, 27, 7)
    band(112, 11, 2, 36, 44, (17,), 5.6)
    shaft(123, 18, 33, base=4.0)
    block(pic, 4, 141, 16, 13, base=4.0, seed=51, shade=round_)
    block(pic, 20, 141, 16, 13, base=3.7, seed=52, shade=round_)
    block(pic, 2, 154, 11, 14, base=3.9, seed=53, shade=round_)
    block(pic, 13, 154, 14, 14, base=4.1, seed=54, shade=round_)
    block(pic, 27, 154, 11, 14, base=3.4, seed=55, shade=round_)
    return pic


def broken(source, top, bottom, upward):
    """柱の top〜bottom 段目を写し、折れた端をぎざぎざに欠く。upward なら上の端が折れている。"""
    pic = Picture(5, bottom - top)
    pic.pixels[:] = source.pixels[:, top * SIZE:bottom * SIZE]
    rows = pic.pixels.shape[1]
    depth = [3, 4, 2, 5, 7, 6, 9, 8, 11, 12, 10, 13, 9, 7, 8, 5, 6, 3, 4, 2]
    for x in range(40):
        lost = depth[(x // 2 + (0 if upward else 7)) % 20] + x % 2
        for n in range(lost):
            pic.erase(x, n if upward else rows - 1 - n)
        edge = lost if upward else rows - 1 - lost
        if pic.pixels[0, edge, x, 3]:
            pic.dot(x, edge, "stone", 6 if upward else 1)
    return pic


def floor():
    """歩ける石の床。幅 64 px で繰り返す。"""
    pic = Picture(8, 2)
    for number in range(4):
        block(pic, number * 16, 0, 16, 12, base=5.9 + (number % 3) * 0.25, seed=60 + number * 3, bright=2.4)
        for x in range(16):
            for y in range(12, 16):
                pic.dot(number * 16 + x, y, "stone", 0 if y < 14 else 1 + (ROUGH[y, x + number] > 0.2))
        # 目地からたれる苔。
        for x, length in ((3 + number, 2), (4 + number, 3), (10 - number, 2)):
            for n in range(length):
                pic.dot(number * 16 + x, 11 + n, "stone", 5 - n)
    return pic


def masonry():
    """床の下と壁に使う石積み。32 px 四方で繰り返す。"""
    pic = Picture(4, 4)
    bricks(pic, lambda x, y: True, "stone", 2.9)
    return pic


def ledge():
    """つり下げた足場。左端、中（繰り返す）、右端。"""
    pic = Picture(4, 2)
    for start, width, seed in ((0, 9, 71), (9, 14, 75), (23, 9, 79)):
        block(pic, start, 0, width, 9, base=5.6, seed=seed, bright=2.3)
    for x in range(1, 31):
        length = 2 + int((ROUGH[5, x] + 1) * 2.6)
        for n in range(length):
            pic.dot(x, 9 + n, "stone", 3.2 - n * 0.6)
    return pic


def water():
    """水面。上の端が光り、床の石が揺れて映る。幅 32 px、4 コマ。"""
    pic = Picture(4, 2, 4)
    for frame in range(4):
        for y in range(16):
            shift = round(1.4 * sin(2 * pi * frame / 4 + y * 0.9))
            for x in range(32):
                u = (x + shift) % 32
                level = 1.6 + ROUGH[y * 2 % 32, u] * 1.1 - y * 0.06
                if y < 9 and u % 16 not in (0, 15):
                    level += 1.1 - y * 0.08
                if y in (4, 8, 13) and (u * 3 + y * 5) % 32 < 11:
                    level += 1.5
                if y == 0:
                    level = 4.6 + (FINE[frame * 5, u] > 0) * 1.6
                if y == 1:
                    level = 3 + FINE[7 + frame, u]
                pic.dot(x, y, "water", level, frame)
    return pic


# ---- 飾り


def torch():
    """壁のたいまつ。まわりの石が照らされて見えるよう、半透明の光を重ねる。4 コマ。"""
    pic = Picture(5, 6, 4)
    for y in range(48):
        for x in range(40):
            distance = hypot(x - 19.5, y - 20)
            alpha = 78 if distance < 9 else 52 if distance < 14 else 28 if distance < 19.5 else 0
            if alpha:
                pic.pixels[:, y, x] = (255, 150, 40, alpha)
    for frame in range(4):
        sway = (0, 1, 0, -1)[frame]
        tall = (21, 23, 20, 22)[frame]
        for n in range(tall):
            y, part = 29 - n, n / tall
            center = 19.5 + sway * part * 2.2 + sin(n * 0.7 + frame * pi / 2) * part * 1.3
            half = 5.2 * (1 - part) ** 0.75 * (0.72 + 0.28 * sin(min(part * 5, pi)))
            for x in range(10, 30):
                gap = abs(x - center) / max(half, 0.6)
                if gap <= 1:
                    pic.dot(x, y, "fire", 4.9 - gap * 2.6 - part * 2.6, frame)
        # 飛ぶ火の粉。
        for x, y in ((14 + frame, 9 - frame * 2), (25 - frame, 12 - frame * 3)):
            pic.dot(x, y, "fire", 2, frame)
    art = ["mMYYYYYYMMMm", ".mMYMYMYMMm.", ".kmMYMYMMmk.", "..kmMMMMmk..", "...kmMMmk...", "....kMmk....", "....kYMk....", ".....km.....", ".....kk....."]
    stamp(pic, 14, 29, art, "metal", dict(k=0, m=2, M=3, Y=5))
    return pic


def stamp(pic, left, top, art, ramp, levels):
    for y, line in enumerate(art):
        for x, letter in enumerate(line):
            if letter in levels:
                pic.dot(left + x, top + y, ramp, levels[letter])


LEAF = [".ab.", "abcb", "bcdc", ".bc."]


def ivy(rows, end):
    """たれ下がるつた。茎は 32 px で 1 周し、上下につながる。"""
    pic = Picture(2, rows)
    for y in range(rows * SIZE):
        pic.dot(round(7.5 + 1.8 * sin(2 * pi * y / 32)), y, "leaf", 1.6)
    levels = dict(a=2, b=3, c=4, d=5)
    for number, y in enumerate(range(0, rows * SIZE - 3, 4)):
        if end and y > rows * SIZE - 8:
            continue
        center = round(7.5 + 1.8 * sin(2 * pi * y / 32))
        art = LEAF if number % 2 else [line[::-1] for line in LEAF]
        reach = (4, 5, 3, 5)[number % 4] if not end else 4 - number % 3
        stamp(pic, center - reach if number % 2 else center + reach - 3, y, art, "leaf", levels)
        if number % 3 == 0:
            stamp(pic, center - 1, y + 1, [".b.", "bca", ".a."], "leaf", levels)
    return pic


def chain():
    pic = Picture(1, 2)
    stamp(pic, 1, 0, [".mMm.", "mY.Mm", "M...M", "M...M", "Y...M", "M...m", "mM.mk", ".mMk."], "metal", dict(k=1, m=2, M=3, Y=4))
    stamp(pic, 2, 7, [".Y.", "kMm", "kYm", "kMm", "kMm", "kYm", "kMm", "kMm", ".M."], "metal", dict(k=1, m=2, M=3, Y=5))
    return pic


def tufts():
    """床から生える草。3 種類を横に並べる。"""
    pic = Picture(3, 1)
    for left, art in ((0, ["........", "........", "......b.", ".c...b..", ".bc..b.c", "..b.ab.b", ".ababab.", "aabbabaa"]),
                      (8, ["........", "...d....", "..cb..c.", "...b.cb.", ".d.bab..", "..bab..c", ".abbabb.", "aababbaa"]),
                      (16, ["........", "........", "........", "........", "....c...", ".c..b.b.", ".ab.abb.", "aababbaa"])):
        stamp(pic, left, 0, art, "leaf", dict(a=1, b=3, c=4, d=5))
    return pic


def props():
    """つぼ、宝箱、骨、がれき。左から 2、2、2、2 チップ。"""
    pic = Picture(8, 2)
    stamp(pic, 2, 2, ["...kkkkkk...", "..kMYYMMmk..", "...kmMmmk...", "...kMYMmk...", "..kMYMMMmk..", ".kMYYMMMMmk.", ".kMYMMMMMmk.",
                      ".kYkMkMkMkk.", ".kMMkMkMkmk.", ".kMMMMMMmmk.", ".kmMMMMMmmk.", "..kmMMMmmk..", "...kmmmmk...", "...kkkkkk..."],
          "metal", dict(k=0, m=2, M=3, Y=4))
    stamp(pic, 16, 4, [".kkkkkkkkkkkkkk.", "kMYYMMMMMMYYMMmk", "kMYMmmmmmmMYMmmk", "kMYMmmmmmmMYMmmk", "kkkkkkYYYYkkkkkk", "kMYMkkYkkYkMYMmk",
                       "kMYMmmYYYYmMYMmk", "kMYMmmmYYmmMYMmk", "kMYMmmmmmmmMYMmk", "kMYMmmmmmmmMYMmk", "kmMmkkkkkkkmMmkk", "kkkkkkkkkkkkkkkk"],
          "metal", dict(k=0, m=1.6, M=3, Y=5))
    stamp(pic, 33, 7, ["..kkkkkk......", ".kYYYYYMk.....", "kYYYYYYMMk....", "kYkkYkkYMk....", "kYkkYkkYMk.k.k", ".kYYkYYMkkYkYk", ".kMYMYMk.kYYMk",
                       "..kkkkk.kMkkMk"], "metal", dict(k=0, m=2, M=4, Y=5))
    for x, y, width, height, seed in ((48, 8, 9, 8, 81), (56, 11, 7, 5, 84), (50, 3, 7, 6, 87)):
        block(pic, x, y, width, height, base=4.4, seed=seed)
    return pic


# ---- 遠景


def arcade():
    """煉瓦のアーチが並ぶ壁。幅 120 px で繰り返し、上下に 2 段ある。開口は透けて奥が見える。"""
    pic = Picture(15, 46)
    center, radius, ring, stage = 60, 33, 10, 160

    def top(y):
        # 段の境で、アーチの中心の高さを切り替える。
        return 66 + stage * (y >= 24 + stage)

    def solid(x, y):
        far = abs(x + 0.5 - center)
        return far > radius if y >= top(y) else hypot(far, top(y) - y) > radius

    bricks(pic, lambda x, y: solid(x, y), "brick", 2.5, bright=0.7)
    for y in range(368):
        for x in range(120):
            across, up = x + 0.5 - center, top(y) - y - 0.5
            far = hypot(across, max(up, 0))
            if not radius < far <= radius + ring:
                continue
            deep = far - radius
            if up > 0:
                place = atan2(up, across) / pi * 11
                along = place % 1
                joint, which = along < 0.085, int(place)
                light = 0.8 * sin(atan2(up, across))
            else:
                along = (y - top(y)) % 8 / 8
                joint, which, light = along > 0.86, (y - top(y)) // 8 % 4, -0.2
            level = 4.0 + (which * 5 % 4 - 1.5) * 0.3 + light + ROUGH[y % 32, x % 32] * 1.2
            if joint or deep > ring - 1.1:
                level = 0.7
            elif deep < 1.2:
                level = 1.6
            elif deep > ring - 2.3:
                level += 1
            pic.dot(x, y, "brick", level)
    # 上の段との境の、出っぱった石。
    for number in range(8):
        block(pic, number * 15, 22 + stage + number * 3 % 2, 15, 8, "brick", 3.7, 90 + number % 3, bright=1.4)
    return pic


def aqueduct():
    """橋の上半分。幅 32 px で 1 つのアーチ。"""
    pic = Picture(4, 5)
    for y in range(40):
        for x in range(32):
            across = abs(x - 15.5)
            gap = across < 11.5 if y >= 20 else hypot(across, 20 - y) < 11.5
            if y < 5:
                level = 5.2 - y * 0.6 + ROUGH[y, x] * 1.2 if x % 11 else 1.5
            elif gap:
                continue
            else:
                level = 3 + ROUGH[y % 32, x] * 1.3 - y * 0.02
                if y % 6 == 5:
                    level -= 1.2
                if y < 20 and hypot(across, 20 - y) < 13:
                    level += 1.3
                if y >= 20 and across < 12.5 and x > 15:
                    level += 1.2
            pic.dot(x, y, "ruin", level)
    return pic


def shelf():
    """滝を受ける岩棚。左端、中（繰り返す）、右端。下に根のような影がたれる。"""
    pic = Picture(6, 4)
    for x in range(48):
        edge = min(x, 47 - x)
        for y in range(max(0, 2 - edge // 2), 7 - (edge < 4) * 2):
            pic.dot(x, y, "ruin", 5 - y * 0.55 + ROUGH[y, x % 32] - (x % 13 == 0) * 2)
        length = int((ROUGH[11, x % 32] + 1) * 9 * min(1, edge / 12))
        for n in range(length):
            pic.dot(x, 7 + n, "ruin", 2.4 - n * 0.12)
    return pic


def waterfall():
    """流れ落ちる水。上下左右に繰り返す中ほど。2 チップ幅、4 コマ。"""
    pic = Picture(2, 1, 4)
    for frame in range(4):
        for y in range(8):
            for x in range(16):
                stripe = (0.2, 1.6, 2.6, 1.2, 3.1, 2.2, 0.8, 2.8, 3.6, 1.4, 2.4, 0.9, 3.2, 1.9, 1.3, 0.1)[x]
                fall = sin(2 * pi * ((y - frame * 2) / 8 + (x * 5 % 8) / 8))
                pic.dot(x, y, "fall", stripe + fall * 0.9, frame)
    return pic


def splash():
    """滝つぼのしぶき。後ろに滝の続きを描く。4 チップ幅、4 コマ。"""
    pic = Picture(4, 1, 4)
    pic.pixels[:, :, 8:24] = waterfall().pixels
    for frame in range(4):
        for x in range(32):
            across = abs(x - 15.5)
            rise = 5.5 - across * 0.36 + 1.5 * sin(x * 2.1 + frame * pi / 2)
            for n in range(max(0, round(rise))):
                pic.dot(x, 7 - n, "fall", 5.4 - n * 0.7 - across * 0.12, frame)
    return pic


def void():
    """最も奥の闇。うっすら見える柱とアーチが、132 px ごとに重なる。幅 64 px で繰り返す。"""
    pic = Picture(8, 33)
    for y in range(264):
        v = y % 132
        for x in range(64):
            level, across = 0.6, abs(x - 31.5)
            if v < 5:
                level = 3.4 - v * 0.5
            elif across > 21 or v < 32 and hypot(across, 32 - v) > 21:
                level = 2.2 if across > 23 else 3
                if v % 8 == 7 or (x + v // 8 * 6) % 12 == 0:
                    level -= 1
            elif 76 <= v < 80:
                level = 3
            elif 80 <= v < 104 and hypot(x % 16 - 7.5, max(0, 88 - v)) > 6:
                level = 2
            pic.dot(x, y, "far", level)
    return pic


# ---- 手前


def canopy():
    """画面の上の端にかかる、暗い葉。幅 128 px。"""
    pic = Picture(16, 5)
    for x in range(128):
        depth = 5 + 14 * max(0, cos((x - 34) / 34)) ** 2 * (x < 88) + 7 * max(0, sin((x - 84) / 12)) + 3 * sin(x * 1.1) + 2 * sin(x * 2.3)
        depth *= min(1, x / 10, (127 - x) / 10)
        for y in range(max(0, round(depth))):
            pic.dot(x, y, "shade", 1 + (ROUGH[y % 32, x % 32] > 0.25) + (y > depth - 2) * 0.8)
    for x, length in ((22, 34), (40, 27), (47, 37), (97, 25)):
        for y in range(length):
            pic.dot(x + round(1.4 * sin(y / 5)), y, "shade", 2)
            if y % 5 == 0:
                side = 1 if y % 10 else -1
                stamp(pic, x + side * 2 - 1, y, [".b.", "bcb", ".b."], "shade", dict(b=1, c=3))
    return pic


# ---- 組み立て

GROUND = dict(collision=dict(shape="Rectangle", x=0, y=0, width=8, height=8), strings=["ground"])
ONE_WAY = dict(collision=dict(shape="Rectangle", x=0, y=0, width=8, height=4), strings=["ground", "one_way"])


class Set:
    """まとまりを切り分けたチップ。同じ絵と同じ属性は 1 つにする。"""

    def __init__(self):
        self.operations = []
        self.images = {}
        self.attributes = {}
        self.parts = {}

    def add(self, key, name, memo, pic, rate=8, attribute=lambda column, row: {}):
        frames, height, width, _ = pic.pixels.shape
        rows, columns = height // SIZE, width // SIZE
        cells = pic.pixels.reshape(frames, rows, SIZE, columns, SIZE, 4).transpose(1, 3, 0, 2, 4, 5)
        self.parts[key] = names = np.full((rows, columns), None, object)
        for row in range(rows):
            for column in range(columns):
                tiles = cells[row, column]
                if not tiles[..., 3].any():
                    continue
                if (tiles == tiles[0]).all():
                    tiles = tiles[:1]
                place = f"{key}_{column:02}_{row:02}", f"{name} {column}-{row}", f"{memo}（左から {column}、上から {row}）"
                chip = self.chip(*place, tiles, rate)
                extra = attribute(column, row)
                found = chip, json.dumps(extra)
                if found not in self.attributes:
                    self.attributes[found] = place[0]
                    self.operations.append(dict(op="CreateAttribute", id=place[0], name=place[1], memo=place[2], chipImage=chip, **extra))
                names[row, column] = self.attributes[found]

    def chip(self, key, name, memo, tiles, rate):
        found = tiles.tobytes()
        if found in self.images:
            return self.images[found]
        mirrored = tiles[:, :, ::-1].tobytes()
        origin = self.images.get(mirrored) if len(tiles) == 1 else None
        self.images[found] = key
        if origin:
            # 左右を反転した絵があれば、画像を共有する。
            self.operations.append(dict(op="CreateChipImage", id=key, name=name, memo=memo, pose=dict(flipX=True),
                                        image=dict(chipImage=origin, element=f"{origin}_0")))
            return key
        self.operations.append(dict(op="CreateChipImage", id=key, name=name, memo=memo))
        for number, tile in enumerate(tiles):
            if number:
                self.operations.append(dict(op="CreateElement", element=f"{key}/{key}_{number}"))
            self.operations.append(dict(op="SetPixelMap", element=f"{key}/{key}_{number}", **drawing(tile)))
        if len(tiles) > 1:
            keys = [dict(frame=number, value=dict(element=f"{key}_{number}")) for number in range(len(tiles))]
            self.operations += [
                dict(op="CreateAnimation", chipImage=key, id="loop", name="くり返し", memo=f"{len(tiles)} 枚の絵を順に見せる",
                     frameRate=rate, durationFrames=len(tiles), tracks=dict(image=keys)),
                dict(op="SetChipImage", id=key, deployAnimation="loop")]
        return key


def drawing(tile):
    letters, legend, rows = {}, {".": None}, []
    for line in tile.tolist():
        text = ""
        for red, green, blue, alpha in line:
            if not alpha:
                text += "."
                continue
            color = f"#{alpha:02X}{red:02X}{green:02X}{blue:02X}"
            letter = letters.setdefault(color, chr(ord("a") + len(letters)))
            legend[letter] = color
            text += letter
        rows.append(text)
    return dict(legend=legend, rows=rows)


class Layer:
    def __init__(self, columns, rows=HEIGHT):
        self.cells = np.full((rows, columns), None, object)

    def put(self, part, column, row, columns=None, rows=None):
        """part を置く。columns か rows を指定すれば、その広さに繰り返す。空のところは書き換えない。"""
        height, width = part.shape
        for y in range(rows or height):
            for x in range(columns or width):
                name = part[y % height, x % width]
                if name and 0 <= row + y < self.cells.shape[0] and 0 <= column + x < self.cells.shape[1]:
                    self.cells[row + y, column + x] = name

    def operations(self, number):
        places = {}
        for y, x in zip(*np.nonzero(self.cells != None)):  # noqa: E711
            places.setdefault(self.cells[y, x], []).append([int(x), int(y)])
        return [dict(op="SetCells", layer=number, cells=cells, attribute=name) for name, cells in places.items()]


def build():
    """登録と配置の操作列。レイヤーは奥から順に並べる。"""
    chips = Set()
    whole, carved = pillar(False), pillar(True)
    chips.add("void", "遠い壁", "最も奥の闇に並ぶ柱とアーチ。横に 8 マスで繰り返す", void())
    chips.add("aqueduct", "水道橋", "遠くの橋。横に 4 マスで繰り返す", aqueduct())
    chips.add("shelf", "岩棚", "滝を受ける棚。中の 4 マスは横に繰り返せる", shelf())
    chips.add("fall", "滝", "流れ落ちる水。縦に繰り返す", waterfall(), 10)
    chips.add("splash", "滝のしぶき", "滝の下の端に置く", splash())
    chips.add("arcade", "煉瓦のアーチ", "開口の奥が見える壁。上下 2 段で、横に 15 マスで繰り返す", arcade())
    chips.add("pillar", "柱", "床から天井まで届く石の柱", whole)
    chips.add("carved", "彫り込みのある柱", "「柱」と同じ大きさで、中ほどだけが違う", carved)
    chips.add("hanging", "折れた柱の上", "天井から下がる側。下の端が折れている", broken(whole, 0, 9, False))
    chips.add("stump", "折れた柱の下", "床に残る側。上の端が折れている", broken(whole, 14, 21, True))
    chips.add("masonry", "石積み", "床の下と壁に使う。4 マス四方で繰り返す", masonry(), attribute=lambda column, row: GROUND)
    chips.add("floor", "石の床", "歩ける床の表面。横に 8 マスで繰り返し、下に「石積み」を置く", floor(), attribute=lambda column, row: GROUND)
    chips.add("ledge", "つり足場", "下から飛び乗れる足場。中の 2 マスは横に繰り返せる", ledge(),
              attribute=lambda column, row: ONE_WAY if row == 0 else {})
    chips.add("water", "水面", "画面の下の端の水。横に 4 マスで繰り返す", water(), 5, lambda column, row: dict(strings=["water"]))
    chips.add("torch", "たいまつ", "柱に重ねて置く。まわりの光は半透明", torch(), 9)
    chips.add("ivy", "つた", "天井から下げる。縦に 4 マスで繰り返し、下に「つたの先」を置く", ivy(4, False))
    chips.add("ivy_end", "つたの先", "「つた」の下の端", ivy(2, True))
    chips.add("chain", "鎖", "天井から下げる。縦に 2 マスで繰り返す", chain())
    chips.add("tuft", "草", "床の上に置く飾り", tufts())
    chips.add("prop", "置き物", "つぼ、宝箱、骨、がれき。2 マス四方で 1 つ", props())
    chips.add("canopy", "手前の葉", "画面の上の端にかかる暗い葉", canopy())
    part = chips.parts

    # 奥のレイヤーは、カメラが上下の端まで動いても画面を覆う高さにする。216 px に、動く量（216 px × 係数）を足す。
    far = Layer(48, 33)
    far.put(part["void"], 0, 0, 48)

    middle = Layer(60, 38)
    for column, row, count in ((2, 20, 4), (23, 19, 3), (41, 21, 4), (12, 5, 4), (34, 3, 3), (50, 7, 3)):
        middle.put(part["aqueduct"], column, row, count * 4)
        middle.put(shelf_of(part["shelf"], count * 4 + 2), column - 1, row + 5)
    # (滝の左の列、上の行、下の行)
    for column, top, bottom in ((7, 25, 30), (14, 15, 20), (26, 24, 29), (34, 14, 19), (45, 26, 30), (53, 16, 21),
                                (5, 2, 9), (21, 10, 14), (40, 8, 12), (55, 1, 7)):
        middle.put(part["fall"], column, top, 2, bottom - top)
        middle.put(part["splash"], column - 1, bottom - 1)
        middle.put(shelf_of(part["shelf"], 8)[:3], column - 3, bottom)
        middle.put(shelf_of(part["shelf"], 4)[:1], column - 1, top - 1)

    arches = Layer(60, 46)
    arches.put(part["arcade"], 0, 0, 60)

    main, decoration = Layer(WIDTH), Layer(WIDTH)
    lower, upper = np.full(WIDTH, HEIGHT), np.full(WIDTH, HEIGHT)
    for start, end, top in ((0, 22, 48), (22, 26, 46), (26, 38, 44), (38, 42, 46), (42, 124, 48),
                            (146, 156, 48), (156, 160, 46), (160, 172, 44), (172, 176, 46), (176, WIDTH, 48)):
        lower[start:end] = top
    # 上の階の床。途切れたところは吹き抜けで、下の階とつながる。
    for start, end, top in ((0, 34, 21), (42, 94, 21), (64, 70, 19), (102, 124, 21), (106, 116, 19), (146, WIDTH, 21), (184, WIDTH, 19)):
        upper[start:end] = top
    for number, column in enumerate(range(13, WIDTH - 5, 15)):
        kind = part["carved" if number % 2 else "pillar"]
        if column == 133:
            continue
        for start, fallen in ((0, 163), (CEILING, 58)):
            if column == fallen:
                main.put(part["hanging"], column, start)
                main.put(part["stump"], column, start + 14)
            else:
                main.put(kind, column, start)
    for column in range(WIDTH):
        main.cells[WATER:, column] = part["water"][:, column % 4]
        for top, bottom in ((upper[column], CEILING), (lower[column], WATER)):
            for row in range(top, bottom):
                main.cells[row, column] = part["floor"][row - top, column % 8] if row < top + 2 else part["masonry"][row % 4, column % 4]
    for column in (0, WIDTH - 4):
        main.put(part["masonry"], column, 0, 4, 19)
        main.put(part["masonry"], column, CEILING, 4, 48 - CEILING)
    ledges = ((6, 43, 5), (38, 39, 5), (33, 34, 5), (38, 29, 5), (34, 24, 5), (50, 42, 6),
              (126, 44, 6), (136, 40, 8), (127, 35, 6), (138, 31, 6), (128, 27, 6), (136, 23, 7), (48, 16, 6), (153, 15, 7), (78, 15, 6))
    for column, row, width in ledges:
        main.put(ledge_of(part["ledge"], width), column, row)
    solid = {name for key in ("masonry", "floor", "ledge") for name in part[key].ravel() if name}
    for column, row, width in ledges:
        for side in (column + 1, column + width - 2):
            # 真上の床か足場、なければマップの上の端からつる。
            start = row
            while start and main.cells[start - 1, side] not in solid:
                start -= 1
            decoration.put(part["chain"], side, start, 1, row - start)

    def hang(column, start, length, key):
        if start and main.cells[start - 1, column] not in solid:
            raise ValueError(f"つるす床がありません: {column}")
        if key == "chain":
            decoration.put(part["chain"], column, start, 1, length)
            return
        decoration.put(part["ivy"], column, start, 2, length)
        decoration.put(part["ivy_end"], column, start + length)
    # つたの長さは 4 の倍数か、2 を足した数にし、茎をつなげる。
    for start, places in ((0, ((9, 6), (22, 2), (36, 8), (48, 4), (68, 6), (84, 2), (97, 8), (109, 4), (126, 10), (143, 6), (158, 2), (172, 6), (185, 2))),
                          (CEILING, ((8, 6), (20, 2), (32, 4), (47, 2), (68, 6), (80, 2), (92, 4), (109, 2), (122, 8), (146, 6), (157, 2), (171, 4), (185, 2)))):
        for column, length in places:
            hang(column, start, length, "ivy")
    for start, places in ((0, ((24, 4), (54, 6), (72, 3), (113, 5), (161, 4))), (CEILING, ((24, 5), (55, 3), (86, 3), (113, 6), (155, 4)))):
        for column, length in places:
            hang(column, start, length, "chain")
    for start, places in ((0, (28, 58, 88, 118, 148, 178)), (CEILING, (13, 43, 73, 118, 148, 178))):
        for column in places:
            decoration.put(part["torch"], column, start + 5)

    for ground, start in ((upper, 1), (lower, 0)):
        for column in range(4, WIDTH - 4):
            top = ground[column]
            if top < HEIGHT and (column * 7 + start) % 11 in (0, 4, 5) and decoration.cells[top - 1, column] is None:
                decoration.cells[top - 1, column] = part["tuft"][0, column % 3]
    # 0 つぼ、1 宝箱、2 骨、3 がれき。
    for ground, places in ((lower, ((7, 0), (33, 1), (50, 3), (56, 2), (64, 3), (79, 0), (99, 2), (111, 0), (153, 2), (169, 1), (184, 3), (186, 0))),
                           (upper, ((6, 1), (20, 3), (25, 2), (50, 0), (52, 0), (66, 1), (82, 2), (109, 1), (113, 0), (157, 2), (161, 3), (170, 3), (186, 1)))):
        for column, which in places:
            top = ground[column]
            decoration.cells[top - 2:top, column:column + 2] = None
            decoration.put(part["prop"][:, which * 2:which * 2 + 2], column, top - 2)

    front = Layer(72, 65)
    front.put(part["canopy"], 4, 0)
    front.put(part["canopy"][:, 9:], 45, 0)

    follow = dict(mode="Follow", offset=dict(x=0, y=0))
    layers = [
        (far, "遠い壁", "最も奥。0.2 倍の速さで動く", dict(factor=dict(x=0.2, y=0.2), repeat=dict(x=True, y=False), **follow)),
        (middle, "水道橋と滝", "0.4 倍の速さで動く", dict(factor=dict(x=0.4, y=0.4), repeat=dict(x=True, y=False), **follow)),
        (arches, "煉瓦のアーチ", "0.7 倍の速さで動く。開口から奥の 2 枚が見える",
         dict(factor=dict(x=0.7, y=0.7), repeat=dict(x=True, y=False), mode="Follow", offset=dict(x=-44, y=0))),
        (main, "柱と床", "基準レイヤー。当たり判定はここに置く", {}),
        (decoration, "飾り", "たいまつ、つた、鎖、置き物。「柱と床」と同じ速さで動く", dict(factor=dict(x=1, y=1), **follow)),
        (front, "手前の葉", "1.4 倍の速さで動く", dict(factor=dict(x=1.4, y=1.4), repeat=dict(x=True, y=False), **follow)),
    ]
    operations = [dict(op="AddLayer", index=number, width=layer.cells.shape[1], height=layer.cells.shape[0])
                  for number, (layer, *_) in enumerate(layers) if layer is not main]
    operations += [dict(op="SetLayer", layer=number, name=name, memo=memo, pivot=dict(x=0.5, y=0.5), **scroll)
                   for number, (_, name, memo, scroll) in enumerate(layers)]
    operations += [dict(op="CreatePalette", id=key, name=name, memo="この見本で使う色。暗い順", maxColors=16,
                        colors=[dict(color="#FF" + bytes(color).hex().upper()) for color in colors])
                   for key, (name, colors) in RAMPS.items()]
    operations += chips.operations
    for number, (layer, *_) in enumerate(layers):
        operations += layer.operations(number)
    # 使わなかったチップは残さない。
    used = {name for layer, *_ in layers for name in layer.cells.ravel() if name}
    return prune(operations, used), chips


def shelf_of(part, width):
    return np.hstack([part[:, :1], part[:, [1 + n % 4 for n in range(width - 2)]], part[:, -1:]])


def ledge_of(part, width):
    return np.hstack([part[:, :1], part[:, [1 + n % 2 for n in range(width - 2)]], part[:, -1:]])


def prune(operations, used):
    kept = [item for item in operations if item["op"] != "CreateAttribute" or item["id"] in used]
    images = {item["chipImage"] for item in kept if item["op"] == "CreateAttribute"}
    images |= {item["image"]["chipImage"] for item in kept if item["op"] == "CreateChipImage" and item["id"] in images and "image" in item}

    def needed(item):
        if item["op"] in ("CreateChipImage", "SetChipImage"):
            return item["id"] in images
        if item["op"] in ("CreateElement", "SetPixelMap"):
            return item["element"].split("/")[0] in images
        return item["op"] != "CreateAnimation" or item["chipImage"] in images
    return [item for item in kept if needed(item)]


def run(*args):
    result = execute([str(item) for item in args])
    if not result["success"]:
        raise SystemExit(json.dumps(result["errors"][:5], ensure_ascii=False, indent="\t"))
    return result["data"]


def main():
    root = Path(sys.argv[1]).resolve()
    operations, _ = build()
    run("create-project", root, "--chip-size", SIZE, "--display-name", "水没遺跡",
        "--memo", "緑の石の遺跡。384×216 px の画面で、奥から手前まで 5 段階の速さでスクロールする見本")
    place = "--project", root
    run("create", MAP, "--width", WIDTH, "--height", HEIGHT, "--colors", 16, "--display-name", "水没遺跡の回廊", *place)
    with tempfile.TemporaryDirectory(dir=root.parent) as work:
        file = Path(work) / "Operations.json"
        file.write_text(json.dumps(dict(type="Operations", formatVersion=1, operations=operations), ensure_ascii=False), encoding="utf-8")
        run("apply", MAP, "--input", file, "--message", "見本を作成", *place)
    data = run("deploy", MAP, "--verify", *place)
    print(json.dumps({key: data[key] for key in ("counts", "atlas")}, ensure_ascii=False))
    run("render", MAP, "--output", root / "Preview.png", "--zoom", 200, "--camera", "0,-108", *place)


if __name__ == "__main__":
    main()
