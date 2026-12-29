"""アニメーションの評価と描画。仕様書の式を 1 画素ずつ計算する実装を基準にして比べる。"""

from decimal import Decimal
from fractions import Fraction
from math import ceil, floor
import time

import numpy as np
from PIL import Image
import pytest

from tile_map_master.adapters.png_io import encode as png
from tile_map_master.adapters.project import Project
from tile_map_master.cli import execute
from tile_map_master.core.animation import POSE, evaluate, frame_at, posed
from tile_map_master.core.colors import rgba
from tile_map_master.core.model import Layer
from tile_map_master.core.rendering import ZOOMS, Look, Renderer, Scene, camera_range, placement

SCROLL = dict(mode="Follow", offset=dict(x=0, y=0), velocity=dict(x=0, y=0), factor=dict(x=1, y=1))


def make_layer(grid, pivot=(0.5, 0.5), **scroll):
    grid = np.array(grid, np.uint16)
    return Layer(dict(width=grid.shape[1], height=grid.shape[0],
                      pivot=dict(x=Decimal(str(pivot[0])), y=Decimal(str(pivot[1]))), scroll=SCROLL | scroll), grid)


def make_look(*images, animation=None, representative="#FF123456", **pose):
    return Look(POSE | pose | dict(image=0), lambda number: images[number], representative, animation)


# ---- 基準実装。08-PreviewRendering.md と 07-ChipAnimation.md の式をそのまま書く。


