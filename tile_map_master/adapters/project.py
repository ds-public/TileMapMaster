"""プロジェクトの探索と、制作データ一式の読み込み。"""

from datetime import datetime, timezone
import gc
import os
from pathlib import Path

from ..core import progress, validation
from ..core.forms import encode
from ..core.ids import check_id
from ..core.layers import read_rows
from ..core.model import Chip, Layer, MapData
from ..core.problem import Problem, Problems
from . import json_io, png_io
from .files import content, digest, is_link

# プロジェクトの管理ファイル。{プロジェクトフォルダ名}.tmm.json をプロジェクトの直下に置く。
SUFFIX = ".tmm.json"
# 以前の版の管理ファイル。次に保存するときに、新しい名前へ替える。
LEGACY = ".TileMapMaster/Project.json"
VARIABLE = "TILEMAPMASTER_PROJECT"


def project_files(root):
    """管理ファイルの候補。新しい名前のものがなければ、以前の名前のもの。"""
    root = Path(root)
    found = sorted(path.name for path in root.glob("*" + SUFFIX) if path.is_file())
    return found or [LEGACY] * (root / LEGACY).is_file()


def project_file(root, saving=False):
    """管理ファイルの、root からの相対パス。saving なら、保存に使う名前。

    フォルダの名前を変えても使えるよう、1 つだけなら、フォルダと名前が違っていてもよい。
    """
    root = Path(root)
    name = root.name + SUFFIX
    found = [file for file in project_files(root) if not (saving and file == LEGACY)]
    same = [file for file in found if file.casefold() == name.casefold()]
    if same or len(found) == 1:
        return (same or found)[0]
    if found:
        raise Problem("INVALID_ARGUMENT", f"プロジェクトの管理ファイルが複数あります。{name} だけを残してください。",
                      value=found)
    return name


def read_definition(root):
    """管理ファイルの内容。"""
    file = project_file(root)
    problems = []
    data = json_io.load(read_bytes(Path(root) / file, file), "TileMapProject", problems.append)
    if problems:
        problems[0].place["file"] = file
        raise problems[0]
    return json_io.canonical("TileMapProject", data)


def saved_at(root):
    """プロジェクトを最後に保存した日時。記録がなければ、管理ファイルの更新日時。"""
    text = read_definition(root).get("savedAt")
    found = datetime.fromisoformat(text) if text else datetime.fromtimestamp(
        (Path(root) / project_file(root)).stat().st_mtime, timezone.utc)
    return found.astimezone()


def now():
    """管理ファイルに書く、今の日時。"""
    return f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"


def stamped(root, values=()):
    """管理ファイルに、今の日時と values を書くための変更。以前の名前のものは消す。"""
    old, new = project_file(root), project_file(root, True)
    if content(Path(root) / old) is None:
        return {}
    data = read_definition(root) | dict(values) | dict(savedAt=now())
    return {new: encode(json_io.checked("TileMapProject", data))} | ({old: None} if old != new else {})


def find_project(explicit=None):
    """明示指定、環境変数、現在のフォルダから上への順で探す。"""
    named = explicit or os.environ.get(VARIABLE)
    if named:
        root = Path(named).resolve()
        if not project_files(root):
            raise Problem("INVALID_ARGUMENT", f"{named} はプロジェクトではありません。", value=str(named))
        return root
    here = Path.cwd()
    for folder in (here, *here.parents):
        if project_files(folder):
            return folder
    raise Problem("INVALID_ARGUMENT", "プロジェクトが見つかりません。--project で指定してください。")


def read_bytes(path, file):
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Problem("READ_FAILED", f"{file} を読み込めません。{exc.strerror}", file=file) from exc


def entries(folder):
    """フォルダの中身を名前順に返す。フォルダがなければ空。"""
    try:
        return sorted(folder.iterdir(), key=lambda p: p.name)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as exc:
        raise Problem("READ_FAILED", f"{folder.name} を読み込めません。{exc.strerror}", file=folder.name) from exc


def real_folder(path):
    """プロジェクト外へつながるリンクは、制作データとして扱わない。"""
    return path.is_dir() and not is_link(path)


def real_file(path):
    return path.is_file() and not path.is_symlink()


def revision(files):
    """制作ファイルの相対パスと SHA-256 の一覧から、マップ全体の照合値を作る。"""
    listing = "".join(f"{file}\0{value}\n" for file, value in sorted(files.items()))
    return "sha256:" + digest(listing.encode())


