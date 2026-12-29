"""実装済みコマンドの定義。help と capabilities はこの一覧から作る。"""

import argparse
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sys
from typing import Callable

from .. import VERSION
from ..adapters import json_io, work
from ..adapters.project import Project, find_project
from ..application import deploying, importing, managing, previewing, queries, saving
from ..application.operations import OPERATIONS
from ..core.painting import DITHERINGS
from ..core.problem import Problem
from ..core.rendering import ZOOMS

COMMON = {
    "--json": "結果を JSON 1 個で標準出力へ書く",
    "--pretty": "JSON を整形する（--json と併用）",
    "--strict": "警告をエラーとして扱う",
}


@dataclass(frozen=True)
class Command:
    summary: str
    run: Callable
    usage: str = ""
    examples: tuple = ()
    # argparse の add_argument に渡す (名前, 設定) の組。
    arguments: tuple = ()


def numbers(count):
    """カンマ区切りの整数を count 個読む。"""
    def read(text):
        parts = text.split(",")
        if len(parts) != count:
            raise argparse.ArgumentTypeError(f"整数 {count} 個をカンマ区切りで指定してください: {text}")
        return [int(p) for p in parts]
    read.__name__ = "整数の組"
    return read


def size(text):
    """WxH の形式。"""
    parts = text.lower().split("x")
    if len(parts) != 2 or not all(p.isascii() and p.isdigit() and 1 <= int(p) <= 65536 for p in parts):
        raise argparse.ArgumentTypeError(f"幅x高さ の形式で、1 以上の整数を指定してください: {text}")
    return tuple(map(int, parts))


def screen_size(text):
    result = size(text)
    if max(result) > 4096:
        raise argparse.ArgumentTypeError(f"画面寸法は各辺 4096 以下にしてください: {text}")
    return result


def microseconds(text):
    """小数点以下 6 桁までの秒を、整数のマイクロ秒へ直す。"""
    try:
        value = Decimal(text) * 1_000_000
        if value.is_finite() and value >= 0 and value == value.to_integral_value():
            return int(value)
    except InvalidOperation:
        pass
    raise argparse.ArgumentTypeError(f"時刻は 0 以上、小数点以下 6 桁までの秒で指定してください: {text}")


def layer_numbers(text):
    """カンマ区切りのレイヤー番号。空文字はすべて非表示。"""
    return [int(p) for p in text.split(",")] if text else []


def option(name, help, **config):
    return name, dict(help=help, **config)


def switch(name, help):
    return name, dict(help=help, action="store_true")


PROJECT = option("--project", "プロジェクトのフォルダ", metavar="PATH")
MAP = ("target", dict(metavar="M"))
SIZE_MODES = ("multiple-of-8", "power-of-two")
# 操作の JSON で使う名前を、コマンドの引数の書き方に直したもの。
DITHERING = dict(zip(("none", "bayer-2x2", "bayer-4x4", "bayer-8x8", "floyd-steinberg"), DITHERINGS))
MESSAGE = option("--message", "保存履歴に付ける説明", default="", metavar="TEXT")
TO = option("--to", "新しいマップ ID", metavar="ID", required=True)
TOKEN = option("--id", "autosaves で表示される ID", metavar="ID", required=True)
CONFIRM = switch("--confirm", "確認が必要な影響を承認する")
EXPECT = option("--expect-revision", "照合値が一致する場合だけ変更する", metavar="HASH")
DRY_RUN = switch("--dry-run", "検証と結果の計算だけを行い、書き込まない")
DISPLAY_NAME = option("--display-name", "表示名", default="", metavar="TEXT")
MEMO = option("--memo", "プロジェクトの説明。1000 文字まで", metavar="TEXT")
ELEMENT = option("--element", "要素画像。CHIP/ELEMENT の形式", metavar="CHIP/ELEMENT")


def chosen(args, *names):
    """排他的な指定から、使われた 1 つの名前を返す。"""
    # レイヤー番号 0 を未指定とみなさないよう、同一性で比べる。
    used = [n for n in names if getattr(args, n) is not None and getattr(args, n) is not False]
    if len(used) != 1:
        raise Problem("INVALID_ARGUMENT", f"{'、'.join('--' + n for n in names)} のうち 1 つを指定してください。")
    return used[0]


def located(args):
    """対象のプロジェクトのフォルダ。AI の作業中なら、AI が動いていることを記録する。"""
    root = find_project(args.project)
    args.working = root if work.touch(root) else None
    return root


def project(args):
    return Project(located(args))


