"""自動復旧用データ。1 世代を 1 個の ZIP にまとめ、Autosave/{マップ ID}/{識別子}.zip に置く。

ZIP には、退避した時点の全制作ファイルを Files/ に、退避日時と元の照合値を Autosave.json に入れる。

手順の参考: SpriteMaster sprite_master/adapters/generations.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
"""

from datetime import datetime, timezone
from io import BytesIO
import json
import re
import uuid
import zipfile

from ..core.forms import encode
from ..core.problem import Problem
from .files import replace, retry, safe

FOLDER = ".TileMapMaster/Autosave"
RECORD = "Autosave.json"
KEEP = 3


def path_of(name, token):
    return f"{FOLDER}/{name}/{token}.zip"


def _open(root, name, token):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise Problem("INVALID_ARGUMENT", f"--id には autosaves で表示される ID を指定してください。{token}", value=token)
    path = safe(root, path_of(name, token))
    if not path.is_file():
        raise Problem("UNKNOWN_ID", f"マップ {name} に自動復旧用データ {token} はありません。", value=dict(kind="autosave", id=token))
    return path


def read(root, name, token, contents=True):
    """退避の記録と、制作ファイルの内容。"""
    path = _open(root, name, token)
    try:
        with zipfile.ZipFile(path) as archive:
            record = json.loads(archive.read(RECORD))
            if record["type"] != "Autosave" or record["formatVersion"] != 1:
                raise ValueError("対応していない形式です")
            result = dict(id=token, createdAt=str(record["createdAt"]), baseRevision=str(record["baseRevision"]))
            files = {item.removeprefix("Files/"): archive.read(item) for item in archive.namelist()
                     if item.startswith("Files/")} if contents else None
            return result, files
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        raise Problem("READ_FAILED", f"自動復旧用データ {token} を読み込めません。{exc}", file=path_of(name, token)) from exc


def listing(root, name=None, warn=lambda problem: None):
    """(マップ ID, 記録) を新しい順に返す。読めないものは warn に渡す。"""
    parent = safe(root, FOLDER)
    folders = sorted(p for p in parent.iterdir() if p.is_dir()) if parent.is_dir() else []
    result = []
    for folder in folders:
        if name not in (None, folder.name):
            continue
        for path in folder.glob("*.zip"):
            try:
                result.append((folder.name, read(root, folder.name, path.stem, False)[0]))
            except Problem as exc:
                warn(exc)
    return sorted(result, key=lambda item: item[1]["createdAt"], reverse=True)


def pack(files, base_revision):
    """1 世代分の ZIP の内容。"""
    created = datetime.now(timezone.utc).isoformat()
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        archive.writestr(RECORD, encode(dict(
            type="Autosave", formatVersion=1, createdAt=created, baseRevision=base_revision)))
        for file, data in sorted(files.items()):
            archive.writestr(f"Files/{file}", data)
    return buffer.getvalue()


def put(root, name, raw):
    """新しい世代を加え、古い世代を除く。編集権を取得してから呼ぶ。"""
    token = uuid.uuid4().hex
    path = safe(root, path_of(name, token))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # 強制終了で残った一時ファイルを片付ける。
        for old in path.parent.glob(".*.tmp"):
            old.unlink(missing_ok=True)
        replace(path, raw)
        for _, item in listing(root, name)[KEEP:]:
            discard(root, name, item["id"])
    except OSError as exc:
        raise Problem("WRITE_FAILED", f"自動復旧用データを書き込めません。{exc.strerror}") from exc
    return token


def write(root, name, files, base_revision):
    return put(root, name, pack(files, base_revision))


def discard(root, name, token):
    path = _open(root, name, token)
    try:
        retry(lambda: path.unlink(missing_ok=True))
        path.parent.rmdir()
    except PermissionError as exc:
        raise Problem("WRITE_FAILED", f"自動復旧用データ {token} を削除できません。{exc.strerror}") from exc
    except OSError:
        pass  # 他の世代が残っている。


def paths(root, name):
    """マップの自動復旧用データの、プロジェクトからの相対パス。"""
    parent = safe(root, f"{FOLDER}/{name}")
    return [f"{FOLDER}/{name}/{p.name}" for p in sorted(parent.glob("*.zip"))] if parent.is_dir() else []
