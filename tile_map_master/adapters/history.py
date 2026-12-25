"""保存履歴。世代の一覧と、各世代の変更前・変更後の内容を History/{マップ ID}/ に残す。

- Index.json  世代の一覧と、現在の位置。保存と同じ保存単位で更新する。
- {識別子}/   反映を終えた復旧記録のフォルダ。形式は transactions.py と同じ。

Index.json にない世代のフォルダは不要なもので、次の保存で片付ける。
"""

import json
import shutil

from ..core.forms import encode
from ..core.problem import Problem
from . import settings, transactions
from .files import content, digest, safe

FOLDER = ".TileMapMaster/History"
GENERATIONS = 50
CAPACITY = 512 << 20
FIELDS = dict(id=str, createdAt=str, owner=str, command=str, message=str, before=str, after=str, size=int,
              fileCount=int)


def capacity():
    """プロジェクト全体の上限。バイト数。"""
    return settings.number("historyMegabytes", CAPACITY / (1 << 20)) * (1 << 20)


def index_path(name):
    return f"{FOLDER}/{name}/Index.json"


def read(root, name):
    """世代の一覧（古い順）と、適用済みの世代数。読めない場合は履歴なしとみなす。"""
    try:
        data = json.loads(content(safe(root, index_path(name))) or b"{}")
        items, position = data["generations"], data["position"]
        if data["type"] == "History" and data["formatVersion"] == 1 and type(position) is int \
                and 0 <= position <= len(items) \
                and all(item.keys() == FIELDS.keys() and all(type(item[k]) is t for k, t in FIELDS.items())
                        for item in items):
            return dict(generations=items, position=position)
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        pass
    return dict(generations=[], position=0)


def write(book):
    return encode(dict(type="History", formatVersion=1, position=book["position"], generations=book["generations"]))


def _drop(book):
    """残りの世代を順に戻せるように、端から 1 世代を除く。"""
    if book["position"]:
        book["position"] -= 1
        del book["generations"][0]
    else:
        del book["generations"][-1]


def add(root, name, item):
    """新しい世代を加えた一覧の、書き込む内容。容量を超えて残せない場合は、そのマップの履歴を空にする。"""
    parent = safe(root, FOLDER)
    names = {p.name for p in parent.iterdir() if p.is_dir()} if parent.is_dir() else set()
    books = {key: read(root, key) for key in sorted(names | {name})}
    before = {key: write(book) for key, book in books.items()}
    book = books[name]
    generations, limit = settings.number("historyGenerations", GENERATIONS), capacity()
    kept = item["size"] <= limit
    # 間の世代が抜けると以前の世代へ戻せないので、残せないときは全部除く。
    book["generations"] = book["generations"][:book["position"]] + [item] if kept else []
    book["position"] = len(book["generations"])
    while len(book["generations"]) > generations:
        _drop(book)

    def oldest(entry):
        return entry["generations"][0 if entry["position"] else -1]["createdAt"]
    while sum(g["size"] for b in books.values() for g in b["generations"]) > limit:
        _drop(min((b for b in books.values() if b["generations"] and b["generations"] != [item]), key=oldest))
    return {index_path(key): write(b) for key, b in books.items() if write(b) != before[key]}, kept


def clean(root):
    """一覧にない世代のフォルダを削除する。編集権を取得してから呼ぶ。"""
    parent = safe(root, FOLDER)
    for folder in parent.iterdir() if parent.is_dir() else ():
        if folder.is_dir():
            used = {item["id"] for item in read(root, folder.name)["generations"]}
            for item in folder.iterdir():
                if item.is_dir() and item.name not in used:
                    shutil.rmtree(item, ignore_errors=True)
            if not (folder / "Index.json").exists():
                shutil.rmtree(folder, ignore_errors=True)


def contents(root, name, token, part):
    """世代に含まれる制作ファイルの、マップフォルダからの相対パスと内容。part は Original か Modified。"""
    folder = safe(root, f"{FOLDER}/{name}/{token}")
    prefix = f"Maps/{name}/"
    result = {}
    for number, item in enumerate(transactions.read_record(folder)["files"]):
        if item["path"].startswith(prefix):
            data = content(folder / part / str(number))
            if (None if data is None else digest(data)) != item["before" if part == "Original" else "after"]:
                raise Problem("READ_FAILED", f"保存履歴にある {item['path']} の内容が壊れています。", file=item["path"])
            result[item["path"].removeprefix(prefix)] = data
    return result
