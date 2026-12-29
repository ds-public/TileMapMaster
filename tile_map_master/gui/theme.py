"""明るい配色と暗い配色。画面の色はここに置き、使う側は用途の名前で指定する。

色の組と部品の絵のコピー元: SpriteMaster sprite_master/gui/theme.py、check.png、down_dark.png、down_light.png
コミット: d9d0945
変更点: 使わない色を除いた。配色を選ぶまでは、EventSceneMaster と同じく Windows の設定に従う。

マップや絵の上に重ねる色（市松模様、選択範囲の枠、当たり判定など）は、配色で変えないため対象にしない。
"""

from pathlib import Path
from string import Template

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from ..adapters import settings

LIGHT, DARK = "light", "dark"
SCHEMES = {LIGHT: Qt.ColorScheme.Light, DARK: Qt.ColorScheme.Dark}

# 用途: (暗い配色, 明るい配色)
COLORS = dict(
    # 部品
    window=("#141922", "#E9EDF2"), panel=("#1E2733", "#F6F8FA"), field=("#101722", "#FFFFFF"),
    text=("#E4EAF2", "#1E2733"), weak=("#8997A9", "#5D6B7A"), title=("#66DFCC", "#0B6E66"),
    warning=("#FFB454", "#A04E00"), accent=("#48D9BE", "#0A7F74"),
    button=("#283548", "#DDE4EC"), button_edge=("#425268", "#A9B6C5"), hover=("#355263", "#BFDCE0"),
    off=("#1B2330", "#E6EAEF"), off_edge=("#2C3848", "#C9D1DA"), off_text=("#6F7D90", "#7A8694"),
    checked=("#145B59", "#BFE6E0"), selected=("#176A66", "#1B7F78"), selected_text=("#FFFFFF", "#FFFFFF"),
    check_edge=("#F2F7FC", "#5D6B7A"),
    splitter=("#3B485B", "#BCC7D3"), track=("#101722", "#DCE3EA"), handle=("#52657D", "#9AA9BA"),
    tip=("#283548", "#FFFFFF"), notice=("#FFCE65", "#6B4A00"),
    swatch_edge=("#66798F", "#5D6B7A"), chosen=("#FFCE65", "#D45500"),
    # キャンバス
    outside=("#1B2330", "#D6DCE4"), canvas=("#13181F", "#D6DCE4"), message=("#A8B6C5", "#3D4A58"),
    image_edge=("#8596AA", "#5D6B7A"),
    # レイヤーリストとタイムライン
    mark=("#9FB4C8", "#5D6B7A"), base=("#FFCE65", "#B85F00"), hidden=("#5D6B7D", "#8A97A6"),
    cells=("#101722", "#C3CDD8"), cell=("#1D2834", "#FAFBFD"), cell_five=("#273442", "#E6ECF2"),
    cell_head=("#305675", "#9CC9EC"), key=("#68E6CF", "#0A7F74"),
)

STYLE = Template("""
QWidget { font-size:13px; color:$text; background:$window; selection-background-color:$selected; selection-color:$selected_text; }
QSplitter::handle { background:$splitter; }
QScrollBar { background:$track; }
QScrollBar:vertical { width:12px; }
QScrollBar:horizontal { height:12px; }
QScrollBar::handle { background:$handle; border-radius:4px; min-height:18px; min-width:18px; }
QScrollBar::handle:hover { background:$accent; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QScrollBar::add-page, QScrollBar::sub-page { background:transparent; }
QWidget:disabled { color:$weak; }
QWidget#panel, QWidget#bar, QWidget#row, QWidget#panel QLabel, QWidget#panel QCheckBox { background:$panel; }
QWidget#panel { border-radius:6px; }
QLabel { padding:2px; }
QLabel#title { color:$title; font-weight:600; }
QLabel#warning { color:$warning; }
QPushButton, QLineEdit, QPlainTextEdit, QTabBar::tab, QSpinBox, QDoubleSpinBox, QComboBox {
    background:$button; border:1px solid $button_edge; border-radius:4px; padding:4px 6px; }
QComboBox::drop-down { border:0; width:18px; }
QComboBox::down-arrow { image:url("$down"); width:12px; height:12px; }
QCheckBox::indicator { width:13px; height:13px; border:1px solid $check_edge; border-radius:2px; background:$field; }
QCheckBox::indicator:hover, QCheckBox::indicator:focus { border-color:$accent; }
QCheckBox::indicator:checked { background:$selected; image:url("$check"); }
QCheckBox::indicator:disabled { border-color:$off_text; }
QPushButton:hover, QMenu::item:selected, QMenuBar::item:selected { background:$hover; }
QPushButton:checked, QTabBar::tab:selected { background:$checked; border-color:$accent; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color:$accent; }
QPushButton:disabled, QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    color:$off_text; background:$off; border-color:$off_edge; }
QListView, QListWidget { background:$field; border:1px solid $off_edge; }
QListView::item { padding:3px; }
QListView::item:selected { background:$selected; color:$selected_text; }
QToolTip { background:$tip; color:$notice; border:1px solid $button_edge; }
QLabel#tips { background:$tip; color:$text; border:1px solid $accent; padding:5px 8px; font-size:12px; font-weight:normal; }
""")

current = DARK


def code(name):
    """用途の名前から、今の配色の色を #RRGGBB で返す。"""
    return COLORS[name][current == LIGHT]


def color(name):
    return QColor(code(name))


def style():
    """主画面と、主画面を持たないダイアログに設定するスタイル。"""
    images = {name: Path(__file__).with_name(file).as_posix() for name, file in (("check", "check.png"), ("down", f"down_{current}.png"))}
    return STYLE.substitute({name: code(name) for name in COLORS}, **images)


def restore():
    """選んである配色にする。選んでいなければ、Windows の設定に従う。どちらかわからなければ、暗くする。

    窓の枠や、スタイルを指定していない部品は Qt の配色に従うため、そちらも揃える。
    """
    global current
    hints, name = QApplication.styleHints(), settings.theme()
    if name:
        hints.setColorScheme(SCHEMES[name])
        current = name
    else:
        hints.unsetColorScheme()
        current = LIGHT if hints.colorScheme() == Qt.ColorScheme.Light else DARK
