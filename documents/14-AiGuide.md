# AI 向けの制作手順

AI がコマンドだけでマップを作り、直し、確かめるための手順です。人がコマンドを使う場合にも役立ちます。コマンドと操作の一覧は [03-CliSpecification.md](03-CliSpecification.md) にあります。

## 1. 原則

- 制作データの JSON と PNG を直接書き換えない。`apply` と `import` を使うと、検証、ロック、保存履歴が働く。
- 結果は `--json` で受け取り、`success` と `exitCode` を確かめる。失敗したら、`errors` の `code`、`operation`、`file`、`cell` を手がかりに直す。
- 大きな変更の前に `--dry-run` で検証する。失敗した `apply` は何も書き込まないので、直して全体をやり直せばよい。
- `--confirm` は、`--dry-run` の警告で影響を確かめてから付ける。理由が分からないまま付けない。
- 見た目は、`render` で PNG にして必ず目で確かめる。
- 変更の意図を `--message` で残す。戻すときは `undo` を使う。
- 変更する作業は、全体を `work begin` と `work end` で囲む。その間、利用者の画面の操作を止める。

```powershell
.\tmm.bat work begin "足場を追加" --json
.\tmm.bat work end --json
```

- 画面に未保存の変更があれば、`work begin` は利用者が扱いを選ぶまで最長 90 秒待つ。終了コード 5 なら、`message` の理由を利用者に伝え、確かめてからやり直す。
- 失敗して作業をやめるとき、利用者に質問して返答を待つときも、必ず `work end` を実行する。
- 5 分以上コマンドを実行しないと、作業は中断したとみなされる。待ち時間が長い場合は、途中で `work status` を実行する。
- 作業中に `SESSION_LOCKED` で断られたら、利用者が強制解除した可能性がある。確かめてから `work begin` をやり直す。

## 2. 手順

以下では、プロジェクトの場所を環境変数で指定します。`--project` で毎回指定してもかまいません。

```powershell
$env:TILEMAPMASTER_PROJECT = "D:\Game\First"
```

### 2.1 作る

```powershell
.\tmm.bat create-project D:\Game\First --chip-size 8 --display-name First
.\tmm.bat create first_map --width 48 --height 27 --colors 16 --display-name はじめてのマップ
.\tmm.bat apply first_map --input Samples\Tutorial\Operations.json --message 最初の版 --json
```

[見本の操作列](../Samples/Tutorial/Operations.json) は、絵、アニメーション、属性、レイヤー、配置をすべて含みます。新しいマップを作るときの雛形に使えます。大きな絵をチップに切り分けて並べる例は、見本 `Samples/Ruins` を作る `ai_temporary/tools/make_ruins.py` にあります。操作は次の順に並べます。

1. `CreateChipImage` と `SetPixelMap` で絵を作る。必要なら `CreateElement` と `CreateAnimation` で動きを付ける。
2. `SetChipImage` の `deployAnimation` で、ゲームで使うアニメーションを選ぶ。
3. `CreateAttribute` で、絵、コリジョン、文字列を組み合わせる。
   属性、チップ画像、アニメーション、レイヤー、パレットには、`name` に日本語の名前、`memo` に用途や置き方の説明を付ける。画面には名前を示し、後で作業する AI も内容を理解する手がかりにする。
4. `FillRect`、`SetGrid`、`SetCells` で配置する。
5. `AddLayer` と `SetLayer` で背景や前景を加える。途中に加えると、それ以降のレイヤー番号が変わる点に注意する。

### 2.2 確かめる

```powershell
.\tmm.bat validate first_map --json
.\tmm.bat render first_map --output Preview.png --zoom 200
.\tmm.bat render first_map --output Moved.png --zoom 200 --camera 120,0 --time 0.5
```

カメラと時刻を変えた画像も作り、背景の継ぎ目、スクロールの速さ、アニメーションを確かめます。広いマップ全体の配置は `--view dots`、格子との対応は `--grid on` で確かめます。

### 2.3 直す

```powershell
.\tmm.bat info first_map --json
.\tmm.bat get first_map --layer 1 --rect 10,10,20,10 --json
.\tmm.bat refs first_map --attribute grass --json
```

必要な範囲だけを取得し、その部分だけを変える操作列を `apply` に渡します。標準入力からも渡せます。

```powershell
'{"type":"Operations","formatVersion":1,"operations":[{"op":"FillRect","layer":1,"rect":[30,16,4,1],"attribute":"grass"}]}' | .\tmm.bat apply first_map --input - --message 足場を追加
```

人も同時に編集している場合は、読み取ったときの `revision` を `--expect-revision` に渡します。その後に内容が変わっていれば、書き込まずに終了コード 6 で止まります。

### 2.4 出力する

```powershell
.\tmm.bat deploy first_map --verify --json
```

`--verify` は、出力データと制作データの描画結果を比べます。警告がないこと、`atlas` の寸法、`counts` の件数を確かめます。

## 3. 絵を描くこつ

- `SetPixelMap` では、1 文字を 1 画素として絵を書く。`legend` の `null` は、その画素を変えないことを表す。

```json
{
	"op": "SetPixelMap",
	"element": "coin/coin_0",
	"legend": { ".": null, "y": "#F2C230", "Y": "#FFF0A0" },
	"rows": ["..yyyy..", ".yYYyyy.", "yYYyyyyy", "yYyyyyyy", "yYyyyyyy", "yyyyyyyy", ".yyyyyy.", "..yyyy.."]
}
```

- 色は `#AARRGGBB` で書く。`#RRGGBB` は不透明とみなす。
- 左右対称の絵は描き直さず、`image` で画像を共有し、`pose` の `flipX` で反転する。
- 地面などの繰り返す絵は、`render` で並べた状態を見て、継ぎ目が目立たないことを確かめる。
- 外部で描いた PNG は `import` で取り込む。色が多い場合は `--reduce-colors` を付ける。

## 4. 配置のこつ

- 座標は左上が `(0, 0)`、Y は下向き。画面は 384×216 px が標準で、8 px のチップなら 48×27 マスにあたる。
- 広い面は `FillRect`、形のある部分は `SetGrid` で書くと、意図を読み取りやすく、短くなる。
- 遠景は `mode` を `Follow`、`factor` を 1 未満にする。雲などは `Auto` と `velocity` で流す。横に続けるには `repeat` の `x` を `true` にする。
- 縦にもスクロールするマップでは、背景のレイヤーの高さを「画面の高さ＋縦に動く量×係数」以上にする。足りないと、端で途切れる。
- 行き止まりや当たり判定だけの場所には、透明のチップ画像を使う属性を置く。

## 5. 失敗したとき

| 終了コード | 対応 |
| --- | --- |
| 2 | `help コマンド` で引数を確かめる |
| 3 | `errors` の `operation` が示す操作（0 始まり）を直す |
| 4 | ファイルの場所と、他のプログラムが開いていないかを確かめる |
| 5 | 他のセッションが編集中か、利用者が画面で作業を始めさせなかった。画面に未保存の変更があると、利用者が答えるまで最長 90 秒待つ。利用者に確かめてから再実行する。ロックを消そうとしない |
| 6 | 内容を取得し直し、変更を組み立て直す |
| 7 | 影響を確かめる。意図どおりなら `--confirm` か、操作の `allowTruncate` などを付ける |

`schema Operations` は、操作列の JSON Schema を返します。項目名や型に迷ったら参照します。
