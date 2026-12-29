# TileMapMaster 仕様書

全体像は 01 から読む。

| 文書 | 内容 |
| --- | --- |
| [01 全体仕様書](01-Specification.md) | 目的、用語、制約、座標系、色の表記、受け入れ条件 |
| [02 制作データの形式](02-ProjectDataFormat.md) | 制作データのフォルダ構成、JSON 形式、ID と参照 |
| [03 CLI 仕様](03-CliSpecification.md) | コマンド、一括操作、応答、終了コード |
| [04 GUI 仕様](04-GuiSpecification.md) | 画面構成、操作、確認と警告 |
| [05 マップの編集](05-MapEditing.md) | セルとレイヤーの編集、基準レイヤー、Undo/Redo |
| [06 チップ画像の編集](06-ChipImageEditing.md) | ドット編集、取り込み、減色、パレット、代表色 |
| [07 チップのアニメーション](07-ChipAnimation.md) | 初期姿勢、キー、時刻の評価、デプロイ対象の選択 |
| [08 プレビューと描画](08-PreviewRendering.md) | カメラ、多重スクロール、合成、1 ドット表示 |
| [09 デプロイ](09-Deployment.md) | ランタイム用データの生成と出力形式 |
| [10 保存と復旧](10-ProjectPersistence.md) | ロック、保存、外部変更、復旧、保存履歴 |
| [11 動作環境と内部構成](11-Environment.md) | 動作環境、内部構成、SpriteMaster の流用、性能目標 |
| [12 実装計画](12-ImplementationPlan.md) | 実装の順序、段階ごとの完了条件、リスク |
| [13 利用ガイド](13-UserGuide.md) | マニュアルへの案内 |
| [14 AI 向けの制作手順](14-AiGuide.md) | AI が CLI で制作するための手順 |
| [15 仕様書草案](15-SpecificationDraft.md) | 詳細仕様書の元資料。内容が食い違う場合は詳細仕様書を優先する |

JSON Schema は、実行時に読み込むため、本体の [tile_map_master/schema](../tile_map_master/schema/) に置く。

## 開発の記録

`records/` には、実装の段階ごとの記録（`M0.md`～`M9.md`）を残す。当時の記録のため、コマンドやフォルダの名前は現在と異なる場合がある。リンク以外は書き換えない。
