"""行単位の配置区間と、属性の索引を並べた二次元配列の相互変換。0 は空セル。"""

import json

import numpy as np

from .problem import Problem


def read_rows(rows, width, height, index, report):
    """区間を検査して配列へ展開する。問題は report に渡し、構造の誤りがあれば None を返す。"""
    starts, lengths, values = [], [], []
    unknown = {}
    valid = True
    last = -1

    def fail(code, message, cell=None):
        nonlocal valid
        valid = False
        report(Problem(code, message, **({} if cell is None else dict(cell=cell))))

    for number, row in enumerate(rows):
        if not isinstance(row, dict) or row.keys() != {"y", "runs"} or type(row["y"]) is not int \
                or not isinstance(row["runs"], list):
            fail("INVALID_VALUE", f"rows の {number} 番目は y と runs で指定してください。")
            continue
        y = row["y"]
        if not 0 <= y < height:
            fail("OUT_OF_RANGE", f"行 {y} はレイヤーの範囲外です。", [0, y])
            continue
        if y <= last:
            fail("INVALID_VALUE", f"行 {y} が重複しているか、昇順に並んでいません。", [0, y])
            continue
        last = y
        end = 0
        base = y * width
        for run in row["runs"]:
            if type(run) is not list or len(run) != 3 or type(run[0]) is not int or type(run[1]) is not int \
                    or type(run[2]) is not str:
                fail("INVALID_VALUE", f"行 {y} の区間は [開始 X, 長さ, 属性 ID] で指定してください。", [end, y])
                break
            x, length, name = run
            if x < 0 or length < 1 or x + length > width:
                fail("OUT_OF_RANGE", f"行 {y} の区間 [{x}, {length}] はレイヤーの範囲外です。", [x, y])
                break
            if x < end:
                fail("INVALID_VALUE", f"行 {y} の区間が重なっているか、昇順に並んでいません。", [x, y])
                break
            end = x + length
            value = index.get(name)
            if value is None:
                # 同じ ID は最初のセルと件数にまとめる。
                found = unknown.setdefault(name, [x, y, 0])
                found[2] += length
                value = 0
            starts.append(base + x)
            lengths.append(length)
            values.append(value)
    for name, (x, y, count) in unknown.items():
        report(Problem("UNKNOWN_ID", f"属性 {name} は存在しません（{count} セル）。", cell=[x, y],
                       value=dict(kind="attribute", id=name, count=count)))
    if not valid:
        return None
    grid = np.zeros(width * height, np.uint16)
    if starts:
        sizes = np.array(lengths)
        total = np.cumsum(sizes)
        places = np.repeat(np.array(starts) - (total - sizes), sizes) + np.arange(total[-1])
        grid[places] = np.repeat(np.array(values, np.uint16), sizes)
    return grid.reshape(height, width)


def _lines(grid):
    """空でない行ごとに、行番号と区間（開始 X、長さ、索引）の一覧を返す。"""
    for y in np.flatnonzero(grid.any(axis=1)).tolist():
        line = grid[y]
        starts = np.r_[0, np.flatnonzero(line[1:] != line[:-1]) + 1]
        lengths = np.diff(np.r_[starts, len(line)])
        yield y, zip(starts.tolist(), lengths.tolist(), line[starts].tolist())


def format_rows(grid, names, indent):
    """write_rows の結果を forms.encode と同じ書式で書き出した文字列。区間が多いため、リストを作らずに直接書く。"""
    names = [None, *(json.dumps(name, ensure_ascii=False) for name in names)]
    rows = [f'{indent}\t{{ "y": {y}, "runs": [' + ", ".join([f"[{x}, {n}, {names[v]}]" for x, n, v in runs if v]) + "] }"
            for y, runs in _lines(grid)]
    return "[\n" + ",\n".join(rows) + f"\n{indent}]" if rows else "[]"


def write_rows(grid, names, left=0, top=0):
    """配列を、隣り合う同じ属性をまとめた区間へ直す。names[0] が索引 1 に対応する。"""
    return [dict(y=y + top, runs=[[x + left, n, names[v - 1]] for x, n, v in runs if v]) for y, runs in _lines(grid)]
