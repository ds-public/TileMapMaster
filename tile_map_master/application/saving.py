"""排他制御を含む、読み取りと保存の手順。"""

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid

import numpy as np

from ..adapters import handover, history, json_io, transactions, work
from ..adapters.files import content, digest, replace, safe, write_synced
from ..adapters.locking import access, editing
from ..adapters.project import Project, entries, now, project_file, revision, stamped
from ..core.forms import encode
from ..core.ids import check_id
from ..core.model import Layer
from ..core.problem import Problem, Problems
from . import operations
from .editing import Edit, encode_layer, head

STATE = ".TileMapMaster/State.json"
IGNORED = ("Session.lock", "Session.json", "Handover.json", "Work.json", "State.json", "Transactions/", "History/",
           "Autosave/", ".*.tmp")


def _ignore(phase):
    """試験で中断させる位置を示すための呼び出し先。通常は何もしない。"""


@contextmanager
def reading(root):
    """制作データを読む間、保存の反映を待たせる。"""
    with access(root):
        if transactions.pending(root):
            raise Problem("RECOVERY_REQUIRED",
                          "前回の保存が途中で止まっています。書き込むコマンドを実行するか、GUI で開くと復旧します。")
        yield


@contextmanager
def writing(root, owner="CLI", checkpoint=_ignore):
    """編集権を取得し、中断された保存があれば先に復旧する。CLI は、画面に未保存の変更があれば答えを待つ。"""
    by_command = handover.command is not None
    work.check(root, by_command)
    handover.wait(root)
    with editing(root, owner):
        # 待っている間に、作業の開始か強制解除があったかもしれない。
        work.check(root, by_command)
        _recover(root, checkpoint)
        yield


def _recover(root, checkpoint=_ignore):
    if transactions.leftover(root):
        with access(root, write=True):
            transactions.recover(root, checkpoint)


def reclaim(root, current, state):
    """画面が AI から操作を取り戻す。AI が書き込み中なら SESSION_LOCKED。state は、作業状態を変える場合の値。"""
    with editing(root, "GUI"):
        _recover(root)
        if state:
            work.answer(root, current, state)


def _serial(root):
    try:
        value = json.loads(content(root / STATE) or b"{}").get("serial", 0)
        return value if type(value) is int else 0
    except (ValueError, AttributeError):
        return 0


def next_state(root, values=()):
    """1 つ進めた通し番号と、保存した日時。同じ保存単位に含め、戻したときに食い違わないようにする。"""
    return {STATE: encode(head("ProjectState", serial=_serial(root) + 1))} | stamped(root, values)


def describe_project(root, values, held=False, owner="GUI"):
    """プロジェクトの表示名と説明（displayName、memo）を変える。held は、編集権をすでに持っているか。"""
    root = Path(root)
    with nullcontext() if held else writing(root, owner):
        with access(root, write=True):
            transactions.save(root, next_state(root, values))
    return Project(root).definition


def commit(root, name, files, changes, extra, checkpoint=_ignore, unchecked=frozenset(), **options):
    """マップ 1 件分の変更と、付随する管理用ファイル extra を、1 つの保存単位として書き込む。"""
    folder = f"Maps/{name}/"

    def verify():
        for file in (files.keys() | changes.keys()) - unchecked:
            data = content(safe(root, folder + file))
            if (None if data is None else digest(data)) != files.get(file):
                raise Problem("EXTERNAL_MODIFICATION", f"{file} が読み込み後に変更されたため、保存を中止しました。",
                              file=file)

    with access(root, write=True):
        transactions.save(root, {folder + file: data for file, data in changes.items()} | extra | next_state(root),
                          verify, checkpoint, **options)
    history.clean(root)


def store(project, name, files, changes, checkpoint=_ignore, record=None, warnings=None, strict=False, owner="CLI"):
    """制作データの変更を保存する。編集権を取得してから呼ぶ。

    files は読み込んだときの内容の照合値。record は保存履歴に残すコマンド名と説明で、None なら残さない。
    """
    root = project.root
    if record is None:
        commit(root, name, files, changes, {}, checkpoint)
        return
    token = uuid.uuid4().hex
    size = sum(len(data) for data in changes.values() if data is not None)
    for file in changes:
        path = safe(root, f"Maps/{name}/{file}")
        size += path.stat().st_size if path.is_file() else 0
    extra, kept = history.add(root, name, dict(
        id=token, createdAt=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), owner=owner,
        command=record["command"], message=record["message"], before=revision(files),
        after=revision(after(files, changes)), size=size, fileCount=len(changes)))
    if not kept:
        warnings.append(Problem("HISTORY_NOT_KEPT", "変更量が保存履歴の容量を超えるため、この保存は元に戻せません。"
                                "以前の履歴も破棄します。", value=dict(size=size, limit=int(history.capacity()))))
        check_strict(strict, warnings)
    commit(root, name, files, changes, extra, checkpoint,
           **(dict(token=token, archive=f"{history.FOLDER}/{name}/{token}") if kept else {}))


