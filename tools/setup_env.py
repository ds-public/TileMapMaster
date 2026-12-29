"""専用の Python 環境（.venv）を作り、ライブラリを導入する。setup.bat から呼び出す。

標準ライブラリだけで動かす。繰り返し実行でき、不足と版の違いだけを直す。
"""

import argparse
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENT = ROOT/".venv"
PYTHON = ENVIRONMENT/"Scripts/python.exe"
MINIMUM = (3, 15)


def usable():
    """setup.bat を実行した Python と同じ版の環境だけを使い続ける。"""
    if not PYTHON.exists():
        return False
    code = f"import sys; sys.exit(sys.version_info[:2] != {sys.version_info[:2]})"
    try:
        return subprocess.run([PYTHON, "-I", "-c", code], capture_output=True).returncode == 0
    except OSError:
        return False


def main():
    parser = argparse.ArgumentParser(prog="setup.bat")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dev", action="store_true", help="試験用のライブラリも導入する")
    group.add_argument("--cli", action="store_true", help="画面用のライブラリを導入しない")
    args = parser.parse_args()
    # pip の表示と順番が入れ替わらないようにする
    sys.stdout.reconfigure(line_buffering=True)
    if sys.version_info < MINIMUM:
        print("エラー: Python 3.15 以上が必要です。")
        return 1
    try:
        if usable():
            print("既存の専用環境を使います。")
        else:
            # Python の更新や削除で、動かない環境や版が違う環境は作り直す
            print("専用環境（.venv）を作ります。")
            venv.create(ENVIRONMENT, clear=ENVIRONMENT.exists(), with_pip=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"エラー: 専用環境を作れませんでした: {exc}")
        return 1
    print("ライブラリを導入します。初回は数分かかる場合があります。")
    name = "ai_temporary/requirements-dev.txt" if args.dev else "requirements.txt" if args.cli else "requirements-gui.txt"
    # 利用者のフォルダにキャッシュを残さない
    if subprocess.run([PYTHON, "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "-r", name],
                      cwd=ROOT).returncode:
        print("エラー: ライブラリを導入できませんでした。")
        return 1
    print("準備が完了しました。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
