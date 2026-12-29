"""チップの時刻評価と、姿勢の画素への適用。07-ChipAnimation.md 第 2～5 章。"""

from bisect import bisect_right

import numpy as np

from .colors import rgba

POSE = {"rotation": 0, "flipX": False, "flipY": False, "color": "#FFFFFFFF", "visible": True}


def frame_at(animation, time):
    """0 以上の整数マイクロ秒から、ループ内のフレーム番号を求める。"""
    return time * animation["frameRate"] // 1_000_000 % animation["durationFrames"]


def evaluate(initial, animation, frame):
    """初期値に、frame 以前で最も新しいキーの値を重ねる。"""
    state = dict(initial)
    for name, keys in animation["tracks"].items():
        place = bisect_right(keys, frame, key=lambda key: key["frame"])
        if place:
            state[name] = keys[place - 1]["value"]
    return state


def posed(pixels, state):
    """反転、時計回りの回転、乗算色の順に適用した RGBA を返す。"""
    if state["flipX"]:
        pixels = pixels[:, ::-1]
    if state["flipY"]:
        pixels = pixels[::-1]
    pixels = np.rot90(pixels, -state["rotation"] // 90)
    if state["color"] == "#FFFFFFFF":
        return pixels
    return ((pixels.astype(np.uint16) * rgba(state["color"]) + 127) // 255).astype(np.uint8)
