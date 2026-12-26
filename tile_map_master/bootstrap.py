"""起動環境の検査と、CLI・GUI の組み立て。

古い Python でも案内を表示できるよう、このファイルでは新しい構文を使わない。
"""

import json
import sys
from importlib.util import find_spec

MINIMUM = (3, 15)
SHARED = ("numpy", "PIL", "jsonschema")


def obstacle(modules, requirements):
    """起動できない理由を返す。問題がなければ None。"""
    if sys.version_info[:2] < MINIMUM:
        return "Python {}.{} 以上が必要です。現在は {}.{} です。{}".format(
            *(MINIMUM + tuple(sys.version_info[:2]) + (sys.executable,)))
    missing = [name for name in modules if find_spec(name) is None]
    if missing:
        return "依存パッケージが足りません（{}）。次を実行してください。 python -m pip install -r {}".format(
            ", ".join(missing), requirements)
    return None


def main():
    reason = obstacle(SHARED, "requirements.txt")
    if reason:
        sys.stderr.write(reason + "\n")
        if "--json" in sys.argv:
            # 文字コードの設定に左右されないよう、ここだけは ASCII で書く。
            print(json.dumps(dict(type="CommandResult", formatVersion=1, success=False, exitCode=1, command=None,
                                  target=None, data=None, warnings=[],
                                  errors=[dict(code="MISSING_DEPENDENCY", message=reason)])))
        return 1
    from .cli import run
    return run(sys.argv[1:])


def gui_main():
    reason = obstacle(SHARED + ("PySide6",), "requirements-gui.txt")
    if reason:
        sys.stderr.write(reason + "\n")
        return 1
    if "--check" in sys.argv:
        # コンソールのない pythonw で起動する前に、起動できるかどうかだけを確かめる。
        return 0
    from PySide6.QtWidgets import QApplication
    from .gui import start
    from .gui.window import Window
    app = QApplication(sys.argv)
    window = Window()
    sys.excepthook = window.unexpected
    if not start.begin(window, *sys.argv[1:2]):
        return 0
    return app.exec()
