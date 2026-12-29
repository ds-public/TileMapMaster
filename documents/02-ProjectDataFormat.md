# 制作データ形式

制作データのフォルダ構成と JSON 形式を定めます。出力データの形式は [09-Deployment.md](09-Deployment.md)、保存の手順は [10-ProjectPersistence.md](10-ProjectPersistence.md) を参照してください。

## 1. フォルダ構成

```text
{プロジェクトフォルダ名}/
├─ {プロジェクトフォルダ名}.tmm.json   プロジェクトの管理ファイル。共有対象
├─ .TileMapMaster/
│  ├─ .gitignore               ツールが生成。下の作業用データを除外する
│  ├─ Session.lock             OS ロックの対象ファイル
│  ├─ Session.json             ロック所有者の表示用情報
│  ├─ Handover.json            CLI が編集権を待っている間の要求
│  ├─ Work.json                AI の作業状態。作業中だけ置く
│  ├─ State.json               保存の通し番号
│  ├─ Transactions/            保存途中の復旧記録
│  ├─ History/                 保存単位の履歴
│  └─ Autosave/                未保存の変更の退避
└─ Maps/
   └─ {マップ ID}/
      ├─ .TileMapMaster/
      │  ├─ Editor.json        マップの編集設定。共有対象
      │  └─ Deploy.json        前回のデプロイ記録
      ├─ Map.json
      ├─ GridMaps/
      │  └─ Layer_{0〜7}.json
      ├─ Attributes/
      │  └─ {属性 ID}.json
      ├─ ChipImages/
      │  ├─ Palettes/
      │  │  └─ {パレット ID}.json
      │  └─ {チップ画像 ID}/
      │     ├─ .TileMapMaster/
      │     │  └─ Editor.json  画像の編集設定。共有対象
      │     ├─ Animations/
      │     │  └─ {アニメーション ID}.json
      │     ├─ Elements/
      │     │  └─ {要素画像 ID}.png
      │     └─ {チップ画像 ID}.json
      └─ Output/
         └─ {マップ ID}/       デプロイで生成
```

- プロジェクトフォルダは任意の場所に置けます。管理ファイルがあるフォルダをプロジェクトとみなします。
- フォルダの名前を変えた後も、直下の `*.tmm.json` が 1 つだけなら、そのまま使います。複数あるときは、フォルダと同じ名前のものを使い、なければエラーとします。
- 以前の版の管理ファイル `.TileMapMaster/Project.json` も読み込みます。次に保存するときに、同じ保存単位で新しい名前へ替えます。
- `Animations/` と `Elements/` は、中身がなければ省略できます。
- 各ファイル自身の ID はファイル名またはフォルダ名から取得し、JSON には書きません。
- 仕様にないファイルは無視し、変更も削除もしません。マップ ID の変更と削除だけは、マップフォルダ全体を対象とします。ただし検証時に `UNKNOWN_FILE` として警告します。
- 属性、チップ画像、要素画像、アニメーション、パレットを置くフォルダに、ID の規則に合わない名前の JSON、PNG、フォルダがある場合は、無視せずに `INVALID_ID` のエラーとします。

## 2. ID

マップ、属性、チップ画像、要素画像、アニメーション、パレットの ID に共通の規則です。

- 半角英数字、アンダースコア、ハイフンで構成する 1〜64 文字とします。
- Windows の予約名 `CON`、`PRN`、`AUX`、`NUL`、`COM0`〜`COM9`、`LPT0`〜`LPT9` は、大文字小文字を問わず使えません。
- チップ画像 ID に `Palettes` は使えません。大文字小文字だけが異なる場合も同様です。
- 大文字と小文字は保持します。同じ名前空間に、大文字小文字だけが異なる ID は共存できません。

| 種別 | 一意である範囲 |
| --- | --- |
| マップ | プロジェクト |
| 属性、チップ画像、パレット | マップ内の種別ごと |
| 要素画像、アニメーション | 所有するチップ画像 |

