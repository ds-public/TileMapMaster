"""個人設定。制作データや描画結果に影響するものは含めない。"""

import json
import os
import shutil
from pathlib import Path

from ..core.colors import canonical
from ..core.problem import Problem
from ..system_folder import redirected, system_folder
from .files import replace

RECENT = 10
# 数値の設定の、既定値・下限・上限。
NUMBERS = dict(undoLimit=(100, 1, 1000), historyGenerations=(50, 1, 1000), historyMegabytes=(512, 1, 65536))
# 自動退避の間隔（分）の選択肢と、既定。0 は退避しない。
BACKUPS, BACKUP = (0, 5, 10, 30, 60), 10


def path():
    """以前の保存先に残っていれば、先に移す。"""
    new = system_folder() / "Settings.json"
    if not redirected() and "APPDATA" in os.environ:
        move(Path(os.environ["APPDATA"]) / "TileMapMaster" / "Settings.json", new)
    return new


def move(old, new):
    """新しい側にあるものを優先する。移せなければ残し、次の起動でやり直す。"""
    try:
        if old.is_file():
            if not new.exists():
                new.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(old, new)
            old.unlink()
            old.parent.rmdir()
    except OSError:
        pass


def load():
    """読めない、または壊れている場合は、既定の設定として扱う。"""
    try:
        data = json.loads(path().read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, KeyError):
        return {}


def save(**items):
    """保存できなくても編集は続けられるので、失敗は無視する。"""
    try:
        path().parent.mkdir(parents=True, exist_ok=True)
        data = dict(type="Settings", formatVersion=1) | load() | items
        replace(path(), json.dumps(data, ensure_ascii=False, indent="\t").encode() + b"\n")
    except (OSError, KeyError):
        pass


def number(key, default=None):
    """範囲外の値は、既定の設定として扱う。"""
    standard, low, high = NUMBERS[key]
    value = load().get(key)
    return value if type(value) is int and low <= value <= high else standard if default is None else default


def backup():
    """自動退避の間隔（分）。0 なら退避しない。選択肢にない値は、既定の設定として扱う。"""
    data = load()
    minutes = data.get("autosaveMinutes")
    if data.get("autosave") is False:
        return 0
    return minutes if type(minutes) is int and minutes in BACKUPS else BACKUP


def set_backup(minutes):
    save(autosave=bool(minutes), autosaveMinutes=minutes)


def grid_color():
    """マップとプレビューのグリッドの色。指定がなければ None。"""
    try:
        return canonical(load().get("gridColor"))
    except (Problem, TypeError, AttributeError):
        return None


def theme():
    """選んである配色の名前。選んでいなければ None。"""
    name = load().get("theme")
    return name if name in ("light", "dark") else None


def tips():
    """部品の説明を表示するか。"""
    return load().get("tips") is not False


def preview_map():
    """プレビューに全体マップを重ねるか。"""
    return load().get("previewMap") is not False


def chips_grid():
    """チップのプレビューに、チップの境目の線を表示するか。"""
    return load().get("chipsGrid") is True


def preview_zoom():
    """プレビューの表示倍率。0 は、表示領域いっぱいに広げる。"""
    zoom = load().get("previewZoom")
    return zoom if type(zoom) is int and 0 <= zoom <= 4 else 0


def preview_speed():
    """プレビューで、キーでカメラを動かす速さ（px/秒）。"""
    speed = load().get("previewSpeed")
    return speed if type(speed) is int and 1 <= speed <= 4096 else 120


def recent():
    found = load().get("recentProjects", [])
    return [item for item in found if isinstance(item, str)] if isinstance(found, list) else []


def forget(root):
    """最近開いたプロジェクトの一覧から除く。"""
    save(recentProjects=[item for item in recent() if item.casefold() != str(root).casefold()])


def auto_open():
    """最後に開いたプロジェクトを、起動したときに自動で開くか。"""
    return load().get("autoOpen") is True


def last_map(root):
    """プロジェクトで最後に開いていたマップの ID。記録がなければ None。"""
    found = load().get("lastMaps")
    name = found.get(str(root).casefold()) if isinstance(found, dict) else None
    return name if isinstance(name, str) else None


def remember_map(root, name):
    """最近開いたプロジェクトの分だけを残す。"""
    if last_map(root) == name:
        return
    found, kept = load().get("lastMaps"), {item.casefold() for item in recent()}
    found = {key: value for key, value in found.items() if key in kept} if isinstance(found, dict) else {}
    save(lastMaps=found | {str(root).casefold(): name})


def remember(root):
    root = str(root)
    save(recentProjects=[root, *(item for item in recent() if item.casefold() != root.casefold())][:RECENT])
