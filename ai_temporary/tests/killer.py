"""指定した回数目のファイル変更の直前で、自分自身を強制終了して CLI を実行する。

使い方: killer.py 回数 CLI の引数...
回数が 0 なら最後まで実行し、数えた回数を標準エラーの最終行に書く。
"""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tile_map_master.cli import run

limit = int(sys.argv[1])
count = 0


def hook(event, args):
    global count
    if event == "open":
        path, _, flags = args
        if not isinstance(path, str) or not flags & (os.O_WRONLY | os.O_RDWR):
            return
    elif event in ("os.rename", "os.remove", "os.mkdir", "os.rmdir"):
        path = str(args[0])
    else:
        return
    if "Transactions" in path or "Maps" in path or "Session.json" in path or "History" in path:
        count += 1
        if count == limit:
            os._exit(99)


sys.addaudithook(hook)
status = run(sys.argv[2:])
print(count, file=sys.stderr)
sys.exit(status)