class Project:
    def __init__(self, root):
        self.root = Path(root)
        self.definition = read_definition(self.root)

    def maps(self, warn=lambda problem: None):
        """マップ ID を文字コード順に返す。マップとみなせないものは warn に渡す。"""
        names = []
        for item in entries(self.root / "Maps"):
            try:
                usable = real_folder(item) and check_id(item.name)
            except Problem:
                usable = False
            if usable:
                names.append(item.name)
            else:
                warn(Problem("UNKNOWN_FILE", "マップではないため無視しました。", file=f"Maps/{item.name}"))
        return names

    def summary(self, name):
        """一覧用に Map.json だけを読み、(定義または None, 問題の一覧) を返す。"""
        found = []
        try:
            data = json_io.load(read_bytes(self.root / "Maps" / name / "Map.json", "Map.json"), "TileMap", found.append)
        except Problem as exc:
            return None, [exc]
        return data, found

    def folder(self, name):
        if name not in self.maps():
            raise Problem("UNKNOWN_ID", f"マップ {name} は存在しません。", value=dict(kind="map", id=name))
        return self.root / "Maps" / name

    def editor(self, name):
        """マップの編集設定だけを読む。"""
        file = ".TileMapMaster/Editor.json"
        path = self.folder(name) / file
        if not path.exists():
            return {"type": "MapEditor", "formatVersion": 1}
        problems = []
        data = json_io.load(read_bytes(path, file), "MapEditor", problems.append)
        for problem in problems:
            problem.place.setdefault("file", file)
        if problems:
            raise Problems(problems)
        return json_io.canonical("MapEditor", data)

    def load(self, name, folder=None):
        """マップ全体を読み込む。内容の問題は例外にせず、結果の problems に集める。

        folder を指定すると、プロジェクト内のマップの代わりにそのフォルダを読む。
        """
        folder = folder or self.folder(name)
        # 区間の多い JSON では循環参照の回収が繰り返し走るため、読み込みの間だけ止める。
        enabled = gc.isenabled()
        gc.disable()
        try:
            return _Loader(self, name, folder).run()
        finally:
            if enabled:
                gc.enable()


