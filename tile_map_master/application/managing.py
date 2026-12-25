"""マップ単位の複製・ID の変更・削除、保存履歴、自動復旧。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from ..adapters import autosaves, history, json_io, runtime, transactions
from ..adapters.files import content, digest, is_link, safe, write_synced
from ..adapters.locking import access
from ..adapters.project import Project, entries, read_bytes
from ..core import progress
from ..core.forms import encode
from ..core.ids import check_id
from ..core.layers import read_rows
from ..core.problem import Problem, Problems
from .editing import difference, head
from .saving import changed_result, check_strict, commit, loaded, next_state, reading, store, writing


def check_new(project, name):
    check_id(name)
    for item in entries(project.root / "Maps"):
        if item.name.casefold() == name.casefold():
            raise Problem("DUPLICATE_ID", f"Maps/{item.name} はすでに存在します。", value=dict(kind="map", id=item.name))


def ignore(phase):
    pass


# ---- マップ


def authoring_files(project, data):
    """制作ファイルの内容。読み込み後に変わっていたら中止する。"""
    folder = project.root / "Maps" / data.id
    result = {}
    for file, value in data.files.items():
        progress.check()
        result[file] = read_bytes(folder / file, file)
        if digest(result[file]) != value:
            raise Problem("EXTERNAL_MODIFICATION", f"{file} が読み込み中に変更されました。", file=file)
    return result


def duplicate(project: Project, name, to, warnings, dry_run=False, strict=False, expected=None, checkpoint=ignore):
    with loaded(project, name, dry_run, expected, checkpoint) as data:
        check_new(project, to)
        with access(project.root):
            files = authoring_files(project, data)
        warnings += data.warnings
        check_strict(strict, warnings)
        if not dry_run:
            store(project, to, {}, files, checkpoint)
        return changed_result(not dry_run, {}, files)


def every_file(folder):
    """マップフォルダにある全ファイル。仕様にないものも含む。"""
    result = {}
    for path in sorted(folder.rglob("*")):
        progress.check()
        file = path.relative_to(folder).as_posix()
        if is_link(path):
            raise Problem("WRITE_FAILED", "リンクを含むマップの ID の変更と削除はできません。", file=file)
        if path.is_file():
            result[file] = read_bytes(path, file)
    return result


def move(project: Project, name, to, warnings, dry_run=False, confirm=False, strict=False, expected=None,
         checkpoint=ignore):
    """マップフォルダ全体の ID を変える。to が None なら削除する。"""
    root = project.root
    with loaded(project, name, dry_run, expected, checkpoint, valid=False) as data:
        if to is not None:
            check_new(project, to)
        folder = project.folder(name)
        with access(root):
            files = every_file(folder)
        record = runtime.record(folder)
        moved = {}
        if to is not None:
            moved = {f"Output/{to}/" + file.removeprefix(f"Output/{name}/") if file.startswith(f"Output/{name}/")
                     else file: raw for file, raw in files.items() if file != runtime.RECORD}
            if record["source"] is not None:
                # 出力に残る ID が古いので最新とはみなさないが、次のデプロイで置き換えられるよう一覧は残す。
                moved[runtime.RECORD] = encode(head("DeployRecord", source="", files=record["files"]))
        saved = autosaves.paths(root, name)
        count = len(history.read(root, name)["generations"])
        if count:
            warnings.append(Problem("HISTORY_DISCARDED", f"マップ {name} の保存履歴 {count} 世代を破棄します。",
                                    value=dict(generations=count)))
        if to is None and not confirm:
            problem = Problem("CONFIRMATION_REQUIRED", f"マップ {name} のファイル {len(files)} 個を削除します。元に戻せません。",
                              value=dict(files=len(files), generations=count, autosaves=len(saved)))
            if not dry_run:
                raise problem
            warnings.append(problem)
        check_strict(strict, warnings)
        if not dry_run:
            changes = {f"Maps/{name}/{file}": None for file in files} | {history.index_path(name): None}
            changes |= {f"Maps/{to}/{file}": raw for file, raw in moved.items()}
            for path in saved:
                changes[path] = None
                if to is not None:
                    changes[f"{autosaves.FOLDER}/{to}/{Path(path).name}"] = content(safe(root, path))
            if to is not None:
                changes[history.index_path(to)] = None

            def verify():
                if every_file(folder) != files:
                    raise Problem("EXTERNAL_MODIFICATION", "読み込み後にマップのファイルが変更されたため、中止しました。")
            with access(root, write=True):
                transactions.save(root, changes | next_state(root), verify, checkpoint, keep=1)
            history.clean(root)
        return dict(committed=not dry_run, changed=True, revision=None if to is None else data.revision,
                    createdFiles=sorted(moved), modifiedFiles=[], deletedFiles=sorted(files), changedCells=0)


# ---- 保存履歴


def list_history(project: Project, name):
    project.folder(name)
    book = history.read(project.root, name)
    position, items = book["position"], book["generations"]
    return dict(id=name, count=len(items), undoCount=position, redoCount=len(items) - position, generations=[
        dict(id=item["id"], createdAt=item["createdAt"], owner=item["owner"], command=item["command"],
             message=item["message"], fileCount=item["fileCount"], size=item["size"], applied=number < position)
        for number, item in reversed(list(enumerate(items)))])


def layer_cells(before, after):
    """変更された配置ファイルを番号ごとに比べた、異なるセルの数。"""
    index = {}

    class Index:
        def get(self, name):
            return index.setdefault(name, len(index) + 1)

    def grid(raw):
        if raw is None:
            return read_rows([], 1, 1, Index(), None)
        data = json_io.parse(raw)
        return read_rows(data["rows"], data["width"], data["height"], Index(), None)
    return sum(difference(grid(before.get(file)), grid(after.get(file)))
               for file in before.keys() | after.keys() if file.startswith("GridMaps/"))


def step(project: Project, name, undo, warnings, dry_run=False, strict=False, expected=None, checkpoint=ignore):
    """保存履歴を 1 世代だけ戻す、またはやり直す。"""
    root = project.root
    with loaded(project, name, dry_run, expected, checkpoint, valid=False) as data:
        book = history.read(root, name)
        number = book["position"] - 1 if undo else book["position"]
        if not 0 <= number < len(book["generations"]):
            raise Problem("INVALID_VALUE", "取り消せる保存がありません。" if undo else "やり直せる保存がありません。")
        item = book["generations"][number]
        if data.revision != item["after" if undo else "before"]:
            raise Problem("EXTERNAL_MODIFICATION", "保存履歴の記録と現在のファイルが一致しないため、中止しました。"
                          "履歴に残らない方法で変更された可能性があります。",
                          value=dict(expected=item["after" if undo else "before"], actual=data.revision))
        old, new = (history.contents(root, name, item["id"], part)
                    for part in (("Modified", "Original") if undo else ("Original", "Modified")))
        check_strict(strict, warnings)
        if not dry_run:
            book["position"] = number if undo else number + 1
            commit(root, name, data.files, new, {history.index_path(name): history.write(book)}, checkpoint)
        return changed_result(not dry_run, data.files, new, layer_cells(old, new)) | dict(
            generation={key: item[key] for key in ("id", "createdAt", "command", "message")},
            undoCount=number if undo else number + 1, redoCount=len(book["generations"]) - number - (not undo))


# ---- 自動復旧


def capture(project: Project, data, changes):
    """未保存の変更を加えた制作ファイル一式を退避する。編集権を取得してから呼ぶ。changes は Edit.changes() の結果。"""
    with access(project.root):
        files = authoring_files(project, data) | changes
    return autosaves.write(project.root, data.id, {k: v for k, v in files.items() if v is not None}, data.revision)


def saved_at(project, name):
    """制作ファイルを最後に書き換えた時刻。マップがなければ None。"""
    folder = safe(project.root, f"Maps/{name}")
    return max((path.stat().st_mtime for path in folder.rglob("*") if path.is_file()), default=None)


def list_autosaves(project: Project, warnings):
    maps = project.maps()
    revisions = {}
    items = []
    for name, item in autosaves.listing(project.root, warn=warnings.append):
        if name not in revisions:
            revisions[name] = project.load(name).revision if name in maps else None
        items.append(dict(map=name, id=item["id"], createdAt=item["createdAt"], mapExists=name in maps,
                          baseChanged=revisions[name] != item["baseRevision"]))
    return dict(count=len(items), autosaves=items)


def snapshot(project, name, files):
    """退避した内容を一時フォルダに展開し、通常の読み込みで検証する。"""
    with TemporaryDirectory(prefix="TileMapMaster-") as folder:
        for file, raw in files.items():
            path = safe(folder, file)
            path.parent.mkdir(parents=True, exist_ok=True)
            write_synced(path, raw)
        return project.load(name, Path(folder))


def recover(project: Project, name, token, warnings, message="", dry_run=False, confirm=False, strict=False,
            expected=None, checkpoint=ignore):
    """自動復旧用データを正式保存し、マップの退避をすべて片付ける。"""
    root = project.root
    with loaded(project, name, dry_run, expected, checkpoint) as data:
        record, files = autosaves.read(root, name, token)
        saved = snapshot(project, name, files)
        if saved.problems:
            raise Problems(saved.problems)
        warnings += saved.warnings
        if record["baseRevision"] != data.revision and not confirm:
            problem = Problem("CONFIRMATION_REQUIRED", "退避した後に保存された変更は失われます。",
                              value=dict(baseRevision=record["baseRevision"], revision=data.revision))
            if not dry_run:
                raise problem
            warnings.append(problem)
        check_strict(strict, warnings)
        changes = {file: files[file] for file, value in saved.files.items() if data.files.get(file) != value}
        changes |= {file: None for file in sorted(data.files.keys() - saved.files.keys())}
        old = {file: content(safe(root, f"Maps/{name}/{file}")) for file in changes if file.startswith("GridMaps/")}
        if not dry_run:
            if changes:
                store(project, name, data.files, changes, checkpoint, dict(command="recover", message=message),
                      warnings, strict)
            for path in autosaves.paths(root, name):
                autosaves.discard(root, name, Path(path).stem)
        return changed_result(bool(changes) and not dry_run, data.files, changes, layer_cells(old, changes))


def discard_autosave(project: Project, name, token, dry_run=False):
    root = project.root
    with (reading(root) if dry_run else writing(root)):
        autosaves.read(root, name, token, False) if dry_run else autosaves.discard(root, name, token)
    return dict(committed=not dry_run, id=token)
