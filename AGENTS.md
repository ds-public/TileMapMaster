# TileMapMaster

レトロ風サイドビューアクション RPG などのゲーム向けに、マップチップの制作・アニメーション編集・レイヤー配置・プレビューを行うマップエディターを開発するプロジェクトです。

要件は [全体仕様書](documents/01-Specification.md) を入口とする詳細仕様書を参照してください。文書の一覧は [documents/README.md](documents/README.md) にあります。[仕様書草案](documents/15-SpecificationDraft.md) は元資料で、内容が食い違う場合は詳細仕様書を優先します。

- 使い方は [マニュアル](Manual/index.html) を参照してください。画面やコマンドの動作を変えたら、マニュアルの説明と画像も合わせて直します。
- ソフトウェアを更新したら、同じ作業の中で [リリースノート](ReleaseNote/index.html) も直します。最も新しい版の見出しのすぐ下に、日付（`yyyy/mm/dd`）と内容を加えます。時刻は書かず、同じ日付があれば、その一覧の先頭に加えます。
- 版は、人間から上げる指示があったときだけ変えます。`tile_map_master/__init__.py` の `VERSION` を変え、リリースノートのいちばん上に新しい版の見出しを加えます。
- マップを制作・編集する場合は、[AI 向けの制作手順](documents/14-AiGuide.md) に従い、制作データを直接書き換えずに CLI を使ってください。変更する作業は `work begin` と `work end` で囲みます。
- 開発では、変更後に `.venv\Scripts\python.exe ai_temporary\tools\run_tests.py` で全試験を実行してください。1 ファイルだけなら、環境変数 `QT_QPA_PLATFORM=offscreen` を設定して pytest を使います。性能に関わる変更では `ai_temporary\tools\benchmark.py` も実行します。

## フォルダ構成

SpriteMaster などのほかのツールと揃える。直下のフォルダ名は、利用者向けを大文字始まり（`Manual`、`ReleaseNote`、`Samples`）、開発用と内部用を小文字にする。

| 場所 | 用途 |
| --- | --- |
| `tmm.bat` | AI の操作用。`tmm.bat <コマンド>` で使う |
| `tmm-gui.bat` | 人間の操作用。引数がなければ、プロジェクトを選ぶ画面を開く |
| `setup.bat` | 仮想環境 `.venv/` の準備。試験には `--dev` を付ける |
| `tile_map_master/` | ソフトウェアの本体（Python パッケージ）。JSON Schema は `schema/` に置く |
| `Samples/` | 見本のプロジェクトと操作列 |
| `Manual/`、`ReleaseNote/` | 利用者向けの説明書と更新履歴（HTML）。画面の「ヘルプ」から開く |
| `documents/` | 仕様書。`{2 桁の番号}-{名前}.md` で格納し、[一覧](documents/README.md) に加える。`records/` は段階ごとの記録で、リンク以外は書き換えない |
| `tools/` | 環境の準備、Python が見つからないときの案内、AI の応答の終了時に画面の操作を戻す処理 |
| `ai_temporary/` | 削除してもソフトウェアの動作に影響しない開発用のもの。`tests/`、`tools/`、`requirements-dev.txt` は Git で管理し、片付けるときも消さない。それ以外は Git で管理せず、いつ消してもよいものだけを置く |

## 情報の保存先

- 原則として、ツールのフォルダの外に、ツールに関わる情報を残さない。レジストリ、利用者のフォルダ（`%APPDATA%`、`%LOCALAPPDATA%`、`%TEMP%` など）、ほかの OS の同様の場所も使わない。ツールのフォルダを消せば、すべて消えるようにする。利用者が場所を選んで作ったファイルは除く。
- すべてのプロジェクトに共通の個人用の設定と作業用のファイルは、ツールのフォルダ直下の `.system/` に置く。Git で管理しない。
- ファイルとフォルダを選ぶ画面は、Qt がレジストリに記録を残さないよう、`gui/qt_dialogs.py` の `FileDialog` を使う。
- 外に保存しなければ動かない機能が必要になったら、実装する前に人間に確認する。