class _Loader:
    def __init__(self, project, name, folder):
        self.project = project
        self.size = project.definition["chipSize"]
        self.folder = folder
        self.data = MapData(name)
        # 内容が壊れたものも含めて、存在する ID。
        self.known = {kind: set() for kind in validation.LABELS}

    def reporter(self, file):
        def report(problem):
            problem.place.setdefault("file", file)
            self.data.problems.append(problem)
        return report

    def ignore(self, item):
        file = item.relative_to(self.folder).as_posix()
        self.data.warnings.append(Problem("UNKNOWN_FILE", "仕様にないため無視しました。", file=file))

    def read(self, file):
        progress.check()
        raw = read_bytes(self.folder / file, file)
        self.data.files[file] = digest(raw)
        return raw

    def document(self, file, kind):
        """JSON を読み、正式書式に揃えて返す。問題があれば None。"""
        if not real_file(self.folder / file):
            self.reporter(file)(Problem("MISSING_FILE", "必要なファイルがありません。"))
            return None
        data = json_io.load(self.read(file), kind, self.reporter(file))
        return None if data is None else json_io.canonical(kind, data)

    def settings(self, file, kind):
        """省略できる編集設定。"""
        data = self.document(file, kind) if (self.folder / file).exists() else None
        return data or {"type": kind, "formatVersion": 1}

    def scan(self, folder, usable, suffix="", kind=None, skip=()):
        """フォルダ内の ID を返す。対象でないものは警告し、ID の誤りは問題とする。"""
        names = []
        for item in entries(self.folder / folder):
            if item.name in skip:
                continue
            if not usable(item) or not item.name.endswith(suffix):
                self.ignore(item)
                continue
            try:
                names.append(check_id(item.name.removesuffix(suffix), kind))
            except Problem as exc:
                self.reporter(f"{folder}/{item.name}")(exc)
        validation.check_clashes(names, folder, self.reporter(folder))
        return names

    def run(self):
        data = self.data
        data.definition = self.document("Map.json", "TileMap")
        data.editor = self.settings(".TileMapMaster/Editor.json", "MapEditor")
        for name in self.scan("Attributes", real_file, ".json"):
            self.known["attribute"].add(name)
            self.attribute(name)
        numbers = validation.check_indexes(data.attributes, self.reporter)
        data.unnumbered = frozenset(numbers)
        for name, index in numbers.items():
            data.attributes[name] = json_io.canonical("TileAttribute", data.attributes[name] | dict(index=index))
        for name in self.scan("ChipImages/Palettes", real_file, ".json"):
            self.known["palette"].add(name)
            self.checked(f"ChipImages/Palettes/{name}.json", "TilePalette", validation.check_palette,
                         data.palettes, name)
        for name in self.scan("ChipImages", real_folder, kind="chip", skip=("Palettes",)):
            self.known["chipImage"].add(name)
            self.chip(name)
        data.names = tuple(sorted(self.known["attribute"]))
        if len(data.names) > 65535:
            self.reporter("Attributes")(Problem("OUT_OF_RANGE", "属性は 65,535 件までです。", value=len(data.names)))
        elif data.definition:
            self.layers()
        if data.definition:
            validation.check_map(data, self.project.definition, self.reporter("Map.json"))
            validation.check_colors(data, data.warnings.append)
        validation.check_references(data, self.known, self.reporter(""))
        self.unknown()
        data.revision = revision(data.files)
        return data

    def checked(self, file, kind, check, store, name):
        definition = self.document(file, kind)
        if definition:
            check(definition, self.reporter(file))
            store[name] = definition

    def attribute(self, name):
        file = f"Attributes/{name}.json"
        definition = self.document(file, "TileAttribute")
        if definition:
            if "collision" in definition:
                definition["collision"] = validation.normalize_collision(
                    definition["collision"], self.size, self.reporter(file))
            self.data.attributes[name] = definition

    def chip(self, name):
        folder = f"ChipImages/{name}"
        chip = Chip(self.document(f"{folder}/{name}.json", "ChipImage"),
                    self.settings(f"{folder}/.TileMapMaster/Editor.json", "ChipImageEditor"))
        for element in self.scan(f"{folder}/Elements", real_file, ".png"):
            self.known["element"].add(f"{name}/{element}")
            file = f"{folder}/Elements/{element}.png"
            raw = self.read(file)
            try:
                chip.elements[element] = png_io.read_element(raw, self.size)
            except Problem as exc:
                self.reporter(file)(exc)
        for animation in self.scan(f"{folder}/Animations", real_file, ".json"):
            self.known["animation"].add(f"{name}/{animation}")
            self.checked(f"{folder}/Animations/{animation}.json", "ChipAnimation", validation.check_animation,
                         chip.animations, animation)
        if chip.definition is None:
            return
        validation.check_chip(chip.definition, self.reporter(f"{folder}/{name}.json"))
        # 自分自身への明示的な参照は、省略した形に揃える。
        keys = [key for a in chip.animations.values() for key in a["tracks"].get("image", [])]
        for image in [chip.definition["image"], *(key["value"] for key in keys)]:
            if image.get("chipImage") == name:
                del image["chipImage"]
        self.data.chips[name] = chip

    def layers(self):
        index = {name: i for i, name in enumerate(self.data.names, 1)}
        for number in sorted(set(self.data.definition["layers"])):
            file = f"GridMaps/Layer_{number}.json"
            definition = self.document(file, "TileMapLayer")
            if definition:
                rows = definition.pop("rows")
                grid = read_rows(rows, definition["width"], definition["height"], index, self.reporter(file))
                if grid is not None:
                    self.data.layers[number] = Layer(definition, grid)

    def unknown(self):
        """固定名で扱うフォルダにある、仕様にないものを警告する。"""
        numbers = self.data.definition["layers"] if self.data.definition else range(8)
        folders = {"": {"Map.json", "GridMaps", "Attributes", "ChipImages", "Output", ".TileMapMaster"},
                   ".TileMapMaster": {"Editor.json", "Deploy.json"},
                   "GridMaps": {f"Layer_{n}.json" for n in numbers}}
        for name in self.known["chipImage"]:
            folders[f"ChipImages/{name}"] = {f"{name}.json", ".TileMapMaster", "Elements", "Animations"}
            folders[f"ChipImages/{name}/.TileMapMaster"] = {"Editor.json"}
        for folder, expected in folders.items():
            for item in entries(self.folder / folder):
                if item.name not in expected:
                    self.ignore(item)
