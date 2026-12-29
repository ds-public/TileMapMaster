# CLI 仕様

## 1. 呼び出し

```text
tmm.bat <コマンド> [対象] [オプション]
python -m tile_map_master <コマンド> [対象] [オプション]
```

- 対話入力は求めません。確認が必要な操作は、オプションで承認しない限り終了コード 7 で止まります。
- 対象 `M` はマップ ID です。
- プロジェクトは、`--project PATH`、環境変数 `TILEMAPMASTER_PROJECT`、現在のフォルダから上へ探した最寄りのプロジェクトの順で決めます。明示した場所が無効なら、他を探さずエラーとします。
- 入出力ファイルの相対パスは、現在のフォルダを基準にします。制作データや出力データを、`--output` の書き出し先には指定できません。
- GUI に未保存の変更がある間の書き込みは、利用者が GUI で扱いを選ぶまで、最長 90 秒待ちます（[10-ProjectPersistence.md](10-ProjectPersistence.md) 1.3、1.4）。
- `--input -` は標準入力から読みます。
- CLI は PySide6 を読み込みません。

## 2. 共通オプション

| オプション | 内容 |
| --- | --- |
| `--json` | 結果を JSON 1 個で標準出力へ書く |
| `--pretty` | JSON を整形する |
| `--strict` | 警告をエラーとして扱う |
| `--dry-run` | 検証と結果の計算だけを行い、書き込まない |
| `--confirm` | 確認が必要な影響を承認する |
| `--expect-revision HASH` | 照合値が一致する場合だけ変更する |
| `--message TEXT` | 保存履歴に説明を付ける |

`--dry-run` 以下の 4 つは、書き込むコマンドのうち、意味を持つものだけで使えます。使えるコマンドは `help コマンド` で確認できます。`--message` は、保存履歴に残る `apply`、`import`、`recover` で使えます。

## 3. コマンド一覧

### 3.1 情報の取得

| コマンド | 結果 |
| --- | --- |
| `version` | ツールと対応形式の版 |
| `capabilities` | 使用できるコマンドと一括操作の一覧 |
| `help [コマンド]` | 使い方 |
| `schema 種別` | JSON Schema 本体 |
| `list` | マップの一覧 |
| `info M` | 寸法、レイヤー、件数、照合値、出力の新旧 |
| `get M --layer N [--rect X,Y,W,H]` | レイヤーの設定と配置。範囲を指定した場合も、区間の X は元のレイヤー座標で返す |
| `get M --attribute ID` | 属性の定義。`--attributes` で全件 |
| `get M --chip ID` | チップ画像の定義。`--chips` で全件 |
| `get M --chip ID --animation ID` | アニメーションの定義 |
| `get M --palette ID` | パレットの定義。`--palettes` で全件 |
| `refs M --attribute ID` | 参照元。`--chip`、`--element CHIP/ELEMENT`、`--palette` も指定できる |
| `pixels M --element CHIP/ELEMENT` | 画素の色。色の表と索引の行列で返す |
| `colors M [--element CHIP/ELEMENT]` | 使用色、画素数、色数の判定結果、自動選出の代表色 |
| `validate M`、`validate --all` | 検証結果 |
| `history M` | 保存履歴。新しい順 |
| `autosaves` | 自動復旧用データの一覧 |

### 3.2 作業の区間と変更

| コマンド | 内容 |
| --- | --- |
| `work begin TEXT` | 作業を始め、GUI の操作を止める。TEXT は画面に示す 1〜200 文字 |
| `work end` | 作業を終え、GUI の操作を戻す。作業中でなくても成功し、作業中だったかを `ended` で返す |
| `work status` | 作業の状態 |

3 つとも、`state`（`active` か `idle`）、`text`、`screenOpen`、`elapsedSeconds` を返します。GUI が開いているときに続けて変更する場合は、作業全体を `work begin` と `work end` で囲みます。動作は [10-ProjectPersistence.md](10-ProjectPersistence.md) 1.4 に従います。囲まなくても書き込めますが、その場合、GUI は 1 回ごとの書き込みの間しか譲りません。


