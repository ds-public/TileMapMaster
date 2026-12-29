"""GUI の編集状態。編集中の履歴、編集権、外部変更の検知、保存を受け持つ。

容量管理のコピー元: SpriteMaster sprite_master/application/history.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: セル配列は変わった範囲だけを記録し、ほかのデータは変更前後で共有する。
"""

import copy
from itertools import count
import json
from pathlib import Path

import numpy as np

from ..adapters import autosaves, transactions
from ..adapters.files import content, digest
from ..adapters.locking import access
from ..adapters.project import Project, project_file, read_bytes, read_definition, revision
from ..core.model import Layer, MapData
from ..core.problem import Problem, Problems
from . import managing, operations
from .editing import Edit, head, unchanged
from .saving import STATE, after, reading, store, writing

LIMIT = 100
WHOLE = "whole"
CAPACITY = 512 << 20


def listing(folder):
    """制作データのフォルダにある全ファイル。出力と、デプロイの記録は除く。"""
    result = set()
    for path, folders, files in folder.walk():
        if path == folder and "Output" in folders:
            folders.remove("Output")
        result.update((path / file).relative_to(folder).as_posix() for file in files
                      if not (file.startswith(".") and file.endswith(".tmp")))
    return result - {".TileMapMaster/Deploy.json"}


def whole(data):
    """マップの全制作ファイルを正式書式で作り直した内容。"""
    edit = Edit(MapData(data.id, editor=head("MapEditor")))
    edit.data = data
    return edit.changes()


def altered(before, after):
    """編集中の 2 つの状態に違いがあるかどうか。"""
    before = copy.copy(before)
    # files は保存済みのファイルなので、未保存の追加と削除も分かるように、この状態のファイルへ置き換える。
    before.files = dict.fromkeys(Edit(before).files())
    edit = Edit(before)
    edit.data = after
    return next(edit.differences(), None) is not None


class Delta:
    """1 操作の前後の差。state[0] が変更前、state[1] が変更後に対応する。"""

    def __init__(self, edit, label, order):
        self.label = label
        self.order = order
        before, after = edit.before, edit.data
        self.states = []
        self.size = 4096
        for state in (before, after):
            state = copy.copy(state)
            state.layers = {}
            self.states.append(state)
        # 変更前のレイヤーは、まず全体を残すものとして登録し、対応が取れたものだけを差分に置き換える。
        numbers = {id(layer): number for number, layer in before.layers.items()}
        old, new = (state.layers for state in self.states)
        for number, layer in before.layers.items():
            old[number] = layer.definition, None, WHOLE, layer.grid
        for number, layer in after.layers.items():
            origin = edit.origin(layer)
            place = numbers.get(id(origin))
            if place is None or origin.grid.shape != layer.grid.shape:
                new[number] = layer.definition, place, WHOLE, layer.grid
                if place is not None:
                    old[place] = origin.definition, number, WHOLE, origin.grid
                self.size += layer.grid.nbytes
                continue
            region = values = None
            if origin.grid is not layer.grid:
                changed = origin.grid != layer.grid
                rows, columns = (np.flatnonzero(changed.any(axis=axis)) for axis in (1, 0))
                if len(rows):
                    region = np.s_[rows[0]:rows[-1] + 1, columns[0]:columns[-1] + 1]
                    values = [grid[region].copy() for grid in (origin.grid, layer.grid)]
                    self.size += values[0].nbytes * 2
            values = values or (None, None)
            old[place] = origin.definition, number, region, values[0]
            new[number] = layer.definition, place, region, values[1]
        self.size += sum(grid.nbytes for _, _, region, grid in old.values() if region is WHOLE)
        for name in ("attributes", "chips", "palettes"):
            one, other = getattr(before, name), getattr(after, name)
            if one is not other:
                self.size += 100 * (len(one) + len(other))
        if before.chips is not after.chips:
            known = {id(pixels) for chip in before.chips.values() for pixels in chip.elements.values()}
            self.size += sum(pixels.nbytes for name, chip in after.chips.items() if chip is not before.chips.get(name)
                             for pixels in chip.elements.values() if id(pixels) not in known)

    def moves(self, redo):
        """レイヤーの、変更前の番号から変更後の番号への対応。"""
        return {place: number for number, (_, place, _, _) in self.states[redo].layers.items() if place is not None}

    def restore(self, current, redo):
        state = copy.copy(self.states[redo])
        layers = {}
        for number, (definition, place, region, values) in state.layers.items():
            if region is WHOLE:
                layers[number] = Layer(definition, values)
                continue
            source = current.layers[place]
            if region is None and source.definition is definition:
                layers[number] = source
                continue
            grid = source.grid
            if region is not None:
                grid = grid.copy()
                grid[region] = values
            layers[number] = Layer(definition, grid)
        state.layers = dict(sorted(layers.items()))
        state.files, state.revision = current.files, current.revision
        return state


