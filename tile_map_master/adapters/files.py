"""パスの検査と、途中の状態を見せないファイル置換。"""

import hashlib
import os
from pathlib import Path, PurePosixPath
import time
import uuid

from ..core.problem import Problem


def digest(data):
    return hashlib.sha256(data).hexdigest()


def is_link(path):
    return path.is_symlink() or path.is_junction()


def safe(root, name):
    """root 配下のパスを返す。親参照や、途中のリンクによる外部への書き込みを防ぐ。"""
    parts = PurePosixPath(name).parts
    if not parts or ".." in parts or PurePosixPath(name).is_absolute() or ":" in name or "\\" in name:
        raise Problem("INVALID_VALUE", f"使えないパスです。{name}", value=name)
    path = Path(root)
    for part in parts:
        path /= part
        if is_link(path):
            raise Problem("WRITE_FAILED", f"リンクの先には書き込めません。{name}", file=name)
    return path


def content(path):
    """ファイルの内容。なければ None。"""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def retry(action):
    """ウイルス対策ソフトなどが一時的にファイルを開いている場合に備えて、短時間だけ再試行する。"""
    for delay in (0.02, 0.05, 0.1, 0.2, 0.4):
        try:
            return action()
        except PermissionError:
            time.sleep(delay)
    return action()


def write_synced(path, data):
    with path.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def replace(path, data, folder=None):
    """一時ファイルに書き終えてから置き換える。folder は同じドライブ内の一時ファイルの置き場所。"""
    temporary = (folder or path.parent) / f".{uuid.uuid4().hex}.tmp"
    try:
        write_synced(temporary, data)
        retry(lambda: os.replace(temporary, path))
    finally:
        temporary.unlink(missing_ok=True)