| コマンド | 内容 |
| --- | --- |
| `create-project PATH --chip-size S [--display-name 名称] [--memo 説明]` | プロジェクトを作る。既存の空でないフォルダにはエラー |
| `set-project [--display-name 名称] [--memo 説明]` | プロジェクトの表示名と説明を変える |
| `create M --width W --height H --colors N [--display-name 名称]` | マップを作る |
| `duplicate M --to ID` | マップを複製する |
| `rename M --to ID` | マップ ID を変更する |
| `delete M --confirm` | マップを削除する |
| `apply M --input FILE` | 一括操作を適用する。第 4 章 |
| `import M --image FILE --element CHIP/ELEMENT [--mode error\|pad\|crop\|resize] [--align 位置]` | PNG を要素画像として取り込む。チップ画像がなければ作る |
| `import M --palette-file FILE --palette ID` | パレットを読み込む。同じ ID があれば `--confirm` で置き換える |
| `export-palette M --palette ID --output FILE` | パレットを書き出す |
| `undo M`、`redo M` | 保存履歴を 1 世代戻す、またはやり直す |
| `recover M --id ID`、`discard-autosave M --id ID` | 自動復旧用データを正式保存する、または破棄する |
| `deploy M [--size-mode multiple-of-8\|power-of-two] [--verify]` | デプロイする |

- `duplicate` は制作データだけを複製します。複製元の保存履歴は引き継ぎません。
- `rename` と `delete` は、仕様にないファイルも含めてマップフォルダ全体を対象とします。リンクを含むフォルダはエラーとします。

`import --image` には、`--reduce-colors N`（1〜256）と `--dithering none|bayer-2x2|bayer-4x4|bayer-8x8|floyd-steinberg` を付けられます。既存の要素画像を指定した場合は、確認なしで置き換えます。`--align` は `pad` と `crop` だけで使えます。位置は `left-top`、`center`、`right-bottom` のように「左右-上下」で表し、中央は `center` とします。片方だけ中央の場合は `left-center`、`center-top` のように書きます。

### 3.3 プレビュー出力

```text
tmm.bat render forest_01 --output Preview.png --source deployed --camera 120,0 --time 1.5 --zoom 200
```

| オプション | 既定値 | 内容 |
| --- | --- | --- |
| `--output FILE` | 必須 | 出力する PNG。拡張子は `.png` に限る。既存のファイルは置き換える |
| `--source authoring\|deployed` | `authoring` | 入力元。出力データがなければ、警告して制作データを使う |
| `--view normal\|dots` | `normal` | 通常表示または 1 ドット表示 |
| `--screen WxH` | マップの編集設定 | ゲーム画面の寸法 |
| `--viewport WxH` | `--screen` と同じ | 論理範囲の寸法。各辺 1〜65,536 |
| `--camera X,Y` | `0,0` | カメラ座標。整数。負の値も指定できる |
| `--time 秒` | `0` | 小数点以下 6 桁まで |
| `--zoom` | `100` | 25、50、100、200、400 |
| `--grid on\|off` | `off` | グリッド |
| `--layers 0,2` | 全レイヤー | 表示するレイヤー。空文字ならすべて非表示 |
| `--animation CHIP/ID` | なし | 指定したチップ画像のアニメーションを試し再生する。制作データだけで使える |

`dots` では、`--output`、`--source`、`--layers` 以外の描画オプションを指定できません。50% と 25% の出力寸法は、論理範囲を倍率で割って切り上げた値とします。各辺が 16,384 px を超える出力はエラーとします。

## 4. 一括操作

```json
{
	"type": "Operations",
	"formatVersion": 1,
	"operations": [
		{ "op": "CreateChipImage", "id": "grass" },
		{ "op": "CreateAttribute", "id": "grass", "chipImage": "grass", "strings": ["ground"] },
		{ "op": "FillRect", "layer": 0, "rect": [0, 30, 128, 2], "attribute": "grass" }
	]
}
```

- 操作は上から順に適用し、後の操作は前の結果を参照できます。
- 全操作を適用して検証に通った場合だけ、1 つの保存単位として保存します。
- 操作は最大 100,000 件です。
- 項目の過不足や型の誤りは、適用を始める前に全操作分をまとめて報告します。適用中の失敗では、最初に失敗した操作で止まります。
- `attribute` に `null` を指定すると空セルになります。
- `rect` は `[X, Y, 幅, 高さ]`、座標は `[X, Y]` です。

### 4.1 マップとレイヤー

| 操作 | 必須項目 | 任意項目 |
| --- | --- | --- |
| `SetMap` | なし | `displayName`、`maxColors`、`screen` |
| `AddLayer` | なし | `index`、`width`、`height`、`name`、`memo` |
| `DeleteLayer` | `layer` | なし |
| `MoveLayer` | `layer`、`to` | なし |
| `SetBaseLayer` | `layer` | なし |
| `ResizeLayer` | `layer`、`width`、`height` | `allowTruncate` |
| `SetLayer` | `layer` | `name`、`memo`、`pivot`、`mode`、`offset`、`velocity`、`factor`、`repeat` |