class Session:
    """開いているマップ 1 件。data は表示中の状態、saved は保存済みの状態。どちらも書き換えずに差し替える。"""

    def __init__(self, workspace, name):
        self.workspace = workspace
        self.name = name
        self.undo_stack, self.redo_stack = [], []
        # 直前の変更による、レイヤーの番号の移り変わり。画面の選択と表示設定を追従させる。
        self.moves = {}
        self.dirty = self.ready = False
        self.notes = []
        # この編集で書いた自動復旧用データの ID と、最後に退避した状態。
        self.stashes, self.stashed = [], None
        self.load()

    @property
    def folder(self):
        return self.workspace.project.root / "Maps" / self.name

    def load(self):
        """正式データを読み込む。問題があれば、今の状態を変えずに例外を送出する。"""
        self.workspace.recover()
        with reading(self.workspace.project.root):
            data = self.workspace.project.load(self.name)
            files = listing(self.folder)
        if data.problems:
            raise Problems(data.problems)
        self.data = self.saved = data
        self.listing = files
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.dirty = self.ready = False

    def verify(self):
        """読み込み後に、外部で制作データが変更されていないことを確かめる。"""
        files = self.saved.files
        with access(self.workspace.project.root):
            found = listing(self.folder) if self.folder.is_dir() else set()
            changed = found ^ self.listing
            if not changed:
                changed = {file for file, value in files.items()
                           if digest(read_bytes(self.folder / file, file)) != value}
        if changed:
            file = min(changed)
            raise Problem("EXTERNAL_MODIFICATION", f"{file} が外部で変更されています。", file=file)

    def begin(self):
        """最初の変更の直前に編集権を取得し、外部変更の有無を確かめる。"""
        if self.ready:
            return
        self.workspace.acquire()
        try:
            self.verify()
            self.ready = True
        finally:
            self.workspace.settle(self)

    def perform(self, items, label="", confirm=False):
        """CLI と同じ操作列を適用する。変化があれば True。承認が必要なら CONFIRMATION_REQUIRED を送出する。

        items には、取り込みのように編集内容を直接変える関数も指定できる。
        """
        self.begin()
        self.notes = []
        try:
            # CLI と同じ入口を通し、小数の扱いなどの違いで保存内容が変わらないようにする。
            if not callable(items):
                items = operations.read(json.dumps(head("Operations", operations=items)).encode())
            edit = Edit(self.data, self.workspace.saved_map)
            items(edit) if callable(items) else operations.apply(edit, items)
            edit.finish()
            needed = [] if confirm else edit.confirmations()
            if needed:
                raise Problems(needed)
            # 変わらなかった一覧は共有し、履歴が使う容量と再描画を減らす。
            for name in ("attributes", "chips", "palettes"):
                if unchanged(getattr(edit.data, name), getattr(self.data, name)):
                    setattr(edit.data, name, getattr(self.data, name))
            if not altered(self.data, edit.data):
                return False
            lasting = "UNKNOWN_FILE", "COLOR_LIMIT_EXCEEDED"
            edit.data.warnings = [w for w in edit.warnings if w.code in lasting]
            # この操作に限った警告。パレットにない色で描いた場合など。
            self.notes = [w for w in edit.warnings if w.code not in lasting]
            delta = Delta(edit, label, next(self.workspace.order))
            for layer in edit.data.layers.values():
                # 残しておくと、過去のレイヤーがすべて芋づる式に残る。
                layer.origin = None
            self.undo_stack.append(delta)
            self.moves = delta.moves(True)
            self.redo_stack.clear()
            self.workspace.trim()
            self.show(edit.data)
            return True
        finally:
            self.workspace.settle()

    def trial(self, items, path):
        """操作した結果の要素画像 1 枚。編集中の表示に使い、マップの内容と履歴は変えない。"""
        data = self.data
        edit = Edit(MapData(data.id, data.definition, chips=data.chips, palettes=data.palettes))
        items(edit) if callable(items) else operations.apply(edit, items)
        owner, element = path.split("/")
        return edit.data.chips[owner].elements[element]

    def show(self, data):
        self.data = data
        edit = Edit(self.saved)
        edit.data = data
        self.dirty = next(edit.differences(), None) is not None

    def undo(self):
        self._move(self.undo_stack, self.redo_stack, False)

    def redo(self):
        self._move(self.redo_stack, self.undo_stack, True)

    def _move(self, source, target, redo):
        if not source:
            return
        self.begin()
        try:
            delta = source[-1]
            self.show(delta.restore(self.data, redo))
            self.moves = delta.moves(redo)
            target.append(source.pop())
        finally:
            self.workspace.settle()

    def save(self, warnings, overwrite=False):
        """未保存の変更を 1 つの保存単位として書き込む。overwrite なら、外部変更を今の内容で置き換える。"""
        if not self.dirty:
            return
        project = self.workspace.project
        edit = Edit(self.saved)
        edit.data = self.data
        changes = edit.changes()
        files = self.saved.files
        if overwrite:
            with access(project.root):
                disk = self.disk_files()
            full = whole(self.data)
            changed = {file for file in disk.keys() | files.keys() if disk.get(file) != files.get(file)}
            changes |= {file: full.get(file) for file in changed}
            files = disk
        else:
            self.verify()
        # 同じ ID の属性を作り直した場合など、編集の経緯だけが違うファイルは書かない。
        changes = {file: raw for file, raw in changes.items()
                   if (None if raw is None else digest(raw)) != files.get(file)}
        known = not self.workspace.moved()
        if changes:
            store(project, self.name, files, changes, record=dict(command="save", message=""), warnings=warnings,
                  owner=self.workspace.owner)
        self.settled(after(files, changes))
        self.dirty = False
        self.forget()
        if known:
            self.workspace.stamp = self.workspace.state()
        self.workspace.settle()

    def settled(self, files):
        """今の内容を保存済みとする。files は、書き込んだ後の照合値。"""
        data = copy.copy(self.data)
        data.files = files
        # 書き込んだ内容を読み直さずに済むよう、照合値だけを引き継ぐ。
        data.revision = revision(data.files)
        data.unnumbered = frozenset()
        self.data = self.saved = data
        self.listing = listing(self.folder)

    def numbered(self):
        """デプロイが属性の番号をファイルに書き込んだことを、読み直さずに反映する。番号は、開いたときに付けたものと同じ。"""
        changes = Edit(self.saved).numbering()
        if changes and not self.dirty:
            self.settled(after(self.saved.files, changes))

    def disk_files(self):
        """現在の正式データの照合値。マップがなくなっていれば空。"""
        project = self.workspace.project
        return project.load(self.name).files if self.name in project.maps() else {}

    def stash(self):
        """未保存の変更を自動復旧用に退避する。"""
        autosaves.write(self.workspace.project.root, self.name, whole(self.data), self.saved.revision)

    def snapshot(self):
        """自動退避の準備。ZIP の内容を作る関数と、それを書き込む関数を返す。

        前者は編集を止めずに別スレッドで実行できる。後者は、その間に保存か破棄をしていたら何も書かない。
        """
        data, base = self.data, self.saved.revision

        def keep(raw):
            if self.dirty and self.saved.revision == base and self.workspace.sessions.get(self.name) is self:
                self.stashes.append(autosaves.put(self.workspace.project.root, self.name, raw))
                self.stashed = data
        return lambda: autosaves.pack(whole(data), base), keep

    def forget(self, everything=True):
        """不要になった自動復旧用データを削除する。everything が偽なら、この編集で書いたものだけを対象とする。"""
        root = self.workspace.project.root
        tokens = [Path(path).stem for path in autosaves.paths(root, self.name)] if everything else self.stashes
        for token in tokens:
            try:
                autosaves.discard(root, self.name, token)
            except Problem:
                pass  # 残っていても、次に開いたときに破棄できる。
        self.stashes, self.stashed = [], None

    def restore(self, token):
        """自動復旧用データを、未保存の変更として開く。現在の内容と同じなら False。"""
        self.begin()
        try:
            project = self.workspace.project
            _, files = autosaves.read(project.root, self.name, token)
            data = managing.snapshot(project, self.name, files)
            if data.problems:
                raise Problems(data.problems)
            data.files, data.revision = self.saved.files, self.saved.revision
            if not altered(self.data, data):
                return False
            edit = Edit(self.data)
            edit.data = data
            self.undo_stack.append(Delta(edit, "復元", next(self.workspace.order)))
            self.redo_stack.clear()
            self.moves = {number: number for number in data.layers}
            self.workspace.trim()
            self.show(data)
            return True
        finally:
            self.workspace.settle()

    def discard(self, keep=False):
        """未保存の変更を捨て、保存済みの状態へ戻す。keep なら、自動復旧用データは残す。"""
        if not keep:
            self.forget(self.dirty)
        self.data = self.saved
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.dirty = False
        self.workspace.settle()