日本語の名称は、各定義の `displayName` に書きます。重複してもかまいません。省略時や空文字の場合は ID を表示します。プロジェクトフォルダの名前は、Windows で使える名前なら制限しません。

### 2.1 参照の更新と削除

- ID を変更するときは、ファイル名と全参照元を 1 つの保存単位で更新します。
- 大文字小文字だけを変える ID の変更はできません。Windows では同じファイルとみなされるためです。別の ID に変えて一度保存してから、もう一度変更します。
- チップ画像のフォルダに仕様にないファイルがある場合は、ID の変更と削除をエラーとします。先にそのファイルを移動します。
- 参照されている ID は削除できません。`REFERENCE_IN_USE` を返し、参照元の種類、ID、セル座標を示します。セル座標は先頭の 100 件までとし、総数を併記します。

| 参照される側 | 参照元 |
| --- | --- |
| 属性 | レイヤーのセル |
| チップ画像 | 属性。所有する要素画像が他のチップ画像から参照されている場合は、そのチップ画像も含む |
| 要素画像 | 全チップ画像の `image`、全アニメーションの `image` キー |
| アニメーション | 所有するチップ画像の `deployAnimation` |
| パレット | チップ画像の編集設定 |

## 3. JSON の共通規則

- UTF-8（BOM なし）、LF、タブインデント、末尾改行とします。
- 全ファイルの先頭に `type` と `formatVersion` を書きます。初版の `formatVersion` はすべて 1 です。種別の不一致と未対応の版はエラーとし、上書きしません。
- 重複プロパティ、仕様にないプロパティ、`NaN`、`Infinity`、コメントを認めません。
- 保存時のプロパティ順は、本書の例の順に固定します。
- 省略可能な項目が既定値と同じ場合、保存時に省略します。
- 実数は、小数点以下 4 桁（ピボットは 6 桁）を超える入力をエラーとします。計算には入力した十進値をそのまま使います。
- 色の表記は [01-Specification.md](01-Specification.md) 第 6 章に従います。

## 4. プロジェクトの管理ファイル

```json
{
	"type": "TileMapProject",
	"formatVersion": 1,
	"displayName": "サンプル",
	"memo": "体験版のマップ",
	"savedAt": "2026-12-26T03:00:00Z",
	"chipSize": 16
}
```

| 項目 | 型と値 | 必須 |
| --- | --- | --- |
| `displayName` | プロジェクト名 | 省略可 |
| `memo` | 説明。1000 文字まで | 省略可 |
| `savedAt` | 最後に保存した日時（UTC）。GUI と CLI が、制作データを保存するたびに同じ保存単位で書く | 省略可。なければファイルの更新日時を使う |
| `chipSize` | 8、16、24、32 のいずれか | 必須。作成後は変更できない |

## 5. Map.json

```json
{
	"type": "TileMap",
	"formatVersion": 1,
	"displayName": "森の入口",
	"chipSize": 16,
	"maxColors": 16,
	"baseLayer": { "number": 1, "width": 128, "height": 32 },
	"layers": [0, 1, 2]
}
```

| 項目 | 型と値 | 必須 |
| --- | --- | --- |
| `displayName` | 文字列 | 省略可 |
| `chipSize` | 管理ファイルと同じ値 | 必須 |
| `maxColors` | 4、16、64、256 のいずれか | 必須 |
| `baseLayer` | 基準レイヤーの番号と寸法。該当するレイヤー JSON の寸法と一致させる | 必須 |
| `layers` | 作成済みレイヤー番号の昇順の一覧。0 から始まる欠番のない連番で 1〜8 件 | 必須 |

## 6. Layer_{番号}.json

制作データと出力データで共通の形式です。

```json
{
	"type": "TileMapLayer",
	"formatVersion": 1,
	"displayName": "地形",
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
	"rows": [
		{ "y": 30, "runs": [[0, 128, "grass"]] },
		{ "y": 31, "runs": [[0, 60, "soil"], [64, 64, "soil"]] }
	]
}
```

