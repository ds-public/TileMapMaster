"""CLI の入口。tmm.bat から `-m tile_map_master` で呼び出す。"""

from .bootstrap import main

if __name__ == "__main__":
    raise SystemExit(main())
