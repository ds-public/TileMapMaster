"""プレビュー画像の書き出し。"""

from pathlib import Path

from ..adapters import png_io, runtime
from ..adapters.files import replace
from ..core.problem import Problem
from ..core.rendering import Renderer, scene_from_map
from . import queries

LIMIT = 16384


def output_path(project, name, suffix=".png"):
    """書き出し先を確かめる。プロジェクトの管理するデータには書かない。"""
    path = Path(name).resolve()
    if path.suffix.lower() != suffix:
        raise Problem("INVALID_ARGUMENT", f"--output には {suffix} のファイルを指定してください。", value=str(name))
    if path.is_relative_to((project.root / "Maps").resolve()) \
            or path.is_relative_to((project.root / ".TileMapMaster").resolve()):
        raise Problem("INVALID_ARGUMENT", "制作データや出力データのフォルダには書き出せません。", value=str(name))
    return path


def render(project, name, *, view="normal", viewport=None, screen=None, camera=(0, 0), time=0, zoom=100, grid=False,
           layers=None, animation=None, source="authoring"):
    """画像と、描画条件の一覧を返す。出力フォルダがなければ制作データを使い、結果の source で示す。"""
    if source == "deployed":
        if animation is not None:
            raise Problem("INVALID_ARGUMENT", "--animation は制作データだけで使えます。")
        files = runtime.files(project.folder(name), name)
        if files is None:
            source = "authoring"
    if source == "deployed":
        scene = runtime.load(files, f"Output/{name}/")
    else:
        data = queries.opened(project, name)
        trial = None
        if animation is not None:
            trial = chip, item = queries.split_pair(animation, "CHIP/ID")
            queries.pick(queries.pick(data.chips, "chipImage", "チップ画像", chip).animations, "animation",
                         "アニメーション", item)
        scene = scene_from_map(data, trial)
    for number in layers or ():
        queries.pick(scene.layers, "layer", "レイヤー", number)
    shown = sorted(scene.layers) if layers is None else sorted(set(layers))
    result = dict(source=source, view=view, layers=shown)
    if view == "dots":
        return Renderer(scene).dots(shown), result
    if screen is None:
        size = queries.screen(project.editor(name))
        screen = size["width"], size["height"]
    viewport = viewport or screen
    sides = [side * zoom // 100 if zoom >= 100 else -(-side * zoom // 100) for side in viewport]
    if max(sides) > LIMIT:
        raise Problem("OUT_OF_RANGE", f"出力画像 {sides[0]}×{sides[1]} が、各辺の上限 {LIMIT} px を超えています。",
                      value=sides)
    image = Renderer(scene).draw(viewport, camera, time, zoom, shown, grid)
    return image, result | dict(screen=list(screen), viewport=list(viewport), camera=list(camera),
                                timeMicroseconds=time, zoom=zoom, grid=grid, animation=animation)


def write(path, image):
    try:
        replace(path, png_io.encode(image))
    except OSError as exc:
        raise Problem("WRITE_FAILED", f"{path} を書き込めません。{exc.strerror}") from exc
