# TileMapMaster

レトロ風サイドビューアクション RPG などの 2D ゲームのマップを、人と AI が共同で作るツールです。マップチップの絵を描き、動きを付け、レイヤーに並べて、ゲームで読み込める画像と JSON に書き出します。

![見本のマップ](Samples/Ruins/Preview.png)

ゲームの中でマップを読み込んで表示するプログラムは含みません。使うゲームエンジンに合わせて、別に用意してください。

## 導入

必要なものは、Windows 11、Python 3.15 以上、インターネット接続です。

1. [Python](https://www.python.org/) を導入し、PATH に登録します。
2. このフォルダの `setup.bat` をダブルクリックします。このフォルダの中だけに、必要なライブラリを導入します。

Python を更新した場合と、フォルダを移した場合は、`setup.bat` をもう一度実行してください。

## 試す

1. `Samples` の中の `Ruins` フォルダを、別の場所へコピーします。
2. `tmm-gui.bat` をダブルクリックし、「リストに無い既存のプロジェクトフォルダを選ぶ」で、コピーの中の `Ruins.tmm.json` を選びます。
3. マップ `ruins_01` が開きます。<kbd>F3</kbd> のプレビューで、矢印キーを押すとスクロールします。

図のある[マニュアル](https://ds-public.github.io/TileMapMaster/Manual/)と[更新履歴](https://ds-public.github.io/TileMapMaster/ReleaseNote/)は、ブラウザで読めます。画面の「ヘルプ」からも開けます。最初から作る手順は、[はじめてのマップ](https://ds-public.github.io/TileMapMaster/Manual/tutorial.html)にあります。

## AI に作ってもらう

コマンドを実行できる AI に、次のように頼みます。画面を開いている場合は、編集中のデータを先に保存してください。AI の作業中は、画面の操作が止まります。

> 「（このフォルダの場所）\tmm.bat」を使って、プロジェクトフォルダ「（プロジェクトフォルダの場所）」に、地面と足場のあるマップを作ってください。最初に「（このフォルダの場所）\documents\14-AiGuide.md」を読み、`help` と `capabilities` を実行して、使い方を調べてください。変更する作業は `work begin` と `work end` で囲んでください。

## 開発する人へ

要件と開発の規則は [AGENTS.md](AGENTS.md)、仕様書の一覧は [documents/README.md](documents/README.md) にあります。

```powershell
.\setup.bat --dev
```

```powershell
.\.venv\Scripts\python.exe ai_temporary\tools\run_tests.py
```

コマンドだけを使う場合は `.\setup.bat --cli` で、画面用のライブラリを省けます。