- `repeat` の軸に `null` を指定すると、方式ごとの既定に戻します。書かなかった軸は変更しません。
- `AddLayer` の `index` を省略すると最前面に加えます。幅と高さの既定は基準レイヤーと同じ値です。

### 4.2 セル

| 操作 | 必須項目 | 任意項目 |
| --- | --- | --- |
| `SetCells` | `layer`、`cells`（座標の配列）、`attribute` | なし |
| `SetRuns` | `layer`、`rows`（レイヤー JSON と同じ形式） | なし |
| `SetGrid` | `layer`、`at`、`legend`、`rows` | なし |
| `FillRect` | `layer`、`rect`、`attribute` | なし |
| `FloodFill` | `layer`、`at`、`attribute` | なし |
| `CopyRect` | `layer`、`rect`、`to` | `toLayer`、`fromMap`、`skipEmpty`、`allowClip`、`cut` |

`SetRuns` は指定した区間だけを書き換えます。`SetGrid` は、AI が配置を文字の図で書くための操作です。`legend` で 1 文字と属性 ID（または `null`）を対応させ、`rows` に同じ長さの文字列を並べます。`legend` にない文字はエラーです。

```json
{
	"op": "SetGrid",
	"layer": 0,
	"at": [10, 20],
	"legend": { ".": null, "#": "stone", "g": "grass" },
	"rows": ["..gg..", "######"]
}
```

`CopyRect` の `layer` はコピー元、`toLayer` は貼り付け先の番号で、`toLayer` の既定は `layer` と同じ番号です。`fromMap` を指定すると、他のマップの保存済みデータからコピーします。この場合、`cut` は使えません。

### 4.3 属性

| 操作 | 必須項目 | 任意項目 |
| --- | --- | --- |
| `CreateAttribute` | `id`、`chipImage` | `name`、`memo`、`collision`、`strings` |
| `SetAttribute` | `id` | `name`、`memo`、`chipImage`、`collision`、`strings` |
| `DuplicateAttribute` | `id`、`to` | なし |
| `RenameAttribute` | `id`、`to` | なし |
| `DeleteAttribute` | `id` | なし |

属性の番号 `index` は自動で付けます。操作では、指定も変更もできません。

### 4.4 チップ画像と画素

画素を扱う操作では、`element` に `CHIP/ELEMENT` の形式で対象を指定します。

| 操作 | 必須項目 | 任意項目 |
| --- | --- | --- |
| `CreateChipImage` | `id` | `name`、`memo`、`image`（共有参照）、`pose` |
| `SetChipImage` | `id` | `name`、`memo`、`image`、`pose`、`representativeColor`、`deployAnimation`、`palette`、`paletteMode` |
| `DuplicateChipImage` | `id`、`to` | `shareImages` |
| `RenameChipImage` | `id`、`to` | なし |
| `DeleteChipImage` | `id` | なし |
| `DetachImage` | `id` | なし |
| `CreateElement` | `element` | `copyFrom` |
| `RenameElement` | `element`、`to` | なし |
| `DeleteElement` | `element` | なし |
| `SetPixelMap` | `element`、`legend`、`rows` | `at`、`blend` |
| `SetPixels` | `element`、`pixels`（`[X, Y, 色]` の配列） | `blend` |
| `DrawLine` | `element`、`from`、`to`、`color` | `size`、`blend` |
| `DrawRect`、`DrawEllipse` | `element`、`rect`、`color` | `filled`、`size`、`blend` |
| `ErasePixels` | `element`、`rect` | なし |
| `FillPixels` | `element`、`at`、`color` | `blend` |
| `CopyPixels` | `element`、`rect`、`to` | `toElement`、`blend`、`cut` |
| `FlipPixels` | `element`、`axis`（`X` または `Y`） | `rect` |
| `RotatePixels` | `element`、`degrees`（時計回り） | `rect` |
| `ReplaceColor` | `element`、`from`、`to` | `rect` |
| `ReduceColors` | `elements`、`maxColors` | `palette`、`dithering` |

