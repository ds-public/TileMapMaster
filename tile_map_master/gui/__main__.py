"""画面の入口。tmm-gui.bat から `-m tile_map_master.gui` で呼び出す。"""

from ..bootstrap import gui_main

if __name__ == "__main__":
    raise SystemExit(gui_main())