def naive_pixel(look, u, v, size, now):
    """チップ画像のチップ内 (u, v) の RGBA。描かない場合は None。"""
    state = dict(look.initial)
    if look.animation:
        total = now * look.animation["frameRate"] // 1_000_000
        frame = total % look.animation["durationFrames"]
        for name, keys in look.animation["tracks"].items():
            for key in keys:
                if key["frame"] <= frame:
                    state[name] = key["value"]
    if not state["visible"]:
        return None
    last = size - 1
    a, b = {0: (u, v), 90: (v, last - u), 180: (last - u, last - v), 270: (last - v, u)}[state["rotation"]]
    if state["flipX"]:
        a = last - a
    if state["flipY"]:
        b = last - b
    pixel = look.images(state["image"])[b, a].tolist()
    return [(p * int(c) + 127) // 255 for p, c in zip(pixel, rgba(state["color"]))]


def naive(scene, viewport, camera, now, zoom, shown, grid):
    size = scene.size

    def place(number):
        definition = scene.layers[number].definition
        scroll = definition["scroll"]
        mode, factor, offset, repeat = scroll["mode"], scroll["factor"], scroll["offset"], scroll.get("repeat", {})
        if number == scene.base:
            mode, factor, offset, repeat = "Follow", dict(x=1, y=1), dict(x=0, y=0), dict(x=False, y=False)
        velocity = scroll["velocity"]
        seconds = Fraction(now, 1_000_000)
        mx, my = {"Static": (0, 0), "Auto": (Fraction(velocity["x"]) * seconds, Fraction(velocity["y"]) * seconds),
                  "Follow": (-Fraction(factor["x"]) * camera[0], -Fraction(factor["y"]) * camera[1])}[mode]
        lw, lh = definition["width"] * size, definition["height"] * size
        px, py = Fraction(definition["pivot"]["x"]), Fraction(definition["pivot"]["y"])
        left = floor(viewport[0] // 2 + offset["x"] + mx - px * lw + Fraction(1, 2))
        top = floor(viewport[1] // 2 - offset["y"] - my - (1 - py) * lh + Fraction(1, 2))
        auto = mode == "Auto"
        return (left, top, lw, lh, repeat.get("x", auto and velocity["x"] != 0),
                repeat.get("y", auto and velocity["y"] != 0))

    places = {n: place(n) for n in scene.layers}
    logical = [i // (zoom // 100) if zoom >= 100 else i * (100 // zoom) + 100 // zoom // 2 for i in range(5000)]
    width, height = (ceil(Fraction(side * zoom, 100)) for side in viewport)
    out = np.zeros((height, width, 4), np.uint8)

    def on_line(i, start):
        if zoom >= 100:
            z = zoom // 100
            return i % z == 0 and (i // z - start) % size == 0
        k = 100 // zoom
        return any((x - start) % size == 0 for x in range(i * k, i * k + k))

    for j in range(height):
        for i in range(width):
            left, top = places[scene.base][:2]
            color = [0x0F, 0x4C, 0x5C] if grid and (on_line(i, left) or on_line(j, top)) else [0, 0, 0]
            for number in sorted(shown):
                left, top, lw, lh, rx, ry = places[number]
                x, y = logical[i] - left, logical[j] - top
                x, y = x % lw if rx else x, y % lh if ry else y
                if not (0 <= x < lw and 0 <= y < lh):
                    continue
                index = scene.layers[number].grid[y // size, x // size]
                pixel = naive_pixel(scene.looks[index - 1], x % size, y % size, size, now) if index else None
                if pixel:
                    *rgb, alpha = pixel
                    color = [(s * alpha + d * (255 - alpha) + 127) // 255 for s, d in zip(rgb, color)]
            out[j, i] = *color, 255
    return out


def random_scene(random, size):
    def images():
        result = []
        for _ in range(3):
            pixels = random.integers(0, 256, (size, size, 4), np.uint8)
            pixels[..., 3] = random.choice([0, 255, 128, 1, 254], (size, size), p=[.3, .4, .1, .1, .1])
            result.append(pixels)
        return result

    def pose():
        return dict(rotation=int(random.choice([0, 90, 180, 270])), flipX=bool(random.integers(2)),
                    flipY=bool(random.integers(2)), color=["#FFFFFFFF", "#80FF8040"][random.integers(2)])

    looks = []
    for number in range(6):
        animation = None
        if number % 2:
            tracks = {name: [dict(frame=f, value=value()) for f in sorted(random.choice(7, 2, replace=False).tolist())]
                      for name, value in (("image", lambda: int(random.integers(3))),
                                          ("rotation", lambda: pose()["rotation"]), ("color", lambda: pose()["color"]),
                                          ("visible", lambda: bool(random.integers(2))))}
            animation = dict(frameRate=int(random.integers(1, 121)), durationFrames=7, tracks=tracks)
        looks.append(make_look(*images(), animation=animation, **pose()))
    looks[4].initial["visible"] = False
    layers = {}
    for number in range(4):
        height, width = random.integers(1, 6, 2)
        scroll = dict(mode=str(random.choice(["Static", "Auto", "Follow"])),
                      offset=dict(x=int(random.integers(-9, 9)), y=int(random.integers(-9, 9))),
                      velocity=dict(x=Decimal(int(random.integers(-300, 300))) / 8, y=Decimal(int(random.integers(-2, 3)))),
                      factor=dict(x=Decimal("0.3"), y=Decimal("1.25")))
        if random.integers(2):
            scroll["repeat"] = {a: bool(random.integers(2)) for a in "xy"[:random.integers(1, 3)]}
        layers[number] = make_layer(random.integers(0, 7, (height, width)), random.choice([0, .5, 1, .333333], 2), **scroll)
    return Scene(size, int(random.integers(4)), layers, looks)


@pytest.mark.parametrize("seed", range(60))
def test_matches_naive_implementation(seed):
    random = np.random.default_rng(seed)
    scene = random_scene(random, int(random.choice([8, 16, 24, 32])))
    renderer = Renderer(scene)
    # 同じ Renderer を使い回し、時刻を戻しても結果が変わらないことも確かめる。
    for _ in range(3):
        zoom = ZOOMS[(seed + int(random.integers(2))) % 5]
        side = 4000 // zoom
        viewport = tuple(random.integers(1, max(side, 2) + 1, 2).tolist())
        camera = tuple(random.integers(-60, 60, 2).tolist())
        now = int(random.integers(0, 3_000_000))
        shown = [n for n in range(4) if random.integers(5)]
        grid = bool(random.integers(2))
        image = renderer.draw(viewport, camera, now, zoom, shown, grid)
        assert np.array_equal(image, naive(scene, viewport, camera, now, zoom, shown, grid)), (viewport, zoom, camera)


def test_bands_do_not_change_result(monkeypatch):
    """並列処理の帯の境目が、結果に現れない。"""
    from tile_map_master.core import rendering
    renderer = Renderer(random_scene(np.random.default_rng(3), 24))
    for zoom in ZOOMS:
        viewport = [41000 // zoom, 33300 // zoom]
        image = renderer.draw(viewport, (7, -5), 700_000, zoom, grid=True)
        with monkeypatch.context() as patch:
            patch.setattr(rendering, "BAND", 10**6)
            assert np.array_equal(image, renderer.draw(viewport, (7, -5), 700_000, zoom, grid=True))


def test_single_chip_position():
    image = np.full((8, 8, 4), 255, np.uint8)
    scene = Scene(8, 0, {0: make_layer([[1]])}, [make_look(image)])
    drawn = Renderer(scene).draw((384, 216))
    rows, columns = np.nonzero(drawn[..., 0])
    assert (columns.min(), rows.min(), columns.max(), rows.max()) == (188, 104, 195, 111)


def test_directions():
    """カメラ、オフセット、速度、ピボットは上が正。"""
    def top_left(number=1, camera=(0, 0), now=0, **options):
        return [start for start, _ in placement(make_layer([[1]], **options), number == 0, 8, (100, 100), camera, now)]
    assert top_left() == [46, 46]
    assert top_left(camera=(10, 10)) == top_left(0, camera=(10, 10)) == [36, 56]
    assert top_left(offset=dict(x=3, y=5)) == [49, 41] and top_left(0, offset=dict(x=3, y=5)) == [46, 46]
    assert top_left(mode="Auto", velocity=dict(x=4, y=2), now=500_000, camera=(9, 9)) == [48, 45]
    assert top_left(mode="Static", camera=(9, 9)) == [46, 46]
    assert top_left(pivot=(0, 0)) == [50, 42] and top_left(pivot=(1, 1)) == [42, 50]


def test_rounding_is_exact():
    """浮動小数点では 0.5 をわずかに下回る値も、正しく丸める。"""
    layer = make_layer([[1]], (0, 1), mode="Auto", velocity=dict(x=Decimal("0.1"), y=0))
    for now, left in ((4_999_999, 0), (5_000_000, 1), (14_999_999, 1), (15_000_000, 2)):
        assert placement(layer, False, 8, (0, 0), (0, 0), now)[0] == (left, True)
    layer = make_layer([[1]], (0, 1), factor=dict(x=Decimal("0.5"), y=1))
    assert [placement(layer, False, 8, (0, 0), (x, 0), 0)[0][0] for x in (1, -1, 3, -3)] == [0, 1, -1, 2]


def test_auto_scroll_wraps_without_seam():
    random = np.random.default_rng(1)
    looks = [make_look(random.integers(0, 256, (8, 8, 4), np.uint8)) for _ in range(6)]
    layers = {0: make_layer([[0]]), 1: make_layer([[1, 2, 3], [4, 5, 6]], mode="Auto", velocity=dict(x=24, y=0))}
    renderer = Renderer(Scene(8, 0, layers, looks))
    first = renderer.draw((50, 30))
    assert np.array_equal(renderer.draw((50, 30), time=1_000_000), first)
    assert not np.array_equal(renderer.draw((50, 30), time=999_999 - 41_666), first)
    assert np.array_equal(renderer.draw((50, 30), time=500_000)[:, 12:], first[:, :-12])


def test_distant_camera():
    scene = Scene(8, 0, {0: make_layer([[1]]), 1: make_layer([[1, 0]], repeat=dict(x=True, y=True))},
                  [make_look(np.full((8, 8, 4), 255, np.uint8))])
    renderer = Renderer(scene)
    assert np.array_equal(renderer.draw((40, 40), (16 * 10**30, 8 * 10**30), layers=[1]), renderer.draw((40, 40), layers=[1]))
    assert not renderer.draw((40, 40), (10**30, 0), layers=[0])[..., 0].any()


@pytest.mark.parametrize("state, expected", [
    ({}, "abcd"), (dict(flipX=True), "badc"), (dict(flipY=True), "cdab"), (dict(flipX=True, flipY=True), "dcba"),
    (dict(rotation=90), "cadb"), (dict(rotation=180), "dcba"), (dict(rotation=270), "bdac"),
    (dict(rotation=90, flipX=True), "dbca"),
])
def test_posed(state, expected):
    """2×2 の画像で、左上、右上、左下、右下の順に並びを示す。"""
    pixels = np.array([[[ord(c)] * 4 for c in row] for row in ("ab", "cd")], np.uint8)
    assert "".join(map(chr, posed(pixels, POSE | state)[..., 0].ravel())) == expected


def test_multiply_rounding():
    pixels = np.array([[[255, 128, 1, 255]]], np.uint8)
    assert posed(pixels, POSE | dict(color="#80FF8000"))[0, 0].tolist() == [255, 64, 0, 128]


def test_frames_and_keys():
    animation = dict(frameRate=60, durationFrames=40, tracks=dict(
        rotation=[dict(frame=20, value=90)], visible=[dict(frame=0, value=False), dict(frame=1, value=True)]))
    assert [frame_at(animation, t) for t in (0, 16_666, 16_667, 666_666, 666_667)] == [0, 0, 1, 39, 0]
    assert evaluate(POSE, animation, 0) == POSE | dict(visible=False)
    assert evaluate(POSE, animation, 19)["rotation"] == 0 and evaluate(POSE, animation, 39)["rotation"] == 90


def test_dots():
    image = np.zeros((8, 8, 4), np.uint8)
    looks = [make_look(image, representative="#FF000001"), make_look(image, representative="#FF000002", visible=False),
             make_look(image, representative="#00000000"), make_look(image, representative="#FF000004")]
    layers = {0: make_layer([[1, 1, 1, 1]], (0, 0)), 1: make_layer([[2, 3], [4, 0]], mode="Auto", velocity=dict(x=9, y=9)),
              2: make_layer([[0, 0], [1, 2]])}
    renderer = Renderer(Scene(8, 0, layers, looks))
    assert renderer.dots()[..., 2].tolist() == [[1, 1, 1, 1], [1, 0, 0, 0]]
    assert renderer.dots([1])[..., 2].tolist() == [[0, 0], [4, 0]]
    assert renderer.dots([]).tolist() == [[[0, 0, 0, 255]] * 4]


def test_miniature():
    """基準レイヤーと同じ動きのレイヤーだけを、実際の位置で重ねる。"""
    image = np.zeros((8, 8, 4), np.uint8)
    looks = [make_look(image, representative=f"#FF00000{n}") for n in range(1, 5)] + [make_look(image, representative="#00000000")]
    follow = dict(mode="Follow", repeat=dict(x=False, y=False))
    layers = {0: make_layer([[1, 5, 1, 1]] * 2, (0, 0)),
              1: make_layer([[2]], (0, 0), factor=dict(x=1, y=1), offset=dict(x=11, y=0), **follow),
              2: make_layer([[3]], (0, 0), factor=dict(x=0.5, y=1), offset=dict(x=0, y=0), **follow),
              3: make_layer([[4]], (0, 0), mode="Auto", velocity=dict(x=9, y=9))}
    renderer = Renderer(Scene(8, 0, layers, looks))
    # 11 px のずれは、セルの中央が入る 1 列目に当たる。上下は左下が起点なので、下の行になる。
    assert renderer.miniature()[..., 2].tolist() == [[1, 0, 1, 1], [1, 2, 1, 1]]
    assert renderer.miniature([0])[..., 2].tolist() == [[1, 0, 1, 1]] * 2
    layers[1].definition["scroll"]["repeat"]["x"] = True
    assert renderer.miniature([1])[..., 2].tolist() == [[0] * 4, [2] * 4]


@pytest.mark.parametrize("pivot", [(0, 0), (0.5, 0.5), (1, 0.25)])
def test_camera_range(pivot):
    scene = Scene(8, 0, {0: make_layer([[1] * 5] * 3, pivot)}, [])
    for view in ((16, 9), (15, 24), (100, 60)):
        ranges = camera_range(scene, view)
        starts = [[start for start, _ in placement(scene.layers[0], True, 8, view, ends, 0)] for ends in zip(*ranges)]
        for axis, (side, length) in enumerate(zip(view, (40, 24))):
            low, high = ranges[axis]
            places = sorted(start[axis] for start in starts)
            if side <= length:
                assert places == [side - length, 0]
            else:
                assert low == high and 0 <= places[0] <= side - length


# ---- render コマンド


@pytest.fixture
def render(sandbox, tmp_path):
    def run(*args, output=tmp_path / "Preview.png"):
        result = execute(["render", "Demo", "--output", str(output), "--project", str(sandbox.root), *args])
        if not result["success"]:
            return result, None
        with Image.open(output) as image:
            assert image.mode == "RGBA" and image.size == (result["data"]["width"], result["data"]["height"])
            return result, np.array(image)
    return run


def test_render_command(sandbox, render):
    result, image = render()
    assert result["data"] | dict(source="authoring", width=384, height=216, layers=[0, 1], zoom=100) == result["data"]
    # 6×4 チップのレイヤーが中央にあり、3 行目の左端が soil、5 番目が grass。
    assert image[108 + 4, 192 - 20].tolist() == [0x80, 0x40, 0x20, 255]
    assert image[108 + 4, 192 + 12].tolist() == [0, 255, 0, 255]
    assert image[108 - 4, 192].tolist() == [0, 0, 0, 255]
    # grass はフレーム 10（1 秒）で grass_1 に変わる。
    assert render("--time", "0.999999")[1][112, 204].tolist() == [0, 255, 0, 255]
    assert render("--time", "1")[1][112, 204].tolist() == [0, 128, 0, 255]
    assert render("--camera", "-8,8")[1][120, 212].tolist() == [0, 255, 0, 255]
    assert render("--zoom", "50", "--viewport", "65x33")[1].shape == (17, 33, 4)
    assert render("--screen", "64x32", "--zoom", "400")[1].shape == (128, 256, 4)
    assert not render("--layers", "1")[1][..., :3].any() and not render("--layers", "")[1][..., :3].any()
    assert (render("--grid", "on")[1][0, 192 - 24 + 8] == [0x0F, 0x4C, 0x5C, 255]).all()


def test_render_dots_and_trial(sandbox, render):
    _, image = render("--view", "dots")
    assert image.shape == (4, 6, 4) and image[2, 4].tolist() == [0, 255, 0, 255]
    sandbox.change("ChipImages/grass/grass.json", deployAnimation=None)
    assert render("--time", "1")[1][112, 204].tolist() == [0, 255, 0, 255]
    assert render("--time", "1", "--animation", "grass/wave")[1][112, 204].tolist() == [0, 128, 0, 255]


def test_render_uses_screen_setting(sandbox, render):
    sandbox.put(".TileMapMaster/Editor.json", sandbox.head("MapEditor", screen=dict(width=33, height=21)))
    assert render()[1].shape == (21, 33, 4)


@pytest.mark.parametrize("args, status", [
    (["--view", "dots", "--zoom", "100"], 2), (["--view", "dots", "--camera", "0,0"], 2), (["--time", "-1"], 2),
    (["--time", "0.0000001"], 2), (["--time", "nan"], 2), (["--zoom", "75"], 2), (["--screen", "0x5"], 2),
    (["--screen", "5000x5"], 2), (["--viewport", "5"], 2), (["--camera", "0.5,0"], 2), (["--animation", "grass"], 2),
    (["--animation", "grass/none"], 3), (["--layers", "2"], 3), (["--viewport", "5000x10", "--zoom", "400"], 3),
])
def test_render_refusals(render, tmp_path, args, status):
    assert render(*args)[0]["exitCode"] == status
    assert not (tmp_path / "Preview.png").exists()


def test_render_does_not_overwrite_project(sandbox, render, tmp_path):
    soil = sandbox.map / "ChipImages/soil/Elements/soil_0.png"
    before = soil.read_bytes()
    for output in (soil, sandbox.root / ".TileMapMaster/a.png", tmp_path / "a.json"):
        assert render(output=output)[0]["exitCode"] == 2
    assert soil.read_bytes() == before
    assert render(output=tmp_path / "none/a.png")[0]["exitCode"] == 4
    assert render(output=sandbox.root / "Preview.png")[0]["success"]


def test_speed():
    """384×216 px、8 レイヤーを 0.033 秒以内に描く。すべて半透明の最も重い条件で測る。"""
    random = np.random.default_rng(1)
    looks = [make_look(random.integers(1, 255, (8, 8, 4), np.uint8)) for _ in range(256)]
    layers = {n: make_layer(random.integers(1, 257, (256, 256))) for n in range(8)}
    renderer = Renderer(Scene(8, 0, layers, looks))
    times = []
    for _ in range(5):
        start = time.perf_counter()
        renderer.draw((384, 216), (3, 5))
        times.append(time.perf_counter() - start)
    print(f"render {min(times) * 1000:.1f}ms")
    assert min(times) < 0.033
