# TileMapMaster

レトロ風サイドビューアクション RPG などのゲーム向けに、マップチップの制作・アニメーション編集・レイヤー配置・プレビューを行うマップエディターを開発するプロジェクトです。

仕様書群はリポジトリ直下の `/Documents` に格納します。要件は [全体仕様書](Documents/Specification.md) を入口とする詳細仕様書を参照してください。[仕様書草案](Documents/SpecificationDraft.md) は元資料で、内容が食い違う場合は詳細仕様書を優先します。

- 使い方は [利用ガイド](Documents/UserGuide.md) を参照してください。
- マップを制作・編集する場合は、[AI 向けの制作手順](Documents/AiGuide.md) に従い、制作データを直接書き換えずに CLI を使ってください。
- 開発では、変更後に `.venv` の Python で `python -m pytest` を実行してください。性能に関わる変更では `python Tools/benchmark.py` も実行します。