def reads(run):
    """保存済みデータを読むコマンド。読み終えるまで、他のプロセスによる保存の反映を待たせる。"""
    def wrapped(args, warnings):
        found = project(args)
        with saving.reading(found.root):
            return run(found, args, warnings)
    return wrapped


def version(args, warnings):
    return dict(version=VERSION, formatVersions={kind: 1 for kind in json_io.KINDS})


def capabilities(args, warnings):
    return dict(version=VERSION, commands=sorted(COMMANDS), operations=sorted(OPERATIONS))


def schema(args, warnings):
    if args.kind not in json_io.KINDS:
        raise Problem("INVALID_ARGUMENT", f"種別は {'、'.join(json_io.KINDS)} から選んでください。", value=args.kind)
    return dict(schema=json_io.schema(args.kind))


@reads
def get(found, args, warnings):
    kind = chosen(args, "layer", "attribute", "attributes", "chip", "chips", "palette", "palettes")
    if args.rect and kind != "layer":
        raise Problem("INVALID_ARGUMENT", "--rect は --layer と一緒に指定してください。")
    if args.animation is not None and kind != "chip":
        raise Problem("INVALID_ARGUMENT", "--animation は --chip と一緒に指定してください。")
    match kind:
        case "layer":
            return queries.get_layer(found, args.target, args.layer, args.rect)
        case "attribute" | "attributes":
            return queries.get_attributes(found, args.target, args.attribute)
        case "palette" | "palettes":
            return queries.get_palettes(found, args.target, args.palette)
    if args.animation is not None:
        return queries.get_animation(found, args.target, args.chip, args.animation)
    return queries.get_chips(found, args.target, args.chip)


@reads
def refs(found, args, warnings):
    kind = chosen(args, "attribute", "chip", "element", "palette")
    run = dict(attribute=queries.attribute_uses, chip=queries.chip_uses, element=queries.element_uses,
               palette=queries.palette_uses)[kind]
    return run(queries.opened(found, args.target), getattr(args, kind))


@reads
def validate(found, args, warnings):
    if args.all == (args.target is not None):
        raise Problem("INVALID_ARGUMENT", "マップ ID か --all のどちらか 1 つを指定してください。")
    names = found.maps(warnings.append) if args.all else [args.target]
    return queries.validate(found, names, warnings, args.all)


def create_project(args, warnings):
    return saving.create_project(args.target, args.chip_size, args.display_name, args.dry_run, args.memo or "")


def set_project(args, warnings):
    names = dict(displayName=args.display_name, memo=args.memo)
    values = {key: value for key, value in names.items() if value is not None}
    if not values:
        raise Problem("INVALID_ARGUMENT", "--display-name か --memo を指定してください。")
    return dict(committed=True, changed=True, project=saving.describe_project(project(args).root, values, owner="CLI"))


def create(args, warnings):
    if not (1 <= args.width <= 1024 and 1 <= args.height <= 1024):
        raise Problem("INVALID_ARGUMENT", "幅と高さは 1～1024 で指定してください。", value=[args.width, args.height])
    return saving.create_map(project(args), args.target, args.width, args.height, args.colors, args.display_name,
                             args.dry_run)


def read_input(name):
    """--input の内容。- は標準入力。"""
    try:
        return sys.stdin.buffer.read() if name == "-" else Path(name).read_bytes()
    except OSError as exc:
        raise Problem("READ_FAILED", f"{name} を読み込めません。{exc.strerror}") from exc


def apply(args, warnings):
    found = project(args)
    return saving.apply(found, args.target, read_input(args.input), warnings, message=args.message, **choices(args))


def choices(args):
    """変更コマンドに共通の指定。コマンドにないものは含めない。"""
    names = dict(dry_run="dry_run", confirm="confirm", strict="strict", expected="expect_revision")
    return {key: getattr(args, name) for key, name in names.items() if hasattr(args, name)}


def duplicate(args, warnings):
    return managing.duplicate(project(args), args.target, args.to, warnings, **choices(args))


def rename(args, warnings):
    return managing.move(project(args), args.target, args.to, warnings, **choices(args))


def delete(args, warnings):
    return managing.move(project(args), args.target, None, warnings, **choices(args))


