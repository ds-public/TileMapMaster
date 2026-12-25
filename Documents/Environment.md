# 動作環境と内部構成

## 1. 対応環境

| 項目 | 内容 |
| --- | --- |
| OS | Windows 11 x64 |
| Python | CPython 3.15 以上。開発と試験は 3.15 で行う |
| 共通の依存 | NumPy 2.5.5、Pillow 13.0.0、jsonschema 4.26.0 |
| GUI の依存 | PySide6 6.12.1 |
| 開発の依存 | pytest 9.2.0、pytest-qt 4.5.0 |

Python と依存パッケージの版は、流用元の SpriteMaster に合わせます。間接的な依存も含めて版を固定し、`requirements.txt`（CLI と共通処理）、`requirements-gui.txt`、`requirements-dev.txt` に分けます。CLI だけを使う場合、PySide6 は不要です。

導入手順は次のとおりです。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-gui.txt
```

## 2. 起動

| ファイル | 用途 |
| --- | --- |
| `tilemapmaster.cmd` | CLI の起動ラッパー |
| `tilemapmaster_gui.cmd` | GUI の起動ラッパー |
| `TileMapMaster.bat` | エクスプローラーから GUI を開くためのバッチファイル |
| `tilemapmaster.py`、`tilemapmaster_gui.py` | Python の起動入口 |

`TileMapMaster.bat` は、`.venv` があればその Python を使い、コンソールを残さずに GUI を開きます。`.venv` がなければ `tilemapmaster_gui.cmd` を呼び出します。起動できない場合は、理由を表示したまま待ちます。

起動ラッパー（`.cmd`）は PATH 上の `python` を呼び出します。実行できない場合は次のように動作します。

1. `py` ランチャー、レジストリ、標準のインストール先から Python を探す。
2. 見つかれば、最も新しいものの場所と、そのフォルダを PATH に追加する手順を標準エラーに表示する。
3. 見つからなければ、Python が必要であることを表示する。
4. 終了コード 9009 で終わる。

見つけた Python へ自動で切り替えたり、PATH を自動で変更したりはしません。Python の版が古い場合と依存パッケージが足りない場合は、必要な版または導入コマンドを表示します。

## 3. 内部構成

```text
TileMapMaster/
├─ tilemapmaster.py / tilemapmaster_gui.py / *.cmd
├─ tile_map_master/
│  ├─ bootstrap.py      各層を組み合わせる
│  ├─ core/             編集、アニメーション評価、描画、アトラス配置
│  ├─ application/      編集セッション、履歴、保存計画、デプロイ
│  ├─ adapters/         JSON、PNG、ロック、復旧記録
│  ├─ cli/              引数、応答、終了コード
│  └─ gui/              PySide6 の画面
├─ Schemas/             JSON Schema
├─ Tools/               起動ラッパーの補助、性能の計測
├─ Samples/             見本のプロジェクトと操作列
├─ Tests/
└─ Documents/
```

- `core` はファイル、GUI、コマンド引数に依存しません。
- `gui` と `cli` は `application` を呼び出し、互いを参照しません。
- 描画は NumPy で行い、GUI と CLI で同じ処理を使います。

## 4. SpriteMaster からの流用

必要な部品を TileMapMaster にコピーし、改変して使います。実行時に SpriteMaster は必要ありません。

### 4.1 参照する版

| 項目 | 内容 |
| --- | --- |
| 調査した版 | コミット `875268493a80a287ec71e2d7bbd7aa740d25ce35` |
| コピー元とする版 | コミット `f105b4b762642f1ff7da77ef20ec388ed25eb849`（`master`）。色表記を `#AARRGGBB` に変更し、アトラス配置を改善したもの |

コピーした各ファイルの先頭には、コピー元のパスとコミット ID を書きます。SpriteMaster 側のその後の修正は、必要なものだけを手作業で取り込み、ID を更新します。

### 4.2 部品ごとの方針

パスは SpriteMaster の `sprite_master/` からの相対です。

