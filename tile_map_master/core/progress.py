"""長い処理の中止。正式データの反映を始めた後は中止できない。

処理の側は、区切りごとに check を呼び、反映の直前に fix を呼ぶ。中止を受け付けない呼び出し方では、どちらも何もしない。
"""

from contextlib import contextmanager
import threading

from .problem import Problem

_local = threading.local()


class Task:
    def __init__(self):
        self._lock = threading.Lock()
        self.cancelled = self.fixed = False

    def cancel(self):
        """中止を求める。すでに反映を始めていれば何もしない。"""
        with self._lock:
            self.cancelled = not self.fixed

    def check(self, fix=False):
        with self._lock:
            if self.cancelled:
                raise Problem("CANCELLED", "中止しました。")
            self.fixed = self.fixed or fix


@contextmanager
def running(task):
    """このスレッドで行う処理を、task で中止できるようにする。"""
    _local.task = task
    try:
        yield
    finally:
        _local.task = None


def check(fix=False):
    task = getattr(_local, "task", None)
    if task:
        task.check(fix)


def fix():
    check(True)
