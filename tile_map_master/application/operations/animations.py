"""アニメーションの操作。"""

from ...adapters import json_io
from ...core import validation
from ...core.ids import check_id
from ...core.problem import Problem, Problems
from .. import queries
from ..editing import head
from .base import merged, operation


def find(edit, op):
    return queries.pick(edit.find("chipImage", op["chipImage"]).animations, "animation", "アニメーション", op["id"])


def new_name(edit, owner, name):
    edit.check_new("animation", check_id(name), edit.find("chipImage", owner).animations)
    return name


def put(edit, owner, name, definition):
    definition = json_io.checked("ChipAnimation", definition)
    problems = []
    validation.check_animation(definition, problems.append)
    if problems:
        raise Problems(problems)
    for key in definition["tracks"].get("image", []):
        key["value"] = edit.check_image(owner, key["value"])
    edit.chip(owner).animations[name] = definition


@operation
def CreateAnimation(edit, op):
    new_name(edit, op["chipImage"], op["id"])
    put(edit, op["chipImage"], op["id"], head(
        "ChipAnimation", name=op.get("name", ""), memo=op.get("memo", ""), frameRate=op.get("frameRate", 60),
        durationFrames=op.get("durationFrames", 60), tracks=op.get("tracks", {})))


@operation
def SetAnimation(edit, op):
    definition = merged(find(edit, op), op, ("name", "memo", "frameRate", "durationFrames"))
    duration = definition["durationFrames"]
    tracks = {name: [key for key in keys if key["frame"] < duration] for name, keys in definition["tracks"].items()}
    count = sum(map(len, definition["tracks"].values())) - sum(map(len, tracks.values()))
    if count and not op.get("allowTruncate"):
        edit.needs.append(Problem("CONFIRMATION_REQUIRED", f"長さを縮めると、範囲外のキーが {count} 個失われます。",
                                  value=dict(chipImage=op["chipImage"], animation=op["id"], keys=count)))
    put(edit, op["chipImage"], op["id"], definition | dict(tracks=tracks))


@operation
def DuplicateAnimation(edit, op):
    definition = find(edit, op)
    put(edit, op["chipImage"], new_name(edit, op["chipImage"], op["to"]), definition)


@operation
def RenameAnimation(edit, op):
    definition = find(edit, op)
    new_name(edit, op["chipImage"], op["to"])
    chip = edit.chip(op["chipImage"])
    del chip.animations[op["id"]]
    chip.animations[op["to"]] = definition
    if chip.definition.get("deployAnimation") == op["id"]:
        chip.definition = chip.definition | dict(deployAnimation=op["to"])


@operation
def DeleteAnimation(edit, op):
    find(edit, op)
    chip = edit.chip(op["chipImage"])
    used = chip.definition.get("deployAnimation") == op["id"]
    edit.check_unused("animation", op["id"], dict(kind="animation", id=op["id"], count=int(used),
                                                  chipImages=[op["chipImage"]]))
    del chip.animations[op["id"]]


# ---- キー


def track(definition, op):
    """フレーム番号からキーを引く辞書。"""
    return {key["frame"]: key for key in definition["tracks"].get(op["property"], [])}


def put_track(edit, op, definition, keys):
    put(edit, op["chipImage"], op["id"], definition | dict(
        tracks=definition["tracks"] | {op["property"]: [keys[frame] for frame in sorted(keys)]}))


def require(keys, op):
    missing = sorted(set(op["frames"]) - keys.keys())
    if missing:
        raise Problem("INVALID_VALUE", f"{op['property']} のフレーム {', '.join(map(str, missing))} にキーがありません。",
                      value=dict(property=op["property"], frames=missing))


@operation
def SetKeys(edit, op):
    definition = find(edit, op)
    added = {key["frame"]: key for key in op["keys"]}
    if len(added) != len(op["keys"]):
        raise Problem("INVALID_VALUE", "keys に同じフレームが重複しています。")
    put_track(edit, op, definition, track(definition, op) | added)


@operation
def DeleteKeys(edit, op):
    definition = find(edit, op)
    keys = track(definition, op)
    require(keys, op)
    for frame in set(op["frames"]):
        del keys[frame]
    put_track(edit, op, definition, keys)


@operation
def MoveKeys(edit, op):
    definition = find(edit, op)
    keys = track(definition, op)
    require(keys, op)
    moved = {frame + op["delta"]: keys[frame] | dict(frame=frame + op["delta"]) for frame in op["frames"]}
    out = sorted(frame for frame in moved if not 0 <= frame < definition["durationFrames"])
    if out:
        raise Problem("OUT_OF_RANGE", f"移動先が 0～{definition['durationFrames'] - 1} フレームの範囲外です。",
                      value=dict(property=op["property"], frames=out))
    rest = keys if op.get("copy") else {frame: key for frame, key in keys.items() if frame not in set(op["frames"])}
    hidden = sorted(rest.keys() & moved.keys())
    if hidden and op["delta"] and not op.get("overwrite"):
        edit.needs.append(Problem("CONFIRMATION_REQUIRED", f"移動先にある {len(hidden)} 個のキーを上書きします。",
                                  value=dict(property=op["property"], frames=hidden)))
    put_track(edit, op, definition, rest | moved)