def after(files, changes):
    """変更後の照合値の一覧。"""
    return {file: value for file, value in files.items() if file not in changes} | {
        file: digest(data) for file, data in changes.items() if data is not None}


def changed_result(committed, files, changes, changed_cells=0):
    """変更コマンドに共通の結果。files は変更前の照合値。"""
    removed = {file for file, data in changes.items() if data is None}
    written = changes.keys() - removed
    return dict(committed=committed, changed=bool(changes), revision=revision(after(files, changes)),
                createdFiles=sorted(written - files.keys()), modifiedFiles=sorted(written & files.keys()),
                deletedFiles=sorted(removed), changedCells=changed_cells)


def check_strict(strict, warnings):
    if strict and warnings:
        raise Problem("STRICT_WARNING", "警告があるため中止しました。")


@contextmanager
def loaded(project, name, dry_run=False, expected=None, checkpoint=_ignore, valid=True):
    """マップを読み込み、書き込む場合は終わるまで編集権を保つ。valid なら、問題のあるマップを受け付けない。"""
    root = project.root
    with (reading(root) if dry_run else writing(root, checkpoint=checkpoint)):
        with access(root):
            data = project.load(name)
        if valid and data.problems:
            raise Problems(data.problems)
        if expected is not None and expected != data.revision:
            raise Problem("EXTERNAL_MODIFICATION", "照合値が一致しません。最新の内容を取得してからやり直してください。",
                          value=dict(expected=expected, actual=data.revision))
        yield data


def create_project(path, chip_size, display_name="", dry_run=False, memo=""):
    root = Path(path).resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise Problem("INVALID_ARGUMENT", f"{path} は空のフォルダではありません。", value=str(path))
    definition = json_io.checked("TileMapProject", head(
        "TileMapProject", displayName=display_name, memo=memo, savedAt=now(), chipSize=chip_size))
    file = project_file(root, True)
    if not dry_run:
        folder = root / ".TileMapMaster"
        try:
            folder.mkdir(parents=True)
            write_synced(folder / ".gitignore", "".join(f"{name}\n" for name in IGNORED).encode())
            # 管理ファイルがあるフォルダをプロジェクトとみなすので、最後に書く。
            replace(root / file, encode(definition))
        except OSError as exc:
            raise Problem("WRITE_FAILED", f"{path} にプロジェクトを作成できません。{exc.strerror}") from exc
    return dict(committed=not dry_run, changed=True, project=str(root),
                createdFiles=[".TileMapMaster/.gitignore", file])


def create_map(project: Project, name, width, height, max_colors, display_name="", dry_run=False, checkpoint=_ignore):
    check_id(name)
    size = project.definition["chipSize"]
    definition = json_io.checked("TileMap", head(
        "TileMap", displayName=display_name, chipSize=size, maxColors=max_colors,
        baseLayer=dict(number=0, width=width, height=height), layers=[0]))
    layer = json_io.checked("TileMapLayer", head("TileMapLayer", width=width, height=height, rows=[]))
    del layer["rows"]
    changes = {"Map.json": encode(definition),
               "GridMaps/Layer_0.json": encode_layer(Layer(layer, np.zeros((height, width), np.uint16)), ())}
    with (reading(project.root) if dry_run else writing(project.root, checkpoint=checkpoint)):
        for item in entries(project.root / "Maps"):
            if item.name.casefold() == name.casefold():
                raise Problem("DUPLICATE_ID", f"Maps/{item.name} はすでに存在します。", value=dict(kind="map", id=item.name))
        if not dry_run:
            store(project, name, {}, changes, checkpoint)
    return changed_result(not dry_run, {}, changes)


def change(project: Project, name, action, warnings, command, message="", dry_run=False, confirm=False, strict=False,
           expected=None, checkpoint=_ignore):
    """action で編集した結果を検証し、1 つの保存単位として保存する。"""
    def open_map(other):
        with access(project.root):
            found = project.load(other)
        for problem in found.problems:
            problem.place["map"] = other
        if found.problems:
            raise Problems(found.problems)
        return found

    with loaded(project, name, dry_run, expected, checkpoint) as data:
        edit = Edit(data, open_map)
        action(edit)
        edit.finish()
        warnings += edit.warnings
        needed = [] if confirm else edit.confirmations()
        if dry_run:
            warnings += needed
        elif needed:
            raise Problems(needed)
        check_strict(strict, warnings)
        changes = edit.changes()
        if changes and not dry_run:
            store(project, name, data.files, changes, checkpoint, dict(command=command, message=message), warnings,
                  strict)
        return changed_result(bool(changes) and not dry_run, data.files, changes, edit.changed_cells())


def apply(project: Project, name, raw, warnings, **options):
    """操作列を適用し、全体を 1 つの保存単位として保存する。"""
    items = operations.read(raw)
    return change(project, name, lambda edit: operations.apply(edit, items), warnings, "apply", **options)
