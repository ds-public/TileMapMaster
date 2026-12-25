"""編集権の引き渡し。CLI の書き込みを、画面で未保存の変更の扱いが決まるまで待たせる。

要求は Handover.json に書く。要求した側が待っているかどうかは、Session.lock の 3 番目のバイトの OS ロックで判断する。
"""

import json
import time
import uuid

from ..core.problem import Problem
from . import locking
from .files import content, replace, retry, safe

FILE = f"{locking.FOLDER}/Handover.json"
OFFSET = 2
# 画面が要求に気付くまでと、利用者が答えるまでの、待つ秒数の上限。
NOTICE, WAIT = 5, 90
REQUESTED, SEEN, REFUSED = "requested", "seen", "refused"
# 実行中の CLI のコマンド。画面自身の書き込みでは None とし、待たない。
command = None


def _read(root):
    try:
        data = json.loads(content(root / FILE) or b"{}")
        return {key: str(data[key]) for key in ("token", "state", "command", "reason")}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _write(root, request):
    try:
        replace(safe(root, FILE), json.dumps(request, ensure_ascii=False).encode())
    except OSError as exc:
        raise Problem("WRITE_FAILED", f"編集権の引き渡しの記録を書き込めません。{exc.strerror}") from exc


# ---- 画面の側


def waiting(root):
    """答えを待っている要求。なければ None。"""
    request = _read(root)
    if request is None or request["state"] == REFUSED:
        return None
    with locking._open(root) as stream:
        return None if locking._acquire(stream, OFFSET, locking.EXCLUSIVE) else request


def answer(root, request, state, reason=""):
    """要求に答える。編集権を渡す場合は、答える代わりに手放す。"""
    found = waiting(root)
    if found and found["token"] == request["token"]:
        _write(root, request | dict(state=state, reason=reason))


# ---- CLI の側


def wait(root):
    """画面が編集権を持っていれば、手放すまで待つ。渡されなければ SESSION_LOCKED。"""
    if command is None or not _held(root):
        return
    with locking._open(root) as stream:
        if not locking._acquire(stream, OFFSET, locking.EXCLUSIVE):
            raise Problem("SESSION_LOCKED", "他のコマンドが、画面での確認を待っています。終わってから再実行してください。")
        request = dict(token=uuid.uuid4().hex, state=REQUESTED, command=command, reason="")
        _write(root, request)
        started = time.monotonic()
        try:
            while _held(root):
                found, passed = _read(root), time.monotonic() - started
                if found and found["token"] == request["token"] and found["state"] == REFUSED:
                    raise Problem("SESSION_LOCKED", found["reason"])
                if passed >= NOTICE and (found is None or found["state"] == REQUESTED):
                    return  # 答えられる画面がない。編集権の取得で、使用中のエラーになる。
                if passed >= WAIT:
                    raise Problem("SESSION_LOCKED", "画面に保存していない変更があり、答えがないため、書き込めません。"
                                  "利用者に確かめてから再実行してください。")
                time.sleep(0.1)
        finally:
            try:
                retry(lambda: (root / FILE).unlink(missing_ok=True))
            except OSError:
                pass  # 残っていても、待っている側がいないことは OS ロックで分かる。


def _held(root):
    """画面が編集権を持っているかどうか。"""
    with locking._open(root) as stream:
        if locking._acquire(stream, 0, locking.EXCLUSIVE):
            return False
    return (locking._owner(root) or {}).get("owner") == "GUI"
