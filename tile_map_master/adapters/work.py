"""AI の作業状態。画面と AI の間で操作を受け渡すための目印で、制作データは OS のロックが守る。

コピー元: SpriteMaster sprite_master/adapters/work.py
コミット: 9608e51
変更点: 画面を複数開けるため、起動の記録を共有ロックにした。作業がなければ、状態のファイルを残さない。
動作は 10-ProjectPersistence.md 1.4 に従う。
"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
import json
import time
import uuid

from ..core.problem import Problem
from . import files, locking, working

FILE = f"{locking.FOLDER}/Work.json"
# Session.lock の中で、状態の読み書きと、画面の起動の記録に使うバイトの位置。
STATE, SCREEN = 3, 4
IDLE, REQUESTED, ACTIVE, REFUSED, RELEASED, EXPIRED = "idle", "requested", "active", "refused", "released", "expired"
# AI のコマンドがこの秒数途絶えたら、中断したものとして扱う。
TIMEOUT = 300
# 画面の応答を待つ秒数。要求したまま終了した AI の記録は、少し余裕をみて無効にする。
WAIT = 90
MAXIMUM_TEXT = 200


@dataclass(frozen=True)
class Work:
    state: str = IDLE
    text: str = ""
    started: float = 0
    updated: float = 0
    token: str = ""
    reason: str = ""

    # 時計が戻された場合も、いつかは途絶えたと判断できるよう、差の大きさを使う。
    @property
    def elapsed(self):
        return abs(time.time() - self.started)

    @property
    def quiet(self):
        return abs(time.time() - self.updated)

    def same(self, other):
        return (self.token, self.state) == (other.token, other.state)


def _load(root):
    """壊れた記録は、作業なしとみなす。"""
    try:
        data = json.loads(files.safe(root, FILE).read_bytes())
        work = Work(*(kind(data[key]) for key, kind in Work.__annotations__.items()))
    except (OSError, ValueError, KeyError, TypeError):
        return Work()
    if work.state == ACTIVE and work.quiet >= TIMEOUT:
        return replace(work, state=EXPIRED)
    if work.state == REQUESTED and work.quiet >= WAIT + 5:
        return Work()
    return work


def _save(root, work):
    path = files.safe(root, FILE)
    try:
        if work.state == IDLE:
            files.retry(lambda: path.unlink(missing_ok=True))
            working.unmark(root)
        else:
            files.replace(path, json.dumps(asdict(work), ensure_ascii=False).encode())
            if work.state == ACTIVE:
                working.mark(root)
    except OSError as exc:
        raise Problem("WRITE_FAILED", f"AI の作業の記録を書き込めません。{exc.strerror}") from exc
    return work


def _state(root):
    return locking.region(root, STATE)


def read(root):
    if not (root / FILE).exists():
        return Work()
    with _state(root):
        return _load(root)


def _screen_open(root):
    """画面は、開いている間ずっと専用の範囲を共有で保持する。状態のロック中に呼ぶ。"""
    with locking._open(root) as stream:
        return not locking._acquire(stream, SCREEN, locking.EXCLUSIVE)


# ---- 画面の側


@contextmanager
def screen(root):
    """画面で開いていることを記録する。begin の確認と入れ違いにならないよう、状態のロック中に行う。"""
    with locking._open(root) as stream:
        with _state(root):
            locking._acquire(stream, SCREEN, 0)
        yield


def answer(root, work, state, reason=""):
    """画面からの応答。読んだ後に状態が変わっていれば、上書きせず False を返す。"""
    with _state(root):
        current = _load(root)
        if not current.same(work):
            return False
        _save(root, Work() if state == IDLE else replace(current, state=state, reason=reason))
        return True


# ---- CLI の側


def check(root, by_command):
    """書き込みを始めてよいか確かめる。画面は AI の作業中に、AI は強制解除の後に書き込めない。"""
    state = read(root).state
    if by_command and state == RELEASED:
        raise Problem("SESSION_LOCKED", "利用者が画面の操作の停止を強制解除したため、変更できません。"
                      "利用者に確かめてから work begin を実行してください。")
    if not by_command and state == ACTIVE:
        raise Problem("SESSION_LOCKED", "AI が作業中のため、変更できません。")


def begin(root, text, wait=None):
    """作業を始める。画面が開いていれば、操作を止めるまで待つ。"""
    text = text.strip()
    if not 1 <= len(text) <= MAXIMUM_TEXT:
        raise Problem("INVALID_ARGUMENT", f"画面に示す作業の内容を、{MAXIMUM_TEXT} 文字以内で指定してください。")
    now, token = time.time(), uuid.uuid4().hex
    with _state(root):
        work = _load(root)
        if work.state == ACTIVE:
            return _save(root, replace(work, text=text, updated=now))
        if work.state == REQUESTED:
            raise Problem("SESSION_LOCKED", "別の作業が開始を待っています。")
        work = _save(root, Work(REQUESTED if _screen_open(root) else ACTIVE, text, now, now, token))
    limit = time.monotonic() + (WAIT if wait is None else wait)
    while work.state == REQUESTED:
        time.sleep(0.1)
        with _state(root):
            work = _load(root)
            if work.token != token:
                raise Problem("SESSION_LOCKED", "作業の開始が取り消されました。")
            if work.state == REQUESTED and not _screen_open(root):
                work = _save(root, replace(work, state=ACTIVE))
            elif work.state == REQUESTED and time.monotonic() > limit:
                _save(root, Work())
                raise Problem("SESSION_LOCKED", "画面の答えがないため、作業を始められません。画面に出ている確認に答えるか、"
                              "保存するよう利用者に伝えてからやり直してください。")
    if work.state != ACTIVE:
        raise Problem("SESSION_LOCKED", work.reason or "作業の開始が取り消されました。")
    return work


def end(root):
    """作業を終える。作業中だった場合だけ True を返す。"""
    if not (root / FILE).exists():
        return False
    with _state(root):
        active = _load(root).state == ACTIVE
        _save(root, Work())
        return active


def touch(root, revive=False):
    """AI が動いていることを記録し、作業中かを返す。revive は、長くかかったコマンドの終わりで使う。"""
    try:
        if (root / FILE).exists():
            with _state(root):
                work = _load(root)
                active = work.state == ACTIVE or revive and work.state == EXPIRED
                if active and work.quiet >= 1:
                    _save(root, replace(work, state=ACTIVE, updated=time.time()))
                return active
    except (OSError, Problem):
        pass  # 記録できないことを理由に、本来のコマンドを失敗させない。
    return False


def status(root):
    with _state(root):
        work, opened = _load(root), _screen_open(root)
    active = work.state == ACTIVE
    return dict(state=ACTIVE if active else IDLE, text=work.text if active else "", screenOpen=opened,
                elapsedSeconds=int(work.elapsed) if active else 0)