| 機能 | コピー元 | 方針 |
| --- | --- | --- |
| 画素の描画、塗りつぶし | `core/painting.py` | 画素の計算を流用する。操作の受け渡しはチップ画像用に書き直す |
| 色の文字列の変換 | `core/colors.py` | 読み取りと書き出しを流用する。旧形式の変換は含めない |
| パレット、減色 | `core/palettes.py`、`core/images.py` | 計算を流用する。保存先をマップ単位に変える |
| 編集中の履歴 | `application/history.py` | 差分と容量管理の考え方を流用し、セル配列に対応させる |
| PNG と JSON の入出力 | `adapters/png_io.py`、`adapters/json_io.py` | 寸法の制約以外はほぼそのまま使う |
| ロック | `adapters/locking.py` | Windows のバイト範囲ロックを流用する。編集権を取得する時期は TileMapMaster の仕様に従う |
| 復旧記録 | `adapters/transactions.py` | 手順を流用し、保存履歴への登録を加える |
| 自動復旧 | `adapters/generations.py` | 世代管理の考え方を流用する。1 世代を 1 個の ZIP にまとめる |
| 描画キャンバス（画像モード） | `gui/canvas.py` | 操作方法を合わせて新しく作る。編集は CLI と同じ操作列で行い、タイル表示を加える |
| パレットの画面 | `gui/palette.py` | 操作の構成を合わせて新しく作る |
| タイムラインの画面 | `gui/timeline.py` | 操作方法を合わせて新しく作る。要素の階層、補間、イベントを除く |
| 起動ラッパー | `spritemaster.cmd` | Python の検出処理を流用する |

アトラスの配置は、同寸法の画像だけを扱うため、`core/atlas.py` を使わずに [Deployment.md](Deployment.md) 第 4 章の格子配置を新しく実装します。外周の複製と寸法の切り上げは同じ規則にします。描画処理 `core/rendering.py` は、親子関係と補間を前提としているため流用しません。

### 4.3 素材の取り込み

初版で対応するのは、PNG とパレット JSON の取り込みです。パレットは `Palette` 版 2 と、TileMapMaster の `TilePalette` を受け付けます。複合スプライト、アニメーション、パーティクルの取り込みには対応しません。

## 5. 性能目標

1024×1024 セルのレイヤーを使った目標と、M9 での実測値です。計測には開発用 PC の Python 3.15 を使い、最も速い回の値を載せています。

| 処理 | 目標 | 実測 |
| --- | --- | --- |
| 全セルで属性が変わるレイヤー 1 枚（約 16 MB）の読み込み（解析、検査、展開） | 1 秒以内 | 0.43 秒 |
| 上記 1 枚の保存（JSON 生成、外部変更の確認、復旧記録を含む） | 1 秒以内 | 0.45 秒 |
| 平均 4 セルで属性が変わるレイヤー 1 枚（約 4 MB）の読み込み | 0.3 秒以内 | 0.10 秒 |
| 全体が同じ属性のレイヤーの塗りつぶし | 0.2 秒以内 | 0.01 秒 |
| 空セル 70%、ばらばらな配置での塗りつぶし | 2 秒以内 | 0.09 秒 |
| 384×216 px、8 レイヤーの描画 | 0.033 秒以内（毎秒 30 コマ） | 0.004 秒 |
| 1536×864 px の論理範囲、8 レイヤーの描画 | 0.1 秒以内 | 0.030 秒 |
| 全セルで属性が変わるレイヤー 8 枚の読み込み | 8 秒以内 | 3.4 秒 |

- 同じ PC でも、電源や温度の状態によって 2 倍程度遅くなることがあります。遅い状態でも、レイヤー 1 枚の保存は 0.9 秒、8 枚の読み込みは 6.8 秒で、目標に収まりました。
- `python Tools/benchmark.py` で測り直せます。自動試験では、誤判定を避けるため目標の 2 倍を超えた場合に失敗とします。
- 描画は、チップの展開結果とレイヤー画像のキャッシュ、空の領域の省略、100% を超える倍率での論理画素の使い回しで速くしています。描画結果は単純な計算と一致します。

## 6. 試験

- 各仕様書の規則を単体試験で確かめます。特に、座標の丸め、キーの評価、色数、代表色、アトラスの列数は、境界値を固定の期待値と比べます。
- [Specification.md](Specification.md) 第 8 章の受け入れ条件を結合試験にします。
- 保存とデプロイの各段階でプロセスを強制終了し、復旧できることを確かめます。
- 同じ操作を GUI と CLI で行い、保存内容と描画結果を比べます。
- 正解画像は、内容を人が確認してから採用し、試験の結果で自動更新しません。
