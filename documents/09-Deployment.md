# デプロイ仕様

保存済みの制作データから、マップ単位でランタイム用データを生成します。出力先は `Maps/{マップ ID}/Output/{マップ ID}/` です。

## 1. 出力ファイル

| ファイル | 内容 |
| --- | --- |
| `Map.json` | マップ名、チップ寸法、基準レイヤー、レイヤー一覧 |
| `GridMaps/Layer_{番号}.json` | レイヤーの名前、寸法、スクロールの設定 |
| `GridMaps/Layer_{番号}.bin` | レイヤーのマスごとの、属性の番号 |
| `Attributes.json` | セルで使われている属性 |
| `ChipImages.json` | 使用するチップ画像と、アトラス内の矩形 |
| `ChipImages.png` | 使用する要素画像をまとめたアトラス。使用画像がなければ出力しない |
| `Animations.json` | 使用するチップ画像の `deployAnimation` |

JSON の書式は [02-ProjectDataFormat.md](02-ProjectDataFormat.md) 第 3 章に従います。ただし出力では、省略可能な項目も省略せずに書きます。

## 2. 対象の抽出

1. 全レイヤーのセルから、使われている属性を集める。
2. 属性が参照するチップ画像を集める。
3. チップ画像の `image` と、`deployAnimation` のアニメーションにある `image` キーから、要素画像を集める。

使われていない属性、画像、アニメーションは出力しません。初期姿勢が非表示のチップや全透明のチップも、セルで使われていれば出力します。同じ要素画像への複数の参照は、アトラスの 1 つの矩形にまとめます。別々の PNG は、画素が同じでもまとめません。

属性は番号の順、ほかの一覧は ID の文字コード順に並べます。同じ入力からは、常に同じバイト列を出力します。

## 3. 事前検証

[02-ProjectDataFormat.md](02-ProjectDataFormat.md) 第 12 章の検証に加え、出力対象の要素画像が色数上限に収まることを確かめます。エラーがあれば何も出力しません。

GUI に未保存の変更がある場合は、保存してからデプロイするか、中止するかを選びます。

## 4. アトラス

1 つのマップではチップがすべて同じ寸法なので、格子状に配置します。

- 各画像の周囲に 1 px の外周を加え、四隅を含めて元画像の端の画素を複製します。1 マスの一辺は、チップ寸法に 2 を加えた値です。
- 透明の余白は切り詰めません。完全透明の画素の RGB も保持します。
- 画像は `{所有チップ画像 ID}/{要素画像 ID}` の文字コード順に、左上から右へ、行ごとに並べます。
- 出力寸法は、既定では各辺を 8 の倍数に切り上げます。2 の累乗への切り上げも選べます。
- 各辺の上限は 2048 px です。

列数 `c` は 1 以上、行数 `r` は画像数を `c` で割って切り上げた値とします。切り上げ後の寸法が上限に収まる組のうち、次の順で比べて最初に優れるものを選びます。

1. 切り上げ後の長辺が短い
2. 切り上げ後の面積が小さい
3. 列数が多い

| チップ寸法 | 最大画像数 |
| --- | --- |
| 8×8 | 41,616（204×204） |
| 16×16 | 12,769（113×113） |
| 24×24 | 6,084（78×78） |
| 32×32 | 3,600（60×60） |

例えば 8×8 px の画像 1,000 枚は、32 列×32 行の 320×320 px に収まります。

収まらない場合は `ATLAS_SIZE_EXCEEDED` とし、対象画像数、チップ寸法、最大画像数、アトラスの上限を示します。複数枚への分割は行いません。

## 5. 出力 JSON

### 5.1 Map.json

```json
{
	"type": "RuntimeTileMap",
	"formatVersion": 1,
	"id": "forest_01",
	"displayName": "森の入口",
	"chipSize": 16,
	"maxColors": 16,
	"baseLayer": { "number": 1, "width": 128, "height": 32 },
	"layers": [0, 1, 2]
}
```

### 5.2 Layer_{番号}.json と Layer_{番号}.bin

```json
{
	"type": "RuntimeTileMapLayer",
	"formatVersion": 1,
	"name": "地形",
	"width": 128,
	"height": 32,
	"pivot": { "x": 0.5, "y": 0.5 },
	"scroll": {
		"mode": "Follow",
		"offset": { "x": 0, "y": 0 },
		"velocity": { "x": 0, "y": 0 },
		"factor": { "x": 1, "y": 1 },
		"repeat": { "x": false, "y": false }
	},
	"cells": "Layer_1.bin"
}
```

- `cells` は、マスの値を入れた、同じフォルダのファイルの名前です。
- マスの値は、符号なし 16 ビット整数（リトルエンディアン）です。0 は空、1〜65535 は `Attributes.json` の `index` です。
- 左上から右へ、行ごとに上から順に、`width` × `height` 個を隙間なく並べます。ヘッダーはなく、大きさは `width` × `height` × 2 バイトです。`(x, y)` のマスは、先頭から `(y × width + x) × 2` バイトの位置にあります。
- `repeat` には、制作データで省略された軸も、[08-PreviewRendering.md](08-PreviewRendering.md) の既定に従って決めた値を書きます。

### 5.3 Attributes.json

```json
{
	"type": "RuntimeAttributes",
	"formatVersion": 1,
	"attributes": [
		{
			"index": 1,
			"id": "grass",
			"name": "草",
			"chipImage": "grass",
			"collision": { "shape": "Rectangle", "x": 0, "y": 0, "width": 16, "height": 16 },
			"strings": ["ground"]
		}
	]
}
```

`index` は属性の番号です。使われていない属性は出力しないため、番号は連続するとは限りません。制作データで属性を追加しても、既存の番号は変わりません。

