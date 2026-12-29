"""documents/11-Environment.md 第 5 章の性能目標を測る。

使い方: python ai_temporary/tools/benchmark.py [--fast]
一時フォルダに試験用プロジェクトを作り、終わったら削除する。--fast は最大サイズ 8 枚の項目を省く。
"""

import gc
from itertools import count
from pathlib import Path
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tile_map_master.adapters import json_io  # noqa: E402
from tile_map_master.adapters.project import Project, read_bytes  # noqa: E402
from tile_map_master.application import operations, saving  # noqa: E402
from tile_map_master.application.editing import Edit, encode_layer  # noqa: E402
from tile_map_master.application.session import Workspace  # noqa: E402
from tile_map_master.core.layers import read_rows  # noqa: E402
from tile_map_master.core.model import Layer  # noqa: E402
from tile_map_master.core.rendering import Renderer, scene_from_map  # noqa: E402

SIDE = 1024
SIZE = 8
KINDS = 200


def timed(run, times=3):
    """最も速い回の秒数。他のプログラムの影響を除く。"""
    result = []
    for _ in range(times):
        start = time.perf_counter()
        value = run()
        result.append(time.perf_counter() - start)
    return min(result), value


def build(root):
    """4 文字の ID を持つ属性 KINDS 件と、空のレイヤー 1 枚のマップ。"""
    saving.create_project(root, SIZE)
    project = Project(root)
    saving.create_map(project, "big", SIDE, SIDE, 256)
    rng = np.random.default_rng(0)

    def fill(edit):
        # 透明な部分と半透明な部分を含む、見本より重い絵柄にする。
        operations.apply(edit, operations.read(saving.encode(saving.head("Operations", operations=[
            item for n in range(KINDS) for item in (
                dict(op="CreateChipImage", id=f"c{n:03}"),
                dict(op="CreateAttribute", id=f"a{n:03}", chipImage=f"c{n:03}"))]))))
        for chip in edit.data.chips.values():
            for name in chip.elements:
                pixels = rng.integers(0, 256, (SIZE, SIZE, 4), np.uint8)
                # 1 割を半透明、3 割を透明にする。
                pixels[..., 3] = rng.choice([0, 128, 255], (SIZE, SIZE), p=[.3, .1, .6])
                pixels[pixels[..., 3] == 0] = 0
                chip.elements[name] = pixels
    saving.change(project, "big", fill, [], "apply", confirm=True)
    return project


def measure(fast=False):
    """(項目, 秒, 目標の秒) を順に返す。"""
    rng = np.random.default_rng(1)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "project"
        project = build(root)
        data = project.load("big")
        names = data.names
        definition = data.layers[0].definition
        dense = rng.integers(1, KINDS + 1, (SIDE, SIDE), np.uint16)
        dense[:, 1:][dense[:, 1:] == dense[:, :-1]] = 0
        sparse = np.repeat(rng.integers(1, KINDS + 1, (SIDE, SIDE // 4), np.uint16), 4, axis=1)
        turn = count(1)

        def save(grids):
            """レイヤーを差し替えて保存する。毎回違う内容にする。"""
            def action(edit):
                edit.data.layers = {n: Layer(definition, np.roll(grid, next(turn), 0)) for n, grid in enumerate(grids)}
                edit.data.definition = edit.data.definition | dict(layers=list(range(len(grids))))
            saving.change(project, "big", action, [], "apply", confirm=True)

        def load():
            return project.load("big")

        def load_layer():
            """チップ画像などを除いた、レイヤー 1 枚分の読み込み、検査、展開。"""
            # 実際の読み込みと同じく、循環参照の回収を止める。
            gc.disable()
            try:
                data = json_io.load(read_bytes(path, path.name), "TileMapLayer", problems.append)
                return read_rows(data["rows"], SIDE, SIDE, index, problems.append)
            finally:
                gc.enable()
        path = root / "Maps/big/GridMaps/Layer_0.json"
        index, problems = {name: n for n, name in enumerate(names, 1)}, []
        save([dense])
        yield "最も細かい配置のレイヤー 1 枚の読み込み", timed(load_layer)[0], 1
        yield "同 1 枚とチップ画像 200 件を含むマップの読み込み", timed(load)[0], None
        yield "同 1 枚の JSON 生成", timed(lambda: encode_layer(Layer(definition, dense), names))[0], None
        yield "同 1 枚の保存（読み込みを含む）", timed(lambda: save([dense]))[0], None
        space = Workspace(root)
        session = space.open("big")

        def repaint():
            """編集を終えた状態から、保存だけを測る。"""
            def action(edit):
                edit.layer(0).grid = np.roll(dense, next(turn), 0)
            session.perform(action)
            start = time.perf_counter()
            session.save([])
            return time.perf_counter() - start
        yield "同 1 枚の保存（GUI、編集済み）", min(repaint() for _ in range(3)), 1
        space.close("big")
        save([sparse])
        yield "平均 4 セルで変わるレイヤー 1 枚の読み込み", timed(load_layer)[0], .3
        data = load()
        for title, grid, goal in (
                ("同じ属性のレイヤーの塗りつぶし", np.ones((SIDE, SIDE), np.uint16), .2),
                ("空セル 70%、ばらばらな配置の塗りつぶし",
                 np.where(rng.random((SIDE, SIDE)) < .7, 0, dense).astype(np.uint16), 2)):
            data.layers[0] = Layer(definition, grid)
            empty = np.argwhere(grid == grid[0, 0])[0]
            item = dict(op="FloodFill", layer=0, at=[int(n) for n in empty[::-1]], attribute="a005")

            def flood():
                edit = Edit(data)
                operations.apply(edit, [item])
                return edit
            yield title, timed(flood)[0], goal
        layers = 1 if fast else 8
        grids = [np.roll(dense, n * 7, 1) for n in range(layers)]
        data.layers = {n: Layer(definition, grid) for n, grid in enumerate(grids)}
        data.definition = data.definition | dict(layers=list(range(layers)))
        renderer = Renderer(scene_from_map(data))
        camera = count(0, 3)
        for width, height, goal in ((384, 216, .033), (1536, 864, .1)):
            def draw():
                return renderer.draw((width, height), (next(camera), 5), 0)
            draw()
            yield f"{width}×{height} px、{layers} レイヤーの描画", timed(draw, 10)[0], goal
        if not fast:
            yield "最も細かい配置 8 枚の保存（読み込みを含む）", timed(lambda: save(grids), 1)[0], None
            yield "最も細かい配置 8 枚の読み込み", timed(load, 2)[0], 8


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for label, seconds, limit in measure("--fast" in sys.argv):
        state = "" if limit is None else "達成" if seconds <= limit else "未達"
        print(f"{seconds * 1000:8.0f} ms  目標 {'-' if limit is None else f'{limit * 1000:.0f} ms':>8}  {state:2}  {label}",
              flush=True)
