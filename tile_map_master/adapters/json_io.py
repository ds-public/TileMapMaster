"""JSON の厳密な読み取りと Schema 検査。

コピー元: SpriteMaster sprite_master/adapters/json_io.py
コミット: f105b4b762642f1ff7da77ef20ec388ed25eb849
変更点: 実数を十進数のまま読み、全件の問題を日本語の診断で返す。
"""

from decimal import Decimal
from functools import cache
import json
from pathlib import Path

from jsonschema import Draft202012Validator, ValidationError, validators

from ..core import forms
from ..core.problem import Problem, Problems

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schema"
KINDS = ("ChipAnimation", "ChipImage", "ChipImageEditor", "CommandResult", "MapEditor", "Operations",
         "RuntimeAnimations", "RuntimeAttributes", "RuntimeChipImages", "RuntimeTileMap", "RuntimeTileMapLayer",
         "TileAttribute", "TileMap", "TileMapLayer", "TileMapProject", "TilePalette")


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        names = [key for key, _ in pairs]
        raise ValueError(f"プロパティが重複しています {next(n for n in names if names.count(n) > 1)}")
    return result


def _constant(token):
    raise ValueError(f"{token} は使えません")


def parse(raw):
    """UTF-8（BOM なし）だけを受け付ける。"""
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_float=Decimal, parse_constant=_constant)


def _decimals(validator, digits, value, schema):
    if isinstance(value, Decimal) and -value.normalize().as_tuple().exponent > digits:
        yield ValidationError(f"小数点以下は {digits} 桁までです")


Validator = validators.extend(Draft202012Validator, {"x-decimals": _decimals})


@cache
def schema(kind):
    definition = parse((SCHEMA_DIR / f"{kind}.schema.json").read_bytes())
    Validator.check_schema(definition)
    return definition


@cache
def _validator(kind):
    return Validator(schema(kind))


def canonical(kind, data):
    return forms.canonical(schema(kind), data)


def filled(kind, data):
    return forms.filled(schema(kind), data)


def _explain(error):
    """jsonschema の英語の説明を、利用者向けの日本語へ直す。"""
    expected = error.validator_value
    match error.validator:
        case "required":
            # 不足 1 項目ごとに 1 件の問題になる。項目名は説明文の引用符内にある。
            return f"必須項目 {error.message.split(chr(39))[1]} がありません"
        case "additionalProperties":
            extra = sorted(error.instance.keys() - error.schema["properties"].keys())
            return f"仕様にない項目です {', '.join(extra)}"
        case "type":
            names = expected if isinstance(expected, list) else [expected]
            return f"型は {' か '.join(names)} にしてください"
        case "const":
            return f"値は {expected} にしてください"
        case "enum":
            return f"値は {', '.join(map(str, expected))} から選んでください"
        case "minimum":
            return f"値は {expected} 以上にしてください"
        case "maximum":
            return f"値は {expected} 以下にしてください"
        case "minItems" | "minLength":
            return f"{expected} 以上の長さが必要です"
        case "maxItems" | "maxLength":
            return f"長さは {expected} 以下にしてください"
        case "pattern":
            return "書式が正しくありません"
    return error.message


# 0.1.0 までは、マップチップ、レイヤー、パレットの名前の項目が displayName だった。値は、項目を持つ配列の名前。None は最上位。
RENAMED = dict(TileAttribute=None, ChipImage=None, ChipAnimation=None, TileMapLayer=None, TilePalette=None,
               RuntimeAttributes="attributes", RuntimeChipImages="chipImages", RuntimeAnimations="animations")


def modern(kind, data):
    """以前の形式の displayName を name に読み替える。"""
    if kind in RENAMED:
        key = RENAMED[kind]
        items = [data] if key is None else data.get(key)
        for item in items if isinstance(items, list) else ():
            if isinstance(item, dict) and "displayName" in item and "name" not in item:
                item["name"] = item.pop("displayName")
    return data


def load(raw, kind, report):
    """解析と Schema 検査に通った内容を返す。問題があれば report に渡して None を返す。"""
    try:
        data = parse(raw)
    except (ValueError, RecursionError) as exc:
        report(Problem("INVALID_JSON", f"JSON を読み取れません。{exc}"))
        return None
    if not isinstance(data, dict) or data.get("type") != kind:
        report(Problem("INVALID_VALUE", f"type が {kind} ではありません。"))
        return None
    version = data.get("formatVersion")
    if type(version) is int and version != 1:
        report(Problem("UNSUPPORTED_VERSION", f"formatVersion {version} には対応していません。", value=version))
        return None
    modern(kind, data)
    # 区間は件数が多いため、専用の処理に任せる。
    subject = dict(data, rows=[]) if isinstance(data.get("rows"), list) else data
    return data if check(_validator(kind), subject, report) else None


def checked(kind, data):
    """プログラム内で組み立てた内容を検査し、正式書式に揃えて返す。"""
    problems = []
    if not check(_validator(kind), data, problems.append):
        raise Problems(problems)
    return canonical(kind, data)


def check(validator, data, report):
    """問題を report に渡し、なければ True を返す。"""
    errors = sorted(validator.iter_errors(data), key=lambda e: [str(p) for p in e.absolute_path])
    for error in errors:
        path = "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in error.absolute_path).lstrip(".")
        report(Problem("INVALID_VALUE", f"{path + ': ' if path else ''}{_explain(error)}。", value=dict(path=path)))
    return not errors
