"""一括操作。1 件ずつ Edit に適用し、途中で失敗したら全体を取りやめる。"""

from functools import cache

import numpy as np

from ...adapters import json_io
from ...core.problem import Problem, Problems
from ..editing import Edit

LIMIT = 100_000
OPERATIONS = {}


def operation(run):
    OPERATIONS[run.__name__] = run
    return run


# ---- 事前検査


@cache
def _validator(name):
    return json_io.Validator(json_io.schema("Operations")["$defs"][name])


def _check_cells(cells, report):
    for number, cell in enumerate(cells):
        if type(cell) is not list or len(cell) != 2 or type(cell[0]) is not int or type(cell[1]) is not int:
            report(Problem("INVALID_VALUE", f"cells[{number}]: [X, Y] の整数で指定してください。"))
            return


def _check_rows(rows, report):
    for number, row in enumerate(rows):
        if type(row) is not dict or row.keys() != {"y", "runs"} or type(row["y"]) is not int \
                or type(row["runs"]) is not list:
            report(Problem("INVALID_VALUE", f"rows[{number}]: y と runs で指定してください。"))
            return


# 件数が多くなる項目は、汎用の Schema 検査を通さず専用の処理で調べる。
BULK = dict(SetCells=("cells", _check_cells), SetRuns=("rows", _check_rows))


def read(raw):
    """操作列を解析し、全操作の項目と型を調べる。問題はまとめて送出する。"""
    try:
        data = json_io.parse(raw)
    except (ValueError, RecursionError) as exc:
        raise Problem("INVALID_JSON", f"JSON を読み取れません。{exc}") from exc
    if not isinstance(data, dict) or data.get("type") != "Operations":
        raise Problem("INVALID_VALUE", "type が Operations ではありません。")
    if type(data.get("formatVersion")) is not int:
        raise Problem("INVALID_VALUE", "formatVersion は整数で指定してください。")
    if data["formatVersion"] != 1:
        raise Problem("UNSUPPORTED_VERSION", f"formatVersion {data['formatVersion']} には対応していません。",
                      value=data["formatVersion"])
    items = data.get("operations")
    if data.keys() != {"type", "formatVersion", "operations"} or not isinstance(items, list):
        raise Problem("INVALID_VALUE", "項目は type、formatVersion、operations の配列だけにしてください。")
    if len(items) > LIMIT:
        raise Problem("OUT_OF_RANGE", f"操作は {LIMIT:,} 件までです。", value=len(items))
    problems = []
    for number, item in enumerate(items):
        def report(problem):
            problem.place["operation"] = number
            problems.append(problem)

        name = item.get("op") if isinstance(item, dict) else None
        if not isinstance(name, str) or name not in OPERATIONS:
            report(Problem("INVALID_VALUE", f"op {name} は使えません。使える操作は capabilities で確認できます。"))
            continue
        key, check = BULK.get(name, (None, None))
        if key and isinstance(item.get(key), list):
            check(item[key], report)
            item = dict(item, **{key: []})
        json_io.check(_validator(name), item, report)
    if problems:
        raise Problems(problems)
    return items


def apply(edit: Edit, items):
    for number, item in enumerate(items):
        try:
            OPERATIONS[item["op"]](edit, item)
        except (Problem, Problems) as exc:
            found = exc.items if isinstance(exc, Problems) else [exc]
            for problem in found:
                problem.place["operation"] = number
                if "cell" in problem.place and "layer" in item:
                    problem.place.setdefault("file", f"GridMaps/Layer_{item['layer']}.json")
            raise Problems(found) from exc
        for found in (*edit.warnings, *edit.needs):
            found.place.setdefault("operation", number)


def merged(definition, item, names):
    """指定された項目だけを差し替える。None は項目を除き、既定へ戻す。"""
    result = definition | {key: item[key] for key in names if key in item}
    return {key: value for key, value in result.items() if value is not None}


def region(grid, x, y, width, height):
    """レイヤーまたは画像の中の矩形。はみ出す場合はエラー。"""
    rows, columns = grid.shape[:2]
    if width < 1 or height < 1:
        raise Problem("OUT_OF_RANGE", "幅と高さは 1 以上にしてください。", value=[x, y, width, height])
    if x < 0 or y < 0 or x + width > columns or y + height > rows:
        raise Problem("OUT_OF_RANGE", f"範囲が {columns}×{rows} からはみ出しています。", cell=[x, y],
                      value=[x, y, width, height])
    return slice(y, y + height), slice(x, x + width)


def characters(rows, legend):
    """文字の図を、文字コードの二次元配列へ直す。"""
    if len({len(row) for row in rows}) != 1:
        raise Problem("INVALID_VALUE", "rows の文字列の長さを揃えてください。")
    missing = set().union(*rows) - legend.keys()
    if missing:
        raise Problem("INVALID_VALUE", f"legend にない文字です。{' '.join(sorted(missing))}", value=sorted(missing))
    return np.array([[ord(c) for c in row] for row in rows])