制作用の説明 `memo` は出力しません。レイヤー、チップ画像、アニメーションも同じです。

### 5.4 ChipImages.json

```json
{
	"type": "RuntimeChipImages",
	"formatVersion": 1,
	"atlas": { "image": "ChipImages.png", "width": 40, "height": 24, "sizeMode": "MultipleOf8" },
	"regions": [
		{ "id": "grass/grass_0", "x": 1, "y": 1, "width": 16, "height": 16 },
		{ "id": "grass/grass_1", "x": 19, "y": 1, "width": 16, "height": 16 }
	],
	"chipImages": [
		{
			"id": "grass",
			"name": "草",
			"region": "grass/grass_0",
			"pose": { "rotation": 0, "flipX": false, "flipY": false, "color": "#FFFFFFFF", "visible": true },
			"representativeColor": "#FF3A7D44",
			"animation": "wave"
		}
	]
}
```

- `regions` の座標は左上原点で、外周を除いた元画像の範囲です。
- `sizeMode` は `MultipleOf8` または `PowerOfTwo` です。
- 使用画像がなければ `atlas` を `null`、`regions` と `chipImages` を空の配列とします。
- `representativeColor` は 1 ドット表示に使う代表色で、手動指定の色、または自動選出した色が入ります。`pose` の `color` は、描画時に掛ける乗算色です。
- アニメーションがない場合、`animation` は `null` とします。

### 5.5 Animations.json

```json
{
	"type": "RuntimeAnimations",
	"formatVersion": 1,
	"animations": [
		{
			"chipImage": "grass",
			"id": "wave",
			"name": "ゆれる",
			"frameRate": 60,
			"durationFrames": 40,
			"tracks": {
				"image": [
					{ "frame": 0, "value": "grass/grass_0" },
					{ "frame": 20, "value": "grass/grass_1" }
				]
			}
		}
	]
}
```

アニメーション ID はチップ画像ごとに一意なので、`chipImage` と `id` の組で探します。`image` キーの値は `regions` の ID です。キーのない項目は `tracks` から省きます。

### 5.6 参照の解決

ランタイムは `Map.json` の `layers` → `Layer_{番号}.json` → `Layer_{番号}.bin` のマスの番号 → `Attributes.json` → `ChipImages.json` → `regions` または `Animations.json` の順に参照します。アトラスは最近傍法で読み、ミップマップを使わないでください。

## 6. 出力後の検証

公開する前に、書き出す内容をメモリー上で読み直して次を確かめます。書き込んだファイルとの一致は、公開時にハッシュで確かめます。

1. 全 JSON の形式と参照
2. `Layer_{番号}.bin` の大きさと、すべてのマスの番号が `Attributes.json` にあること
3. アトラスの各矩形と元の PNG の、RGBA での一致。外周の画素

`--verify` を指定すると、[08-PreviewRendering.md](08-PreviewRendering.md) 第 9 章の条件で描画結果も比較します。出力した全属性のチップは、画面に入らないものも含めて、キー、その直前、ループの境界の全時刻で比べます。画面全体の比較に使う時刻は、多い場合は等間隔に 24 個前後まで間引きます。不一致なら公開せず、`IMAGE_DIFFERENCE` を返します。

## 7. 公開と復旧

1. 出力する全ファイルの内容を作り、検証する。
2. 内容が変わるファイルについて、変更前と変更後の内容を `.TileMapMaster/Transactions/` に書き込む。
3. 制作データと出力フォルダが、デプロイ開始時から変わっていないことを確かめる。
4. ファイルを 1 つずつ置き換え、不要になったファイルを削除する。`Deploy.json` も同じ保存単位に含める。
5. 復旧記録を片付ける。

フォルダ単位で入れ替えないのは、ゲームやエクスプローラーが出力フォルダを開いているだけで、Windows ではフォルダの名前変更に失敗するためです。公開中のごく短い間は新旧のファイルが混在するので、ゲーム側は `deploy` の完了後に読み込んでください。

`Deploy.json` には、使った制作データの照合値と、出力した全ファイルの SHA-256 を記録します。

```text
{ "type": "DeployRecord", "formatVersion": 1, "source": "sha256:…", "output": 2, "files": { "Map.json": "…" } }
```

`output` は出力の形式の版です。マスを番号で持つ形式を 2 とし、`output` がないものは、マスを ID で持つ以前の形式とみなします。

内容が変わらなければ何も書き込みません。

番号のない属性がある場合は、公開の前に、すべての属性の番号を制作データに保存します。保存履歴には、コマンドを `deploy` として残します。この保存が終わった後で公開に失敗しても、番号は残ります。

- 途中で失敗または中断した場合は、前回の正常な出力へ戻します。強制終了したときは、次回の起動時または CLI の書き込み時に、[10-ProjectPersistence.md](10-ProjectPersistence.md) 第 4 章の復旧記録で戻します。
- 他のプログラムが出力ファイルを開いているなどの理由で置き換えられない場合は、`WRITE_FAILED` とし、前回の出力を保持します。
- 出力フォルダに記録のないファイルがある場合や、出力ファイルが手作業で変更されている場合は、対象を示して `EXTERNAL_MODIFICATION` とします。置き換えるには、CLI の `--confirm` などによる明示的な確認が必要です。確認した場合、記録のないファイルは削除します。ただし、今回の出力と内容が同じファイルは変更されたものとみなしません。
- デプロイには編集ロックが必要です。
- 出力は保存履歴の対象外です。前の状態の出力が必要な場合は、制作データを戻してからデプロイし直します。
- 制作データの照合値か出力の形式の版が `Deploy.json` の記録と違う場合、GUI は出力が古いことを表示します。