- `SetPixelMap` の `legend` は 1 文字と色を対応させ、`SetGrid` と同様に画像を文字の図で書けます。`null` を対応させた文字の画素は変更しません。
- `SetChipImage` で省略可能な項目に `null` を指定すると、既定に戻します。`pose` は全体を置き換え、書かなかった項目は既定値になります。
- `size` は 1、3、5、7 のいずれかです。既定は、`size` が 1、`filled`、`blend`、`cut`、`shareImages` が `false`、`rect` が画像全体です。
- 図形、消去、貼り付けが画像の外へ出た部分は描きません。読み取る範囲（`CopyPixels`、`FlipPixels`、`RotatePixels`、`ReplaceColor` の `rect` と `FillPixels` の `at`）が画像の外に出る場合はエラーとします。
- `RotatePixels` の `degrees` は 90、180、270 です。正方形でない範囲を 90 度または 270 度回すと、縦横の寸法が入れ替わります。範囲の左上を合わせて書き込み、元の範囲のうち覆われない部分は消去します。
- `DetachImage` は、`image` とアニメーションのキーが参照する他のチップ画像の要素画像を、すべて自分のものとして複製します。複製の ID は `{チップ画像 ID}_{番号}` とし、使われていない最小の番号を付けます。
- `ReduceColors` の `maxColors` は 1〜256、`dithering` は `None`（既定）、`Bayer2x2`、`Bayer4x4`、`Bayer8x8`、`FloydSteinberg` から選びます。

### 4.5 アニメーション

| 操作 | 必須項目 | 任意項目 |
| --- | --- | --- |
| `CreateAnimation` | `chipImage`、`id` | `name`、`memo`、`frameRate`、`durationFrames`、`tracks` |
| `SetAnimation` | `chipImage`、`id` | `name`、`memo`、`frameRate`、`durationFrames`、`allowTruncate` |
| `DuplicateAnimation` | `chipImage`、`id`、`to` | なし |
| `RenameAnimation` | `chipImage`、`id`、`to` | なし |
| `DeleteAnimation` | `chipImage`、`id` | なし |
| `SetKeys` | `chipImage`、`id`、`property`、`keys` | なし |
| `DeleteKeys` | `chipImage`、`id`、`property`、`frames` | なし |
| `MoveKeys` | `chipImage`、`id`、`property`、`frames`、`delta` | `copy`、`overwrite` |

`SetKeys` は、同じフレームのキーを置き換え、なければ追加します。`keys` の並び順は問いません。`property` はトラックの項目名、`value` の型はその項目に従います。

### 4.6 パレット

| 操作 | 必須項目 | 任意項目 |
| --- | --- | --- |
| `CreatePalette` | `id`、`maxColors` | `name`、`memo`、`colors`、`fromElements` |
| `SetPalette` | `id` | `name`、`memo`、`maxColors`、`colors` |
| `DuplicatePalette` | `id`、`to` | なし |
| `RenamePalette` | `id`、`to` | なし |
| `DeletePalette` | `id` | なし |

`colors` は、並び順を含む全色を置き換えます。各色は `{ "name": …, "color": … }` で指定し、`name` を省くと `Color000` から順に空いている名前を付けます。`fromElements` は、指定した要素画像の使用色から作ります。透明を先頭に、残りを画素数の多い順に並べ、`maxColors` を超えればエラーとします。`colors` と `fromElements` は同時に指定できません。

## 5. 応答

```json
{
	"type": "CommandResult",
	"formatVersion": 1,
	"success": false,
	"exitCode": 3,
	"command": "apply",
	"target": "forest_01",
	"data": null,
	"warnings": [],
	"errors": [
		{
			"code": "UNKNOWN_ID",
			"message": "属性 gras は存在しません。",
			"operation": 2,
			"file": "GridMaps/Layer_0.json",
			"cell": [0, 30],
			"value": { "kind": "attribute", "id": "gras" }
		}
	]
}
```

- `--json` を指定すると、成功でも失敗でも標準出力には JSON 1 個だけを書きます。進行状況とログは標準エラーへ書きます。
- 診断の `code` と `message` は必須です。`operation`（0 始まり）、`map`（`validate --all` の場合）、`file`（マップフォルダからの相対パス）、`cell`、`value` は、該当する場合だけ付けます。
- 変更に成功した場合、`data` には、書き込んだかどうかを示す `committed`、`changed`、`revision`、`createdFiles`、`modifiedFiles`、`deletedFiles`、`changedCells` を返します。`--dry-run` でも同じ項目を返します。
- `deploy` では、全出力ファイル（`outputFiles`）、出力対象の件数（`counts`）、アトラスの寸法と画像数（`atlas`）も返します。`--verify` では、比べた画像の枚数（`comparedImages`）を加えます。`render` では、出力寸法と実際に使った入力元を返します。
- `undo` と `redo` では、対象の世代（`generation`）と、残りの回数（`undoCount`、`redoCount`）を加えます。
- `changedCells` は、レイヤーの番号が変わっても同じレイヤーどうしで比べて数えます。`undo`、`redo`、`recover` では、同じ番号のレイヤーどうしで比べます。
- 終了コードを持たない警告は次のとおりです。`--strict` を付けると、これらもエラーとして扱います。