class Workspace:
    """開いているプロジェクト。編集権は、未保存の変更を持つマップがある間だけ保持する。"""

    def __init__(self, root, owner="GUI", limit=LIMIT, capacity=CAPACITY):
        self.project = Project(root)
        self.owner = owner
        self.limit, self.capacity = limit, capacity
        self.sessions = {}
        self.order = count()
        self._lock = None
        self.recover()
        self.stamp = self.state()

    def recover(self):
        """中断された保存があれば復旧する。"""
        if self.holding or not transactions.leftover(self.project.root):
            return
        try:
            with writing(self.project.root, self.owner):
                pass
        except Problem as exc:
            # 他のセッションが保存している途中なら、終わるのを待って読める。
            if exc.code != "SESSION_LOCKED":
                raise

    @property
    def holding(self):
        return self._lock is not None

    def open(self, name):
        if name not in self.sessions:
            self.sessions[name] = Session(self, name)
        return self.sessions[name]

    def close(self, name):
        """タブを閉じる。未保存の変更は破棄する。"""
        self.sessions.pop(name).discard()
        self.settle()

    def saved_map(self, name):
        with access(self.project.root):
            data = self.project.load(name)
        if data.problems:
            raise Problems(data.problems)
        return data

    def acquire(self):
        if self._lock is None:
            lock = writing(self.project.root, self.owner)
            lock.__enter__()
            self._lock = lock

    def settle(self, keep=None):
        """未保存の変更がないマップの編集を終え、どこにもなければ編集権を解放する。"""
        for session in self.sessions.values():
            if not session.dirty and session is not keep:
                session.ready = False
        if self._lock and not any(s.dirty or s.ready for s in self.sessions.values()):
            lock, self._lock = self._lock, None
            lock.__exit__(None, None, None)

    def trim(self):
        """1 マップの件数と全マップの容量を、上限に収める。履歴の端から除くので、適用順は崩れない。"""
        while True:
            sessions = self.sessions.values()
            crowded = [s for s in sessions if len(s.undo_stack) + len(s.redo_stack) > self.limit]
            if not crowded and self.used <= self.capacity:
                return
            stacks = [stack for s in crowded or sessions for stack in (s.undo_stack, s.redo_stack) if stack]
            min(stacks, key=lambda stack: stack[0].order).pop(0)

    @property
    def used(self):
        return sum(delta.size for s in self.sessions.values() for delta in (*s.undo_stack, *s.redo_stack))

    # ---- 外部変更

    def state(self):
        root = self.project.root
        try:
            return content(root / STATE), content(root / project_file(root))
        except Problem:
            # 管理ファイルが複数ある間は、使えるものを決められない。
            return content(root / STATE), None

    def moved(self):
        """前回の確認の後に、他のプロセスが保存した可能性があるかどうか。"""
        return self.state() != self.stamp

    def outdated(self):
        """外部で変更された、未保存の変更がないマップ。消えたマップも含む。"""
        stamp = self.state()
        result = []
        try:
            self.project.definition = read_definition(self.project.root)
        except Problem:
            pass  # 名前と説明は、読めるようになるまで前の内容を使う。
        for session in list(self.sessions.values()):
            if session.dirty or session.ready:
                continue
            try:
                session.verify()
            except Problem as exc:
                if exc.code not in ("EXTERNAL_MODIFICATION", "READ_FAILED"):
                    raise
                result.append(session)
        self.stamp = stamp
        return result