| 項目 | 型と値 | 既定値 |
| --- | --- | --- |
| `width`、`height` | 1〜1024 の整数 | 必須 |
| `pivot` | X、Y とも 0〜1 | `(0.5, 0.5)` |
| `scroll.mode` | `Static`（静止）、`Auto`（自動移動）、`Follow`（操作追従） | `Follow` |
| `scroll.offset` | 整数 px。-65536〜65536 | `(0, 0)` |
| `scroll.velocity` | px/秒。-65536〜65536 | `(0, 0)` |
| `scroll.factor` | 0〜16 | `(1, 1)` |
| `scroll.repeat` | 軸ごとの真偽値。省略した軸は方式ごとの既定に従う | 下記 |
| `rows` | 配置。空の配列も可 | 必須 |

- `pivot` と `scroll`、およびその直下の `mode`〜`factor` は、保存時に必ず書き出します。使っていない方式の設定値も保持します。
- `repeat` を省略した軸は、`Auto` で速度が 0 でない場合だけ繰り返し、それ以外は繰り返しません。
- 基準レイヤーにも通常の設定をそのまま保存します。基準である間の置き換えは評価時に行います（[08-PreviewRendering.md](08-PreviewRendering.md) 第 3 章）。

### 6.1 配置の行と区間

- `rows` は `y` の昇順とし、同じ `y` を重複させません。空行は省きます。
- 区間は `[開始 X, 長さ, 属性 ID]` の 3 要素の配列です。開始 X の昇順とし、重なりとレイヤー範囲外を認めません。長さは 1 以上です。
- 区間に含まれないセルは空です。
- 保存時は、隣り合う同じ属性 ID の区間を 1 つにまとめます。読み込み時は、まとめられていない区間も受け付けます。
- 1 行分の `{ "y": …, "runs": … }` を 1 行の文字列で書き出し、差分を読みやすくします。

区間の検査には専用の処理を使います。汎用の JSON Schema 検証器では、最大サイズで区間が 1,048,576 件ある場合に推定約 12 秒かかりますが、専用処理の実測は約 0.07 秒でした。`rows` 以外の項目は JSON Schema で検証します。

## 7. 属性

```json
{
	"type": "TileAttribute",
	"formatVersion": 1,
	"displayName": "右上がりの坂",
	"chipImage": "slope_r",
	"collision": { "shape": "Polygon", "points": [[0, 16], [16, 0], [16, 16]] },
	"strings": ["ground", "footstep=grass"]
}
```

| 項目 | 内容 | 既定値 |
| --- | --- | --- |
| `chipImage` | チップ画像 ID。見えない壁などでは全透明のチップ画像を指定する | 必須 |
| `collision` | 下表の形状。チップが表示されない場合も有効 | `{ "shape": "None" }` |
| `strings` | 順序を保つ文字列の配列。最大 256 件、各 4,096 文字まで。空文字と重複も可 | `[]` |

| `shape` | 追加の項目 |
| --- | --- |
| `None` | なし |
| `Rectangle` | `x`、`y`、`width`、`height`。幅と高さは 1 以上 |
| `Polygon` | `points`。3〜8 個の頂点 `[x, y]` |

- 座標はチップの左上を原点とする画素境界の整数で、範囲は 0 からチップ寸法までです。
- 多角形は凸に限ります。頂点は画面上で時計回りに並べ、重複頂点と一直線上に並ぶ 3 点を認めません。入力が反時計回りの場合は、保存時に並べ替えます。
- 画像の回転、反転、アニメーションは形状に影響しません。

## 8. チップ画像

```json
{
	"type": "ChipImage",
	"formatVersion": 1,
	"displayName": "右向きの草",
	"image": { "chipImage": "grass_l", "element": "grass_l_0" },
	"pose": { "flipX": true },
	"representativeColor": "#FF3A7D44",
	"deployAnimation": "wave"
}
```