def import_file(args, warnings):
    kind = chosen(args, "image", "palette_file")
    related = dict(image=("element", "mode", "align", "reduce_colors", "dithering"), palette_file=("palette",))
    others = [n for k, names in related.items() if k != kind for n in names if getattr(args, n) is not None]
    if others:
        raise Problem("INVALID_ARGUMENT", f"--{kind.replace('_', '-')} では {'、'.join('--' + n.replace('_', '-') for n in others)}"
                      " を指定できません。")
    need = related[kind][0]
    if getattr(args, need) is None:
        raise Problem("INVALID_ARGUMENT", f"--{need} を指定してください。")
    if args.reduce_colors is not None and not 1 <= args.reduce_colors <= 256:
        raise Problem("INVALID_ARGUMENT", "--reduce-colors は 1～256 で指定してください。", value=args.reduce_colors)
    if args.dithering is not None and args.reduce_colors is None:
        raise Problem("INVALID_ARGUMENT", "--dithering は --reduce-colors と一緒に指定してください。")
    if args.align is not None and args.mode not in ("pad", "crop"):
        raise Problem("INVALID_ARGUMENT", "--align は --mode pad か crop と一緒に指定してください。")
    found = project(args)
    if kind == "image":
        action = importing.import_image(read_input(args.image), args.element, args.mode or "error", args.align or "center",
                                        args.reduce_colors, DITHERING[args.dithering or "none"])
    else:
        action = importing.import_palette(read_input(args.palette_file), args.palette)
    return saving.change(found, args.target, action, warnings, "import", args.message, **choices(args))


@reads
def export_palette(found, args, warnings):
    return importing.export_palette(found, args.target, args.palette, args.output)


def undo(args, warnings):
    return managing.step(project(args), args.target, True, warnings, **choices(args))


def redo(args, warnings):
    return managing.step(project(args), args.target, False, warnings, **choices(args))


def recover(args, warnings):
    return managing.recover(project(args), args.target, args.id, warnings, message=args.message, **choices(args))


def discard_autosave(args, warnings):
    return managing.discard_autosave(project(args), args.target, args.id, args.dry_run)


# 省略されたかどうかを区別するため、既定値は描画側で補う。
VIEW_OPTIONS = ("screen", "viewport", "camera", "time", "zoom", "grid", "animation")


@reads
def render(found, args, warnings):
    given = {key: getattr(args, key) for key in VIEW_OPTIONS if getattr(args, key) is not None}
    if args.view == "dots" and given:
        raise Problem("INVALID_ARGUMENT", f"--view dots では {'、'.join('--' + k for k in given)} を指定できません。")
    if "grid" in given:
        given["grid"] = args.grid == "on"
    path = previewing.output_path(found, args.output)
    image, result = previewing.render(found, args.target, view=args.view, layers=args.layers,
                                      source=args.source, **given)
    if args.source != result["source"]:
        warnings.append(Problem("OUTPUT_NOT_FOUND", "出力データがないため、制作データを描画しました。"))
        if args.strict:
            return None
    previewing.write(path, image)
    return dict(output=str(path), width=image.shape[1], height=image.shape[0]) | result


def deploy(args, warnings):
    mode = dict(zip(SIZE_MODES, deploying.SIZE_MODES))[args.size_mode]
    return deploying.deploy(project(args), args.target, warnings, size_mode=mode, verify=args.verify,
                            dry_run=args.dry_run, confirm=args.confirm, strict=args.strict,
                            expected=args.expect_revision)


def declare_work(args, warnings):
    """画面に、AI の作業の開始と終了を伝える。"""
    if (args.action == "begin") != (args.text is not None):
        raise Problem("INVALID_ARGUMENT", "作業の内容は、work begin のときだけ、必ず指定してください。")
    root = located(args)
    if args.action == "begin":
        work.begin(root, args.text)
    ended = dict(ended=work.end(root)) if args.action == "end" else {}
    return work.status(root) | ended


def describe(name):
    command = COMMANDS[name]
    options = {key: config["help"] for key, config in command.arguments if key.startswith("--")} | COMMON
    return dict(usage=" ".join(filter(None, ["tmm.bat", name, command.usage, "[オプション]"])),
                summary=command.summary, options=options,
                examples=["tmm.bat " + text for text in command.examples])


def help_text(args, warnings):
    if args.topic is None:
        return dict(usage="tmm.bat <コマンド> [対象] [オプション]",
                    commands={name: COMMANDS[name].summary for name in sorted(COMMANDS)}, options=dict(COMMON))
    if args.topic not in COMMANDS:
        raise Problem("INVALID_ARGUMENT", f"{args.topic} というコマンドはありません。", value=args.topic)
    return describe(args.topic)


