"""性能目標（Documents/Environment.md 第 5 章）から大きく外れていないことを確かめる。

他の処理で PC が重いときの誤判定を避けるため、目標の 2 倍までを許す。正確な値は Tools/benchmark.py で測る。
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))

from benchmark import measure  # noqa: E402


def test_goals():
    late = []
    for label, seconds, goal in measure(fast=True):
        print(f"{seconds * 1000:.0f} ms {label}")
        if goal is not None and seconds > goal * 2:
            late.append((label, round(seconds, 3), goal))
    assert not late
