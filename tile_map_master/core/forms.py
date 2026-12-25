"""Schema に沿った正式書式への変換と書き出し。

Schema の独自項目は次のとおり。
- format が argb の文字列は、色の正式表記へ揃える。
- x-decimals は小数点以下の最大桁数。
- default と同じ値は保存時に省く。x-keep があれば常に書き出す。
"""

from decimal import Decimal
import json

from .colors import canonical as canonical_color


def canonical(schema, data):
    """検査済みの値を、項目順・色・省略規則を揃えた複製にする。"""
    return _walk(schema, data, False)


def filled(schema, data):
    """省略された項目に既定値を補った複製を返す。"""
    return _walk(schema, data, True)


def _walk(schema, value, fill):
    if schema.get("format") == "argb":
        return canonical_color(value)
    if isinstance(value, dict) and "properties" in schema:
        result = {}
        for key, part in schema["properties"].items():
            keep = fill or part.get("x-keep", False)
            if key not in value and not (keep and "default" in part):
                continue
            item = _walk(part, value.get(key, part.get("default")), fill)
            if keep or "default" not in part or item != part["default"]:
                result[key] = item
        return result
    if isinstance(value, list) and "items" in schema:
        return [_walk(schema["items"], item, fill) for item in value]
    return value


def encode(data):
    """タブ字下げ、LF、末尾改行の UTF-8。まとまりの小さい値は 1 行に収める。"""
    return (_write(data, "", True) + "\n").encode()


def _depth(value):
    """入れ子になったオブジェクトの深さ。"""
    if isinstance(value, dict):
        return 1 + max(map(_depth, value.values()), default=0)
    if isinstance(value, list):
        return max((_depth(v) for v in value if isinstance(v, (dict, list))), default=0)
    return 0


def _write(value, indent, top=False):
    if isinstance(value, Decimal):
        # 指数表記と余分な 0 を避ける。
        return format(value.normalize(), "f") if value else "0"
    if not isinstance(value, (dict, list)) or not value:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    inner = indent + "\t"
    if isinstance(value, dict):
        inline = not top and (_depth(value) == 1 or "frame" in value)
        parts = [f"{json.dumps(k, ensure_ascii=False)}: {_write(v, inner)}" for k, v in value.items()]
        if inline:
            return "{ " + ", ".join(parts) + " }"
        return "{\n" + ",\n".join(inner + p for p in parts) + f"\n{indent}}}"
    if not _depth(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    return "[\n" + ",\n".join(inner + _write(v, inner) for v in value) + f"\n{indent}]"
