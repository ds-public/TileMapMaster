"""編集権とデータアクセスを、Session.lock の別々のバイト範囲で保護する。

コピー元: SpriteMaster sprite_master/adapters/locking.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: Windows 専用とし、データアクセスの待ち時間に上限を設け、所有者情報を加えた。
"""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from datetime import datetime
import json
import msvcrt
import os
import time

from ..core.problem import Problem
from .files import replace, safe

FOLDER = ".TileMapMaster"
WAIT = 10
EXCLUSIVE = 2
FAIL_IMMEDIATELY = 1
LOCK_VIOLATION = 33


class _Overlapped(ctypes.Structure):
    _fields_ = [("internal", ctypes.c_size_t * 2), ("offset", ctypes.c_uint64), ("event", wintypes.HANDLE)]


_kernel = ctypes.WinDLL("kernel32", use_last_error=True)


def _acquire(stream, offset, flags):
    """取得できれば True、他が使用中なら False。解放はファイルを閉じたときに OS が行う。"""
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
    region = _Overlapped(offset=offset)
    if _kernel.LockFileEx(handle, flags | FAIL_IMMEDIATELY, 0, 1, 0, ctypes.byref(region)):
        return True
    error = ctypes.get_last_error()
    if error != LOCK_VIOLATION:
        raise ctypes.WinError(error)
    return False


def _open(root):
    path = safe(root, f"{FOLDER}/Session.lock")
    try:
        # 管理ファイルとマップだけを写したプロジェクトも開けるようにする。
        path.parent.mkdir(exist_ok=True)
        return path.open("a+b")
    except OSError as exc:
        raise Problem("READ_FAILED", f"ロックファイルを開けません。{exc.strerror}", file=path.name) from exc


def _owner(root):
    try:
        data = json.loads((root / FOLDER / "Session.json").read_bytes())
        return {key: data[key] for key in ("owner", "pid", "startedAt")}
    except (OSError, ValueError, KeyError, TypeError):
        return None


@contextmanager
def editing(root, owner):
    """編集権。待たずに取得し、使用中なら SESSION_LOCKED。"""
    with _open(root) as stream:
        if not _acquire(stream, 0, EXCLUSIVE):
            found = _owner(root)
            name = f"（{found['owner']}、{found['startedAt']} から）" if found else ""
            raise Problem("SESSION_LOCKED", f"他のセッションが編集中です{name}。", value=found)
        record = dict(owner=owner, pid=os.getpid(), startedAt=datetime.now().astimezone().isoformat(timespec="seconds"))
        try:
            # 以前の強制終了で残った、表示用情報の一時ファイルを片付ける。
            for path in (root / FOLDER).glob(".*.tmp"):
                path.unlink(missing_ok=True)
            replace(safe(root, f"{FOLDER}/Session.json"), json.dumps(record).encode())
        except OSError:
            pass  # 表示用の情報なので、書けなくても編集は続けられる。
        yield


@contextmanager
def region(root, offset):
    """短い読み書きのための排他。待ち時間を超えたら SESSION_BUSY。"""
    with _open(root) as stream:
        limit = time.monotonic() + WAIT
        while not _acquire(stream, offset, EXCLUSIVE):
            if time.monotonic() >= limit:
                raise Problem("SESSION_BUSY", "他の処理が作業の状態を使用中です。時間をおいて再実行してください。")
            time.sleep(0.02)
        yield


@contextmanager
def access(root, write=False, wait=None):
    """制作データの読み書き。読み取り同士は並行できる。待ち時間を超えたら SESSION_BUSY。"""
    with _open(root) as stream:
        limit = time.monotonic() + (WAIT if wait is None else wait)
        while not _acquire(stream, 1, EXCLUSIVE if write else 0):
            if time.monotonic() >= limit:
                raise Problem("SESSION_BUSY", "他の処理が制作データを使用中です。時間をおいて再実行してください。")
            time.sleep(0.02)
        yield
