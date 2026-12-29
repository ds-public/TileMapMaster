"""試験用プロジェクト。正しいデータを 1 組作り、各試験で一部だけを書き換える。"""

import json
import os
from pathlib import Path

import numpy as np
import pytest

from tile_map_master.adapters import handover
from tile_map_master.adapters.png_io import encode

# 別プロセスの `-m tile_map_master` が、どの作業フォルダからでもこのツールを見つけられるようにする
os.environ["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])


@pytest.fixture(scope="session", autouse=True)
def isolated_session(tmp_path_factory):
    """試験の後始末で遅れて閉じる画面も、利用者の設定に書かないようにする。"""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TILEMAPMASTER_SYSTEM", str(tmp_path_factory.mktemp("session") / ".system"))
        yield


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """同じプロセスの画面は CLI の要求に気付けないので、待たずに失敗させる。"""
    monkeypatch.setattr(handover, "NOTICE", 0.1)


class Sandbox:
    """Maps/Demo を持つプロジェクト。パスは Demo からの相対で指定する。"""

    def __init__(self, root):
        self.root = Path(root)
        self.map = self.root / "Maps" / "Demo"
        self.age()
        self.put("Map.json", self.head("TileMap", displayName="見本", chipSize=8, maxColors=4,
                                       baseLayer=dict(number=0, width=6, height=4), layers=[0, 1]))
        self.put("GridMaps/Layer_0.json", self.layer(6, 4, [
            {"y": 2, "runs": [[0, 2, "soil"], [4, 1, "grass"]]}, {"y": 3, "runs": [[0, 6, "soil"]]}]))
        self.put("GridMaps/Layer_1.json", self.layer(3, 2, []))
        self.put("Attributes/soil.json", self.head("TileAttribute", index=1, chipImage="soil", collision=dict(
            shape="Rectangle", x=0, y=0, width=8, height=8)))
        self.put("Attributes/grass.json", self.head("TileAttribute", index=2, name="草", chipImage="grass",
                                                    strings=["ground", ""]))
        self.put("ChipImages/soil/soil.json", self.head("ChipImage", image=dict(element="soil_0")))
        self.image("soil/soil_0", "#FF804020")
        self.put("ChipImages/grass/grass.json", self.head(
            "ChipImage", image=dict(element="grass_0"), deployAnimation="wave"))
        self.image("grass/grass_0", "#FF00FF00")
        self.image("grass/grass_1", "#FF008000")
        self.put("ChipImages/grass/Animations/wave.json", self.head(
            "ChipAnimation", frameRate=10, durationFrames=20, tracks=dict(image=[
                dict(frame=10, value=dict(element="grass_1")), dict(frame=15, value=dict(chipImage="soil", element="soil_0"))])))
        self.put("ChipImages/grass/.TileMapMaster/Editor.json", self.head("ChipImageEditor", palette="forest"))
        self.put("ChipImages/Palettes/forest.json", self.head("TilePalette", maxColors=4, colors=[
            dict(name="透明", color="#00000000"), dict(name="葉", color="#00FF00")]))

    def age(self):
        """保存した日時を古くし、次の保存で必ず書き換わるようにする。"""
        self.put(f"../../{self.root.name}.tmm.json", self.head("TileMapProject", savedAt="2026-01-02T03:04:05Z", chipSize=8))

    @staticmethod
    def head(kind, **items):
        return dict(type=kind, formatVersion=1, **items)

    def layer(self, width, height, rows, **items):
        return self.head("TileMapLayer", width=width, height=height, rows=rows, **items)

    def put(self, file, data):
        path = self.map / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode())
        return path

    def read(self, file):
        return json.loads((self.map / file).read_bytes())

    def change(self, file, **items):
        """最上位の項目を書き換える。None は削除。"""
        data = {k: v for k, v in (self.read(file) | items).items() if v is not None}
        self.put(file, data)

    def image(self, name, color):
        chip, element = name.split("/")
        a, *rgb = bytes.fromhex(color[1:])
        self.put(f"ChipImages/{chip}/Elements/{element}.png", encode(np.full((8, 8, 4), [*rgb, a], np.uint8)))


@pytest.fixture(autouse=True)
def personal(tmp_path, monkeypatch):
    """利用者の個人設定を、読み書きしない。"""
    monkeypatch.setenv("TILEMAPMASTER_SYSTEM", str(tmp_path / "System"))


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.delenv("TILEMAPMASTER_PROJECT", raising=False)
    return Sandbox(tmp_path / "プロジェクト")
