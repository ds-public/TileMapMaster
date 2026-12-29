"""AI の応答が終わったときに、画面の操作を戻す。AI のアプリのフックから、end_work.bat を通して呼び出す。

使い方: end_work.py <AI の名前> <イベントの名前>
コピー元: SpriteMaster tools/end_work.py（9608e51）

- AI のアプリごとに違う環境変数と作業フォルダには頼らず、このファイルの場所からツールを探す。
- 対象は、AI が作業を始めたまま終えていない、すべてのプロジェクトとする。
- 標準出力には何も書かない。AI のアプリが、結果として読むことがある。
- 呼ばれた時刻と結果を .system/end_work.log に残す。動いていないことに気づけるようにする。
- 戻せなければ 1 を返す。2 は、AI の応答を続けさせる意味になるため使わない。
"""

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tile_map_master.adapters import work, working
from tile_map_master.core.problem import Problem

LOG = "end_work.log"
MAXIMUM_LINES = 50


def finish(root):
    """作業を終える。失敗した理由を返し、成功なら空とする。"""
    try:
        work.end(root)
    except (Problem, OSError) as error:
        return str(error) or type(error).__name__
    working.unmark(root)
    return ""


def record(folder, lines):
    """新しい記録だけを残す。記録できなくても、操作を戻す処理は続ける。"""
    path = folder / LOG
    try:
        folder.mkdir(parents=True, exist_ok=True)
        old = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else []
        path.write_text("\n".join([*old, *lines][-MAXIMUM_LINES:]) + "\n", encoding="utf-8", errors="replace")
    except OSError:
        pass


def main(arguments):
    head = f"{datetime.now().isoformat(' ', 'seconds')} {' '.join(arguments) or 'unknown'}"
    folder, failed = working.folder().parent, False
    roots = working.roots()
    for root in roots:
        error = " ".join(finish(root).split())
        failed = failed or bool(error)
        # 途中で打ち切られても分かるよう、終わったものから記録する
        record(folder, [f"{head} {root} {error or 'OK'}"])
        if error:
            print(f"{root}: {error}", file=sys.stderr)
    if not roots:
        record(folder, [f"{head} 作業中のプロジェクトなし"])
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