COMMANDS = {
    "version": Command("ツールと対応形式の版を表示する", version, examples=("version --json",)),
    "capabilities": Command("使用できるコマンドと一括操作の一覧を表示する", capabilities,
                            examples=("capabilities --json",)),
    "help": Command("使い方を表示する", help_text, "[コマンド]", ("help version",),
                    (("topic", dict(nargs="?")),)),
    "schema": Command("JSON Schema 本体を取得する", schema, "種別", ("schema TileMap --json --pretty",),
                      (("kind", {}),)),
    "work": Command("AI の作業の開始と終了を画面に伝え、その間の画面の操作を止める", declare_work, "begin TEXT | end | status",
                    ('work begin "足場を追加" --json', "work end --json", "work status --json"),
                    (("action", dict(choices=("begin", "end", "status"))), ("text", dict(nargs="?")), PROJECT)),
    "list": Command("マップの一覧を取得する", reads(lambda found, args, warnings: queries.list_maps(found, warnings)),
                    examples=("list --json",), arguments=(PROJECT,)),
    "info": Command("マップの概要と照合値を取得する", reads(lambda found, args, warnings: queries.info(found, args.target)),
                    "M", ("info forest_01 --json",), (MAP, PROJECT)),
    "get": Command("レイヤー、属性、チップ画像、アニメーション、パレットの定義を取得する", get, "M",
                   ("get forest_01 --layer 0 --rect 0,0,32,16 --json", "get forest_01 --attributes --json",
                    "get forest_01 --chip grass --animation wave --json"),
                   (MAP, PROJECT, option("--layer", "レイヤー番号", type=int, metavar="N"),
                    option("--rect", "取得する範囲", type=numbers(4), metavar="X,Y,W,H"),
                    option("--attribute", "属性 ID", metavar="ID"), switch("--attributes", "全属性"),
                    option("--chip", "チップ画像 ID", metavar="ID"), switch("--chips", "全チップ画像"),
                    option("--animation", "アニメーション ID（--chip と併用）", metavar="ID"),
                    option("--palette", "パレット ID", metavar="ID"), switch("--palettes", "全パレット"))),
    "refs": Command("参照元を調べる", refs, "M", ("refs forest_01 --attribute grass --json",),
                    (MAP, PROJECT, option("--attribute", "属性 ID", metavar="ID"),
                     option("--chip", "チップ画像 ID", metavar="ID"), ELEMENT,
                     option("--palette", "パレット ID", metavar="ID"))),
    "pixels": Command("要素画像の画素を色の表と番号で取得する",
                      reads(lambda found, args, warnings: queries.pixels(found, args.target, args.element)), "M",
                      ("pixels forest_01 --element grass/grass_0 --json",),
                      (MAP, PROJECT, (ELEMENT[0], ELEMENT[1] | dict(required=True)))),
    "colors": Command("使用色、画素数、代表色を取得する",
                      reads(lambda found, args, warnings: queries.colors(found, args.target, args.element)), "M",
                      ("colors forest_01 --element grass/grass_0 --json",), (MAP, PROJECT, ELEMENT)),
    "validate": Command("制作データを検証する", validate, "M", ("validate forest_01 --json", "validate --all --json"),
                        (("target", dict(metavar="M", nargs="?")), PROJECT,
                         switch("--all", "全マップを検証する"))),
    "create-project": Command("プロジェクトを作る", create_project, "PATH",
                              ("create-project MyGame --chip-size 16",),
                              (("target", dict(metavar="PATH")),
                               option("--chip-size", "チップ寸法", type=int, choices=(8, 16, 24, 32), required=True),
                               DISPLAY_NAME, MEMO, DRY_RUN)),
    "set-project": Command("プロジェクトの表示名と説明を変える", set_project, "",
                           ("set-project --display-name 森のゲーム --memo 体験版",),
                           (PROJECT, option("--display-name", "表示名", metavar="TEXT"), MEMO)),
    "create": Command("マップを作る", create, "M",
                      ("create forest_01 --width 128 --height 32 --colors 16 --json",),
                      (MAP, PROJECT, option("--width", "基準レイヤーの幅（セル数）", type=int, required=True),
                       option("--height", "基準レイヤーの高さ（セル数）", type=int, required=True),
                       option("--colors", "要素画像 1 枚の色数上限", type=int, choices=(4, 16, 64, 256), required=True),
                       DISPLAY_NAME, DRY_RUN)),
    "apply": Command("一括操作を適用する", apply, "M",
                     ("apply forest_01 --input Operations.json --json", "apply forest_01 --input - --dry-run --json"),
                     (MAP, PROJECT, option("--input", "操作列の JSON。- は標準入力", metavar="FILE", required=True),
                      DRY_RUN, CONFIRM, EXPECT, MESSAGE)),
    "duplicate": Command("マップを複製する", duplicate, "M", ("duplicate forest_01 --to forest_02 --json",),
                         (MAP, PROJECT, TO, DRY_RUN, EXPECT)),
    "rename": Command("マップ ID を変更する。保存履歴は破棄する", rename, "M", ("rename forest_01 --to forest_a --json",),
                      (MAP, PROJECT, TO, DRY_RUN, EXPECT)),
    "delete": Command("マップを削除する。元に戻せない", delete, "M", ("delete forest_02 --confirm --json",),
                      (MAP, PROJECT, DRY_RUN, CONFIRM, EXPECT)),
    "import": Command("PNG またはパレットを取り込む", import_file, "M",
                      ("import forest_01 --image Grass.png --element grass/grass_0 --json",
                       "import forest_01 --image Photo.png --element sky/sky_0 --mode resize --reduce-colors 16",
                       "import forest_01 --palette-file Forest.json --palette forest"),
                      (MAP, PROJECT, option("--image", "取り込む PNG。- は標準入力", metavar="FILE"), ELEMENT,
                       option("--mode", "寸法が違うときの変換方法。既定は error", choices=importing.MODES),
                       option("--align", "pad と crop の基準位置。左右-上下。既定は center", choices=importing.ALIGNS),
                       option("--reduce-colors", "減色後の色数の上限", type=int, metavar="N"),
                       option("--dithering", "減色のディザリング", choices=tuple(DITHERING)),
                       option("--palette-file", "取り込むパレットの JSON。- は標準入力", metavar="FILE"),
                       option("--palette", "パレット ID（--palette-file と併用）", metavar="ID"),
                       DRY_RUN, CONFIRM, EXPECT, MESSAGE)),
    "export-palette": Command("パレットを JSON に書き出す", export_palette, "M",
                              ("export-palette forest_01 --palette forest --output Forest.json",),
                              (MAP, PROJECT, option("--palette", "パレット ID", metavar="ID", required=True),
                               option("--output", "出力する JSON", metavar="FILE", required=True))),
    "history": Command("保存履歴を新しい順に表示する",
                       reads(lambda found, args, warnings: managing.list_history(found, args.target)), "M",
                       ("history forest_01 --json",), (MAP, PROJECT)),
    "undo": Command("保存履歴を 1 世代戻す", undo, "M", ("undo forest_01 --json",), (MAP, PROJECT, DRY_RUN, EXPECT)),
    "redo": Command("戻した保存を 1 世代やり直す", redo, "M", ("redo forest_01 --json",), (MAP, PROJECT, DRY_RUN, EXPECT)),
    "autosaves": Command("自動復旧用データの一覧を表示する",
                         reads(lambda found, args, warnings: managing.list_autosaves(found, warnings)),
                         examples=("autosaves --json",), arguments=(PROJECT,)),
    "recover": Command("自動復旧用データを正式保存する", recover, "M", ("recover forest_01 --id ID --json",),
                       (MAP, PROJECT, TOKEN, DRY_RUN, CONFIRM, EXPECT, MESSAGE)),
    "discard-autosave": Command("自動復旧用データを破棄する", discard_autosave, "M",
                                ("discard-autosave forest_01 --id ID --json",), (MAP, PROJECT, TOKEN, DRY_RUN)),
    "deploy": Command("ランタイム用データを出力する", deploy, "M",
                      ("deploy forest_01 --verify --json", "deploy forest_01 --size-mode power-of-two"),
                      (MAP, PROJECT, option("--size-mode", "アトラスの寸法の切り上げ方", choices=SIZE_MODES,
                                            default=SIZE_MODES[0]),
                       switch("--verify", "制作データと出力データの描画結果も比べる"), DRY_RUN, CONFIRM, EXPECT)),
    "render": Command("プレビュー画像を書き出す", render, "M",
                      ("render forest_01 --output Preview.png --camera 120,0 --time 1.5 --zoom 200",
                       "render forest_01 --output Dots.png --view dots"),
                      (MAP, PROJECT, option("--output", "出力する PNG", metavar="FILE", required=True),
                       option("--source", "入力元", choices=("authoring", "deployed"), default="authoring"),
                       option("--view", "通常表示または 1 ドット表示", choices=("normal", "dots"), default="normal"),
                       option("--screen", "ゲーム画面の寸法", type=screen_size, metavar="WxH"),
                       option("--viewport", "論理範囲の寸法", type=size, metavar="WxH"),
                       option("--camera", "カメラ座標", type=numbers(2), metavar="X,Y"),
                       option("--time", "時刻（秒）", type=microseconds, metavar="秒"),
                       option("--zoom", "表示倍率。百分率", type=int, choices=ZOOMS),
                       option("--grid", "グリッド", choices=("on", "off")),
                       option("--layers", "表示するレイヤー", type=layer_numbers, metavar="0,2"),
                       option("--animation", "試し再生するアニメーション", metavar="CHIP/ID"))),
}
