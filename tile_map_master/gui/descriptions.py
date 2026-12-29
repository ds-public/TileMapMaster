"""部品の働きの説明。使えない理由や、選択中の項目の ID と説明は、各画面が toolTip に入れる。"""

from PySide6.QtWidgets import QPushButton

from .tips import BUTTONS, about

WHEEL = "絵の上でホイールを回しても変えられます"
COLOR = "#AARRGGBB または #RRGGBB で指定します"
SEARCH = "名前、ID、説明のどれかに、入力した文字を含むものだけを示します"
MEMO = "人間と AI が内容を理解するための説明です。ゲームの動作には影響しません"


def describe(window):
    """主画面の部品に、まとめて付ける。"""
    layers, attributes, bar = window.layer_settings, window.attribute_settings, window.player
    studio = window.studio
    chip, line = studio.settings, studio.timeline
    for widgets, texts in (
            (window.home.map_buttons, dict(
                open_map="選んだマップを開きます", create_map="マップを新しく作ります", duplicate_map="選んだマップを複製します",
                rename_map="選んだマップの ID を変えます", delete_map="選んだマップを削除します")),
            (window.tool_buttons, dict(
                pen="選んだ属性を、クリックかドラッグで置きます", erase="クリックかドラッグで、セルを空にします",
                rect="ドラッグした範囲に、選んだ属性を敷き詰めます", fill="つながった同じ属性のセルを、選んだ属性に変えます",
                select="ドラッグで範囲を選びます。選んだ範囲は、移動とコピーができます")),
            (window.checks, dict(show_grid="セルの境目に線を表示します", show_collision="当たり判定の形を重ねて表示します")),
            (window.attribute_buttons, dict(
                create="属性を新しく作ります", duplicate="選んだ属性を複製します", rename="選んだ属性の ID を変えます",
                delete="選んだ属性を削除します")),
            (studio.tool_buttons, dict(
                pen="選んだ色で描きます", erase="透明にします", pick="絵の色を拾います", fill="つながった同じ色を、選んだ色に変えます",
                line="ドラッグで直線を引きます", rect="ドラッグで矩形を描きます", ellipse="ドラッグで楕円を描きます",
                select="ドラッグで範囲を選びます。選んだ範囲は、移動とコピーができます")),
            (studio.checks, dict(filled="矩形と楕円の中も塗ります", grid="ドットの境目に線を表示します")),
            (chip.flags, dict(flipX="左右を反転した姿を、初期姿勢にします", flipY="上下を反転した姿を、初期姿勢にします",
                              visible="オフにすると、初期姿勢では表示しません")),
            (studio.buttons, dict(
                manage_palettes=BUTTONS["管理…"], duplicate_element="選んだ要素画像を複製します", rename_element="選んだ要素画像の ID を変えます",
                delete_element="選んだ要素画像を削除します", import_png="PNG を、編集中の画像に取り込みます",
                create_chip="チップ画像を新しく作ります", duplicate_chip="選んだチップ画像を複製します",
                rename_chip="選んだチップ画像の ID を変えます", delete_chip="選んだチップ画像を削除します"))):
        for name, text in texts.items():
            about(widgets[name], text)
    for widget, text in (
            (window.tabs, "開いているマップです。● は未保存の変更があることを示します"),
            (window.home.maps, "ダブルクリックすると、マップを開きます"),
            (window.zoom_box, f"表示倍率を選びます。{WHEEL}"), (window.warning_button, "マップの警告を一覧で示します"),
            (window.add_button, "レイヤーを追加します"), (window.delete_button, "選んだレイヤーを削除します"),
            (window.resize_button, "選んだレイヤーの縦横のセル数を変えます"),
            (layers.memo, MEMO), (layers.mode, "表示する位置の決め方を選びます"),
            (attributes.memo, MEMO), (attributes.shape, "当たり判定の形を選びます"),
            (attributes.numbers, "当たり判定の座標です。図の上でも変えられます"),
            (attributes.strings, "ゲームで使う文字列です。ダブルクリックで書き換えます"),
            (window.attributes.search, SEARCH), (window.chips.search, SEARCH), (studio.elements.search, SEARCH), (studio.chips.search, SEARCH),
            (window.sheet_button, "すべてのチップ画像を、縦横に並べて表示します"),
            (window.scope, "選択レイヤーを編集するか、全レイヤーをまとめて見るかを選びます"),
            (bar.view, "「1 ドット」は、1 チップを 1 ドットで表します"), (bar.zoom, f"ゲーム画面の大きさを選びます。「全体」は、できるだけ大きく示します。{WHEEL}"),
            (bar.speed, "矢印キーと WASD でカメラを動かす速さです"), (bar.grid, "セルの境目に線を表示します"),
            (bar.map, "右上に、マップ全体と、表示している範囲を示します"),
            (bar.play, "アニメーションと自動のスクロールを、再生または一時停止します"), (bar.sizes, "ゲーム画面の寸法を、よく使うものから選びます"),
            (studio.palette_box, "この画像に使うパレットを選びます"), (studio.mode_box, "パレットにない色の扱いを選びます"), (chip.memo, MEMO), (chip.rotation, "初期姿勢の回転を選びます"),
            (chip.color, f"絵に掛け合わせる色です。{COLOR}"), (chip.manual, "全体マップと 1 ドット表示に使う色の決め方を選びます"),
            (studio.size_box, "ペンと消しゴムの太さを選びます"), (studio.zoom_box, f"表示倍率を選びます。{WHEEL}"),
            (studio.elements.view, "選ぶと、その要素画像を編集します"), (studio.chips.view, "選ぶと、そのチップ画像を編集します"),
            (line.names, "編集するアニメーションを選びます"),
            (line.play_button, "アニメーションを、試し再生または一時停止します"),
            (line.images, "このフレームから使う画像を選びます"), (line.angles, "このフレームからの回転を選びます"),
            (line.flags, "このフレームからの、オンとオフを選びます"), (line.color, f"このフレームから絵に掛け合わせる色です。{COLOR}"),
            (line.add_button, "選んだ項目の、今のフレームにキーを加えます"), (line.delete_button, "選んだキーを削除します")):
        about(widget, text)
    for slider, text in zip((slider for slider, _ in studio.editor.boxes), (
            "赤", "緑", "青", "不透明度。0 で透明になります", "色相", "彩度", "明度")):
        about(slider, text)
    for button in attributes.findChildren(QPushButton):
        about(button, {"追加": "文字列を末尾に加えます", "削除": "選んだ文字列を削除します", "上へ": "選んだ文字列を、1 つ上へ移します",
                       "下へ": "選んだ文字列を、1 つ下へ移します"}[button.text()])