| 項目 | 内容 | 既定値 |
| --- | --- | --- |
| `image.element` | 要素画像 ID（拡張子なし） | 必須 |
| `image.chipImage` | 要素画像を所有するチップ画像 ID。自分が所有する場合は省略 | 自分自身 |
| `pose` | 初期姿勢。項目と既定値は [07-ChipAnimation.md](07-ChipAnimation.md) 第 2 章 | 全項目が既定値 |
| `representativeColor` | 手動指定の代表色。A は `FF`、または完全透明の `#00000000` | 省略時は自動選出 |
| `deployAnimation` | ランタイムで使うアニメーション ID | 省略時は使わない |

`image` の参照先は PNG だけです。参照先のチップ画像の姿勢、代表色、アニメーションは引き継ぎません。反転や色違いのチップは、この参照と `pose` を使って PNG を複製せずに作れます。

PNG は非インターレースの RGBA 各 8 ビットで、幅と高さがチップ寸法に一致するものとします。

## 9. アニメーション

```json
{
	"type": "ChipAnimation",
	"formatVersion": 1,
	"displayName": "ゆれる",
	"frameRate": 60,
	"durationFrames": 40,
	"tracks": {
		"image": [
			{ "frame": 0, "value": { "element": "grass_0" } },
			{ "frame": 20, "value": { "element": "grass_1" } }
		],
		"color": [{ "frame": 20, "value": "#FFE0FFE0" }]
	}
}
```

| 項目 | 内容 |
| --- | --- |
| `frameRate` | 1〜120 の整数。新規作成時は 60 |
| `durationFrames` | 1〜216,000 の整数。必須 |
| `tracks` | 項目名ごとのキー配列。キーのない項目は省く |

トラックの項目は `image`、`rotation`、`flipX`、`flipY`、`color`、`visible` です。キーは `frame` の昇順で重複を認めず、範囲は 0 以上 `durationFrames` 未満とします。`image` の値は第 8 章の `image` と同じ形式です。`chipImage` を省略すると、アニメーションを所有するチップ画像の要素画像を指します。

## 10. パレットと編集設定

パレットは次の形式です。`maxColors` はこのパレットに登録できる色数で、4、16、64、256 から選びます。マップの `maxColors` とは独立しています。種別名は、色の並びが違う SpriteMaster の旧形式（`Palette` の版 1）と取り違えないよう、`TilePalette` とします。

```json
{
	"type": "TilePalette",
	"formatVersion": 1,
	"displayName": "森",
	"maxColors": 16,
	"colors": [
		{ "name": "透明", "color": "#00000000" },
		{ "name": "葉", "color": "#FF3A7D44" }
	]
}
```

マップの `Editor.json` には、プレビューの解像度を保存します。

```json
{
	"type": "MapEditor",
	"formatVersion": 1,
	"screen": { "width": 384, "height": 216 }
}
```

チップ画像の `Editor.json` には、使用するパレットとその適用方法を保存します。

```json
{
	"type": "ChipImageEditor",
	"formatVersion": 1,
	"palette": "forest",
	"paletteMode": "Free"
}
```

どちらの `Editor.json` も省略できます。省略時の値は、解像度が 384×216、パレットがなし、`paletteMode` が `Free` です。

## 11. 内部での扱い

配置はレイヤーごとに 16 ビット符号なし整数の二次元配列として保持し、0 を空、1 以上を属性 ID の索引とします。索引はファイルに保存しません。

## 12. 検証

検証は次の順に行い、見つけた問題をまとめて報告します。

1. ファイルの有無、文字コード、JSON の構文、`type` と `formatVersion`
2. 各項目の型と値域、ID の文字と重複
3. ファイル間の一致（チップ寸法、基準レイヤーの寸法、レイヤー番号の一覧）
4. 参照の解決（セル → 属性 → チップ画像 → 要素画像、アニメーション、パレット）
5. PNG の形式、寸法、色数

エラーがあるデータは GUI の編集対象として開けません。問題の一覧だけを表示します。警告は読み込みと保存を妨げません。