| 警告 | 意味 |
| --- | --- |
| `UNKNOWN_FILE` | 仕様にないファイルを無視した |
| `OUTPUT_NOT_FOUND` | 出力データがないため、制作データを描画した |
| `COLOR_PROFILE_IGNORED` | 取り込む PNG の ICC プロファイルまたはガンマを反映しない |
| `HISTORY_DISCARDED` | マップ ID の変更または削除で、保存履歴を破棄する |
| `HISTORY_NOT_KEPT` | 変更量が保存履歴の容量を超え、元に戻せない |

## 6. 終了コード

SpriteMaster と同じ番号体系とします。

| 番号 | 意味 | 主なエラーコード |
| --- | --- | --- |
| 0 | 成功。警告を含む場合もある | |
| 1 | 内部エラー、依存パッケージの不足 | `INTERNAL_ERROR`、`MISSING_DEPENDENCY` |
| 2 | コマンドまたは引数の誤り | `INVALID_ARGUMENT` |
| 3 | データまたは操作内容の誤り | `INVALID_JSON`、`UNSUPPORTED_VERSION`、`INVALID_VALUE`、`INVALID_ID`、`DUPLICATE_ID`、`UNKNOWN_ID`、`MISSING_FILE`、`REFERENCE_IN_USE`、`OUT_OF_RANGE`、`INVALID_IMAGE`、`COLOR_LIMIT_EXCEEDED`、`COLOR_NOT_IN_PALETTE`、`ATLAS_SIZE_EXCEEDED`、`STRICT_WARNING` |
| 4 | 入出力の失敗 | `READ_FAILED`、`WRITE_FAILED` |
| 5 | ロック中、または復旧が必要 | `SESSION_LOCKED`、`SESSION_BUSY`、`RECOVERY_REQUIRED` |
| 6 | 外部変更の検出 | `EXTERNAL_MODIFICATION` |
| 7 | 確認が必要 | `CONFIRMATION_REQUIRED` |
| 8 | 描画または画像の不一致 | `IMAGE_DIFFERENCE` |
| 130 | Ctrl＋C による中止 | `CANCELLED` |

複数のエラーがある場合は、最初のエラーに対応する番号を返します。Python を起動できない場合、起動ラッパーは 9009 を返します。

## 7. 確認と個別の許可

- `allowTruncate` と `allowClip` は、その操作だけを許可します。操作列の一部でも許可が足りなければ、全体を適用しません。
- `--confirm` は、`allowTruncate`、レイヤーの削除、`MoveKeys` の上書き、色数上限の引き下げ、キーが失われるアニメーションの短縮、既存のパレットの置き換え、マップの削除、新しい保存を失う自動復旧、出力先の管理外ファイルの置き換えなど、確認が必要な影響をまとめて承認します。`allowClip` の代わりにはなりません。
- 確認が必要な影響は、`--dry-run` でも警告として一覧で返します。
- `--confirm` でロックや外部変更を無視することはできません。出力先の変更だけは、[09-Deployment.md](09-Deployment.md) 第 7 章に従って承認できます。

## 8. GUI の機能との対応

| GUI の機能 | CLI |
| --- | --- |
| プロジェクト、マップの作成と管理 | `create-project`、`set-project`、`create`、`duplicate`、`rename`、`delete`、`SetMap` |
| レイヤーの管理と設定 | 第 4.1 節の操作 |
| セルの編集、コピーと貼り付け | 第 4.2 節の操作 |
| 属性の編集 | 第 4.3 節の操作 |
| ドット編集、減色、代表色 | 第 4.4 節の操作、`pixels`、`colors` |
| PNG とパレットの読み込み、書き出し | `import`、`export-palette` |
| アニメーションの編集と試し再生 | 第 4.5 節の操作、`render --animation` |
| パレットの編集 | 第 4.6 節の操作 |
| 通常プレビュー、1 ドット表示 | `render` |
| 検証、参照元の確認 | `validate`、`refs` |
| 保存履歴、自動復旧 | `history`、`undo`、`redo`、`autosaves`、`recover`、`discard-autosave` |
| デプロイ | `deploy` |
| AI の作業中の操作の停止 | `work` |

選択、表示倍率、パネル配置、編集中の Undo は GUI の表示や未保存の状態に属するため、CLI には設けません。機能を追加するときは、この表に対応するコマンドを必ず加えます。
