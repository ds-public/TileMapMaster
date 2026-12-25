"""複数ファイルの変更を 1 つの保存単位として反映し、中断後に整合した状態へ戻す。

手順の参考: SpriteMaster sprite_master/adapters/transactions.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849

Transactions/{識別子}/ の構成は次のとおり。
- Record.json  状態と対象の一覧。この一覧がないフォルダは準備中に止まった残りなので、削除してよい。
- Original/{番号}、Modified/{番号}  変更前と変更後の内容。
- Ready/{番号}  正式データと入れ替えるファイル。中身は Modified と同じで、反映すると移動してなくなる。

Record.json に archive があれば、反映後にフォルダごとその場所へ移し、保存履歴の 1 世代とする。
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import shutil
import uuid

from ..core import progress
from ..core.problem import Problem
from .files import content, digest, is_link, replace, retry, safe, write_synced

FOLDER = ".TileMapMaster/Transactions"
RECORD = "Record.json"
# 同時に書き込むファイルの数。
WRITERS = 8
STATES = ("Prepared", "Applying", "Committed")


def _hash(data):
    return None if data is None else digest(data)


def _failed(exc, name=None):
    place = {} if name is None else dict(file=name)
    return Problem("WRITE_FAILED", f"{name or '復旧記録'} を書き込めません。{exc.strerror or exc}", **place)


def _mark(folder, record, state):
    data = dict(record, state=state)
    replace(folder / RECORD, (json.dumps(data, ensure_ascii=False, indent="\t") + "\n").encode())


def _write_all(items):
    """(パス, 内容) をまとめて書き込む。ディスクの書き込み完了を待つ時間が長いため、並行して行う。"""
    with ThreadPoolExecutor(WRITERS) as pool:
        futures = [pool.submit(write_synced, path, data) for path, data in items]
        try:
            for future in futures:
                future.result()
                progress.check()
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise


def _discard(folder):
    """先に一覧を消し、途中で止まっても不完全な退避を復旧に使わないようにする。"""
    retry(lambda: (folder / RECORD).unlink(missing_ok=True))
    shutil.rmtree(folder, ignore_errors=True)


def read_record(folder):
    try:
        record = json.loads((folder / RECORD).read_bytes())
        if record["type"] != "Transaction" or record["formatVersion"] != 1 or record["state"] not in STATES:
            raise ValueError("対応していない内容です")
        for item in record["files"]:
            if not isinstance(item["path"], str) or not {"before", "after"} <= item.keys():
                raise ValueError("対象の一覧が壊れています")
        if not isinstance(record.get("archive", ""), str):
            raise ValueError("移動先が壊れています")
        if not all(isinstance(name, str) for name in record["folders"]):
            raise ValueError("フォルダの一覧が壊れています")
        return record
    except (ValueError, KeyError, TypeError, OSError) as exc:
        raise Problem("READ_FAILED", f"復旧記録 {folder.name} を読み込めません。{exc}",
                      file=f"{FOLDER}/{folder.name}/{RECORD}") from exc


def _folders(root):
    parent = safe(root, FOLDER)
    return sorted(p for p in parent.iterdir() if p.is_dir()) if parent.is_dir() else []


def pending(root):
    """正式データが途中の状態かもしれなければ True。データアクセスを取得してから呼ぶ。"""
    return any((folder / RECORD).exists() and read_record(folder)["state"] == "Applying" for folder in _folders(root))


def leftover(root):
    """片付けが必要な記録があれば True。"""
    return bool(_folders(root))


def recover(root, checkpoint=lambda phase: None):
    """未完了の記録を片付ける。編集権とデータアクセスの排他を取得してから呼ぶ。"""
    for folder in _folders(root):
        if (folder / RECORD).exists():
            record = read_record(folder)
            if record["state"] == "Applying":
                _restore(root, folder, record, checkpoint)
            elif record["state"] == "Committed" and _archive(root, folder, record):
                continue
        _discard(folder)


def _archive(root, folder, record):
    """反映を終えた記録を保存履歴へ移す。移さない記録なら False。"""
    if "archive" not in record:
        return False
    target = safe(root, record["archive"])
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        retry(lambda: folder.rename(target))
    except OSError:
        pass  # 保存は終わっているため失敗とはせず、次に書き込むときに移す。
    return True


def _restore(root, folder, record, checkpoint):
    plan = []
    # 全件を照合し終えるまで、正式データには触れない。
    for number, item in enumerate(record["files"]):
        path = safe(root, item["path"])
        current = _hash(content(path))
        original = content(folder / "Original" / str(number))
        if _hash(original) != item["before"]:
            raise Problem("READ_FAILED", f"{item['path']} の退避が壊れているため、復旧を中止しました。", file=item["path"])
        if current not in (item["before"], item["after"]):
            raise Problem("EXTERNAL_MODIFICATION", f"{item['path']} が保存の中断後に変更されたため、復旧を中止しました。",
                          file=item["path"])
        if current != item["before"]:
            plan.append((item["path"], path, original))
    for name, path, original in plan:
        try:
            if original is None:
                retry(path.unlink)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                replace(path, original, folder)
        except OSError as exc:
            raise _failed(exc, name) from exc
        checkpoint("Restored")
    for name in reversed(record["folders"]):
        _remove_empty(safe(root, name))


def _remove_empty(path):
    """ファイルのないフォルダを、空の子フォルダも含めて削除する。"""
    try:
        for child in path.iterdir():
            if child.is_dir() and not is_link(child):
                _remove_empty(child)
        path.rmdir()
    except OSError:
        pass  # 中身があるか、すでに存在しない。


def save(root, changes, verify=lambda: None, checkpoint=lambda phase: None, token=None, archive=None, keep=3):
    """changes は root 相対パスと変更後の内容（削除は None）。編集権を取得してから呼ぶ。

    verify は反映の直前に呼ぶ。問題があれば例外を送出し、正式データは変更されない。
    データアクセスの排他は、呼び出し側が取得しておく。
    archive は、反映後に記録を移す場所。token は記録の識別子。
    keep は、最後のファイルを消しても残すフォルダの深さ。3 なら Maps/{ID}/{種別} までを残す。
    """
    folder = safe(root, f"{FOLDER}/{token or uuid.uuid4().hex}")
    record = dict(type="Transaction", formatVersion=1, state="Prepared", files=[], folders=[])
    if archive:
        record["archive"] = archive
    applying = retain = False
    try:
        try:
            for part in ("Original", "Modified", "Ready"):
                (folder / part).mkdir(parents=True)
            writes = []
            for name, data in changes.items():
                progress.check()
                path = safe(root, name)
                before = content(path)
                if before == data:
                    continue
                number = str(len(record["files"]))
                writes += [(folder / part / number, value)
                           for part, value in (("Original", before), ("Modified", data), ("Ready", data)) if value is not None]
                record["files"].append(dict(path=name, before=_hash(before), after=_hash(data)))
                missing = []
                for parent in path.relative_to(root).parents:
                    if parent.name and not (root / parent).exists():
                        missing.append(parent.as_posix())
                record["folders"] += [m for m in reversed(missing) if m not in record["folders"]]
            if not record["files"]:
                return
            _write_all(writes)
            del writes
            _mark(folder, record, "Prepared")
            checkpoint("Prepared")
            verify()
            progress.fix()
            applying = True
            _mark(folder, record, "Applying")
            checkpoint("Applying")
        except OSError as exc:
            raise _failed(exc) from exc
        for number, item in enumerate(record["files"]):
            _apply(root, folder, number, item)
            checkpoint("Applied")
        for item in record["files"]:
            if _hash(content(safe(root, item["path"]))) != item["after"]:
                raise Problem("WRITE_FAILED", f"{item['path']} に書き込んだ内容を確認できません。", file=item["path"])
        emptied = {p for i in record["files"] if i["after"] is None
                   for p in safe(root, i["path"]).relative_to(root).parents if len(p.parts) > keep}
        for parent in sorted(emptied, key=lambda p: -len(p.parts)):
            _remove_empty(safe(root, parent.as_posix()))
        try:
            (folder / "Ready").rmdir()
            _mark(folder, record, "Committed")
        except OSError as exc:
            raise _failed(exc) from exc
        applying = False
        checkpoint("Committed")
        retain = _archive(root, folder, record)
    except BaseException:
        if applying and (folder / RECORD).exists() and read_record(folder)["state"] == "Applying":
            # 戻せなかったときは、次の復旧で使えるように退避を残す。
            retain = True
            _restore(root, folder, record, checkpoint)
            retain = False
        raise
    finally:
        if not retain:
            _discard(folder)


def _apply(root, folder, number, item):
    path = safe(root, item["path"])
    try:
        if _hash(content(path)) != item["before"]:
            raise Problem("EXTERNAL_MODIFICATION", f"{item['path']} が他のプログラムに変更されました。", file=item["path"])
        if item["after"] is None:
            retry(path.unlink)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            retry(lambda: os.replace(folder / "Ready" / str(number), path))
    except OSError as exc:
        raise _failed(exc, item["path"]) from exc
