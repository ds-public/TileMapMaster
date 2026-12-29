"""引数の解釈、共通の応答、終了コード。"""

import argparse
import json
import sys
import traceback

from ..adapters import handover, work
from ..core.problem import EXIT_CODES, Problem, Problems
from .commands import COMMANDS, COMMON


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Problem("INVALID_ARGUMENT", f"引数が正しくありません。{message}")


def parse(argv):
    """コマンド名と解釈済みの引数を返す。"""
    words = list(argv)
    if not words or words[0].startswith("-"):
        # コマンドを省略したとき、使い方の表示以外は誤りとする。
        if any(w not in ("--help", "-h", *COMMON) for w in words):
            raise Problem("INVALID_ARGUMENT", "最初にコマンドを指定してください。")
        words = ["help", *(w for w in words if w in COMMON)]
    name = words.pop(0)
    if name not in COMMANDS:
        raise Problem("INVALID_ARGUMENT", f"{name} というコマンドはありません。", value=name)
    if "--help" in words or "-h" in words:
        words = [name, *(w for w in words if w in COMMON)]
        name = "help"
    parser = Parser(prog=f"tmm.bat {name}", add_help=False, allow_abbrev=False)
    for key in COMMON:
        parser.add_argument(key, action="store_true")
    for key, config in COMMANDS[name].arguments:
        parser.add_argument(key, **config)
    args = parser.parse_args(words)
    if args.pretty and not args.json:
        raise Problem("INVALID_ARGUMENT", "--pretty は --json と一緒に指定してください。")
    return name, args


def execute(argv):
    """応答オブジェクトを作る。例外は外へ出さない。"""
    command = argv[0] if argv and argv[0] in COMMANDS else None
    args = target = data = None
    warnings = []
    errors = []
    try:
        command, args = parse(argv)
        target = getattr(args, "target", None)
        handover.command = " ".join(filter(None, (command, target)))
        data = COMMANDS[command].run(args, warnings)
        if args.strict and warnings:
            raise Problem("STRICT_WARNING", "警告があるため中止しました。")
    except Problems as exc:
        data = exc.data
        errors += [item.diagnostic() for item in exc.items]
    except Problem as exc:
        errors.append(exc.diagnostic())
    except KeyboardInterrupt:
        errors.append(Problem("CANCELLED", "中止しました。").diagnostic())
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        errors.append(Problem("INTERNAL_ERROR", f"内部エラーです。{type(exc).__name__}: {exc}").diagnostic())
    finally:
        handover.command = None
        if getattr(args, "working", None):
            # 時間のかかる処理の終わりも、AI が動いている記録に含める。
            work.touch(args.working, revive=True)
    return response(command, target, data, [item.diagnostic() for item in warnings], errors)


def response(command, target, data, warnings, errors):
    status = EXIT_CODES[errors[0]["code"]] if errors else 0
    return dict(type="CommandResult", formatVersion=1, success=not errors, exitCode=status,
                command=command, target=target, data=data, warnings=warnings, errors=errors)


def lines(value, indent=""):
    """通常表示用に、応答の data を字下げした文字列へ直す。"""
    items = value.items() if isinstance(value, dict) else ((None, v) for v in value)
    for key, item in items:
        head = indent + (f"{key}: " if key is not None else "- ")
        if isinstance(item, (dict, list, tuple)):
            yield head.rstrip() if item else head + "なし"
            yield from lines(item, indent + "  ")
        else:
            yield head + str(item)


def emit(result, as_json, pretty):
    if as_json:
        style = dict(indent="\t") if pretty else dict(separators=(",", ":"))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, default=float, **style))
        return
    if result["data"] is not None:
        print("\n".join(lines(result["data"])))
    for label, key in (("警告", "warnings"), ("エラー", "errors")):
        for item in result[key]:
            place = " ".join(str(item[k]) for k in ("map", "file", "cell") if k in item)
            print(f"{label} {item['code']}: {place + ' ' if place else ''}{item['message']}", file=sys.stderr)


def run(argv):
    # 起動元の文字コードや改行の設定によらず、UTF-8 と LF に揃える。
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    result = execute(argv)
    emit(result, "--json" in argv, "--pretty" in argv)
    return result["exitCode"]
