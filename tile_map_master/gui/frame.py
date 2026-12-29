"""主画面の組み立てと、表示の更新。"""

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPushButton, QSplitter,
    QStackedWidget, QTabBar, QTabWidget, QVBoxLayout, QWidget)

from .. import VERSION
from ..adapters import settings
from ..core.rendering import ZOOMS
from . import theme
from .attributes import AttributeSettings, Catalog
from .canvas import TOOLS, Canvas
from .descriptions import describe
from .drawing import LABELS, PIXEL_TOOLS
from .help import open_page
from .home import Home
from .layers import LayerList, LayerSettings
from .preview import PreviewWindow
from .studio import Studio, scrolled
from .tips import SWITCH, Tips, attach
from .widgets import Flow, Memo, panel, quiet

COLORS = (4, 16, 64, 256)
TURNS = (("flip_x", "左右反転", dict(axis="X")), ("flip_y", "上下反転", dict(axis="Y")),
         ("turn_right", "右へ 90 度回転", dict(degrees=90)), ("turn_left", "左へ 90 度回転", dict(degrees=270)))


class Frame(QMainWindow):
    """操作の処理は、派生先の Window が持つ。"""

    def build(self):
        self.setWindowTitle(f"TileMapMaster {VERSION}")
        area = self.screen().availableGeometry().size()
        self.resize(QSize(1600, 900).boundedTo(area))
        if area.width() <= 1600 or area.height() <= 900:
            # 収まらない画面では、枠のはみ出しも避けるため最大化する。
            self.setWindowState(Qt.WindowState.WindowMaximized)
        placed = settings.load().get("window")
        if isinstance(placed, str):
            # 以前の配置。画面の構成が変わっていれば、Qt が見える位置へ直す。
            self.restoreGeometry(QByteArray.fromBase64(placed.encode()))
        # 既定の Windows 11 の部品は余白が広く、狭い欄の数字が隠れる。
        if QApplication.style().name() != "fusion":
            QApplication.setStyle("Fusion")
        theme.restore()
        self.setStyleSheet(theme.style())
        Tips.set_enabled(settings.tips())
        # Windows の設定に従っている間は、その変更にも合わせる。
        QApplication.styleHints().colorSchemeChanged.connect(self.show_theme, Qt.ConnectionType.QueuedConnection)
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(8, 4, 8, 4)
        self.tabs = QTabBar(tabsClosable=True, expanding=False, usesScrollButtons=True, drawBase=False)
        self.tabs.addTab("マップ一覧")
        self.tabs.setTabButton(0, QTabBar.ButtonPosition.RightSide, None)
        self.tabs.currentChanged.connect(self.show_tab)
        self.tabs.tabCloseRequested.connect(lambda place: self.guard(lambda: self.close_tab(self.opened[place - 1])))
        layout.addWidget(self.tabs)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.home = Home()
        self.home.requested.connect(lambda name: self.guard(getattr(self, name)))
        self.home.map_chosen.connect(lambda name: self.guard(lambda: self.open_map(name)))
        self.pages.addWidget(self.home)
        columns = QSplitter(Qt.Orientation.Horizontal, childrenCollapsible=False)
        self.columns = columns
        self.pages.addWidget(columns)
        self.studio = Studio(self)
        self.pages.addWidget(self.studio)
        for part in (self.build_left(), self.build_center(), self.build_right()):
            columns.addWidget(part)
        columns.setSizes([290, 980, 310])
        columns.setStretchFactor(0, 0)
        columns.setStretchFactor(1, 1)
        columns.setStretchFactor(2, 0)
        self.cell_label, self.zoom_label, self.lock_label, self.output_label = (QLabel() for _ in range(4))
        self.warning_button = QPushButton()
        self.warning_button.clicked.connect(lambda: self.guard(self.show_warnings))
        for item in (self.cell_label, self.zoom_label, self.lock_label, self.output_label,
                     self.warning_button):
            self.statusBar().addPermanentWidget(item)
        self.player = PreviewWindow(self)
        self.preview = self.player.canvas
        self.tips_box = QCheckBox("TIPS", checked=Tips.enabled, focusPolicy=Qt.FocusPolicy.NoFocus, toolTip=SWITCH)
        self.tips_box.clicked.connect(self.set_tips)
        self.statusBar().addPermanentWidget(self.tips_box)
        self.build_menus()
        describe(self)
        for part in (self.layer_settings, self.attribute_settings, self.studio.settings, self.studio.timeline):
            for field in part.findChildren(QLineEdit):
                # 入力中の値は確定するまで反映されないが、そのまま保存できるようにする。
                field.textEdited.connect(lambda: self.actions_["save"].setEnabled(True))
            for field in part.findChildren(Memo):
                field.textChanged.connect(lambda field=field: field.hasFocus() and self.actions_["save"].setEnabled(True))

    def build_left(self):
        box, layout = panel("レイヤー（上が奥）")
        self.layers = LayerList()
        self.layers.selected.connect(self.select_layer)
        self.layers.toggled.connect(self.toggle_layer)
        self.layers.based.connect(lambda number: self.perform([dict(op="SetBaseLayer", layer=number)], "基準レイヤー"))
        self.layers.moved.connect(lambda number, to: self.perform([dict(op="MoveLayer", layer=number, to=to)], "レイヤーの並べ替え"))
        layout.addWidget(self.layers)
        line = QHBoxLayout()
        self.add_button, self.delete_button, self.resize_button = (QPushButton(text) for text in ("追加", "削除", "リサイズ"))
        for button, run in ((self.add_button, self.add_layer), (self.delete_button, self.delete_layer),
                            (self.resize_button, self.resize_layer)):
            button.clicked.connect(lambda _, run=run: self.guard(run))
            line.addWidget(button)
        layout.addLayout(line)
        layout.addWidget(QLabel("選択レイヤーの設定", objectName="title"))
        self.layer_settings = LayerSettings()
        self.layer_settings.changed.connect(
            lambda items: self.perform([dict(op="SetLayer", layer=self.tab.layer) | items], "レイヤーの設定"))
        layout.addWidget(self.layer_settings)
        layout.addStretch(1)
        return scrolled(box, 270)

    def build_center(self):
        box = QWidget(objectName="panel")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(8, 8, 8, 8)
        self.canvas = Canvas(self)
        tools = Flow()
        self.scope = QComboBox()
        self.scope.addItems(["選択レイヤー", "全レイヤー"])
        self.scope.activated.connect(lambda place: self.set_whole(bool(place)))
        tools.add(self.scope)
        self.tool_buttons = {}
        for name, (text, key) in TOOLS.items():
            button = self.tool_buttons[name] = QPushButton(f"{text}  {key}", checkable=True, autoExclusive=True)
            button.clicked.connect(lambda _, name=name: self.set_tool(name))
            tools.add(button)
        self.tool_buttons["pen"].setChecked(True)
        self.zoom_box = QComboBox()
        self.zoom_box.addItems([f"{zoom}%" for zoom in ZOOMS])
        self.zoom_box.activated.connect(lambda place: self.canvas.set_zoom(ZOOMS[place]))
        fit = QPushButton("全体を表示")
        fit.clicked.connect(self.canvas.fit)
        tools.add(self.zoom_box, fit)
        self.checks = {}
        for name, text, tip in (("show_grid", "グリッド", ""), ("show_collision", "コリジョン", ""),
                                ("show_others", "他のレイヤー", "左上をそろえて、奥に薄く表示します"),
                                ("skip_empty", "空セルを無視", "貼り付けるとき、コピー元が空のセルでは元の配置を残します")):
            check = self.checks[name] = QCheckBox(text, checked=getattr(self.canvas, name))
            check.setToolTip(tip)
            check.toggled.connect(lambda on, name=name: self.set_option(name, on))
            tools.add(check)
        layout.addWidget(tools)
        layout.addWidget(self.canvas, 1)
        self.canvas.hovered.connect(self.show_cell)
        self.canvas.zoomed.connect(self.show_zoom)
        self.canvas.picked.connect(self.pick_attribute)
        return box

    def build_right(self):
        split = QSplitter(Qt.Orientation.Vertical, childrenCollapsible=False)
        split.setMinimumWidth(290)
        box, layout = panel("配置するもの")
        self.catalogs = QTabWidget()
        self.attributes = Catalog(self.canvas.tile, "空セル（消去）")
        self.attributes.chosen.connect(self.choose_attribute)
        self.attributes.opened.connect(lambda name: name and self.edit_chip(self.tab.session.data.attributes[name]["chipImage"]))
        self.chips = Catalog(self.chip_tile)
        self.chips.chosen.connect(lambda name: self.tab.choose_chip(name))
        self.chips.opened.connect(self.edit_chip)
        for catalog in (self.attributes, self.chips):
            catalog.view.setToolTip("ダブルクリックすると、チップ画像を画像モードで開きます")
        self.catalogs.addTab(self.attributes, "属性")
        self.catalogs.addTab(self.chips, "チップ画像")
        self.sheet_button = QPushButton("チップのプレビュー")
        self.sheet_button.clicked.connect(lambda: self.guard(self.show_sheet))
        self.catalogs.setCornerWidget(self.sheet_button)
        layout.addWidget(self.catalogs, 1)
        line = QHBoxLayout()
        self.attribute_buttons = {}
        for name, text in (("create", "作成"), ("duplicate", "複製"), ("rename", "ID 変更"), ("delete", "削除")):
            button = self.attribute_buttons[name] = QPushButton(text)
            button.clicked.connect(lambda _, name=name: self.guard(getattr(self, f"{name}_attribute")))
            line.addWidget(button)
        layout.addLayout(line)
        split.addWidget(box)
        box, layout = panel("選択した属性の設定")
        self.attribute_settings = AttributeSettings()
        self.attribute_settings.changed.connect(
            lambda items: self.perform([dict(op="SetAttribute", id=self.tab.attribute) | items], "属性の設定"))
        layout.addWidget(self.attribute_settings)
        layout.addStretch(1)
        split.addWidget(scrolled(box, 290))
        split.setSizes([380, 440])
        return split

    def build_menus(self):
        """名前、表示、キー、処理。使える条件は update_actions で決める。"""
        menus = (
            ("ファイル", (
                ("open", "プロジェクトを開く…", "Ctrl+O", self.open),
                ("create_map", "マップを新規作成…", "Ctrl+N", self.create_map),
                None,
                ("save", "保存", "Ctrl+S", self.save),
                ("save_all", "すべて保存", "Ctrl+Alt+S", self.save_all),
                None,
                ("close_map", "タブを閉じる", "Ctrl+W", lambda: self.close_tab(self.tab)),
                ("quit", "終了", "", lambda: QTimer.singleShot(0, self.close)))),
            ("編集", (
                ("undo", "元に戻す", "Ctrl+Z", self.undo),
                ("redo", "やり直す", "Ctrl+Y", self.redo),
                None,
                ("cut", "切り取り", "Ctrl+X", self.cut),
                ("copy", "コピー", "Ctrl+C", self.copy),
                ("paste", "貼り付け", "Ctrl+V", self.paste),
                ("clear", "選択範囲を空にする", "Delete", self.clear),
                ("select_all", "すべて選択", "Ctrl+A", self.select_all),
                ("deselect", "選択を解除", "Ctrl+D", self.deselect),
                None,
                ("map_settings", "マップの設定…", "", self.map_settings))),
            ("ツール", tuple((f"tool_{name}", text, key, lambda name=name: self.set_tool(name))
                          for name, (text, key) in PIXEL_TOOLS.items())),
            ("画像", (
                ("import_png", "PNG の取り込み…", "", self.studio.import_png),
                ("reduce_colors", "減色…", "", self.studio.reduce_colors),
                ("replace_color", "色の置換…", "", self.studio.replace_color),
                None,
                *((name, text, "", lambda text=text, options=options: self.studio.transform(text, **options))
                  for name, text, options in TURNS),
                None,
                ("detach", "独立化", "", self.studio.detach),
                ("manage_palettes", "パレットの管理…", "", self.studio.manage_palettes))),
            ("表示", (
                ("mode_map", "マップ", "F1", lambda: self.set_mode("map")),
                ("mode_image", "画像", "F2", lambda: self.set_mode("image")),
                None,
                ("preview", "プレビュー…", "F3", self.show_preview))),
            ("管理", (
                ("deploy", "デプロイ…", "Ctrl+Shift+D", self.deploy),
                None,
                ("validate", "マップを検証…", "", self.validate),
                ("validate_all", "すべてのマップを検証…", "", self.validate_all),
                ("find_uses", "参照元を調べる…", "", self.find_uses),
                None,
                ("show_history", "保存履歴…", "", self.show_history),
                ("show_recovery", "自動復旧…", "", lambda: self.show_recovery(False)),
                None,
                ("edit_settings", "個人設定…", "", self.edit_settings))),
            ("ヘルプ", (
                ("manual", "マニュアル", "", lambda: open_page("Manual/index.html")),
                ("trouble", "困ったとき", "", lambda: open_page("Manual/trouble.html")),
                ("release_note", "リリースノート", "", lambda: open_page("ReleaseNote/index.html")))))
        self.actions_ = {}
        modes = QActionGroup(self)
        for title, items in menus:
            menu = self.menuBar().addMenu(title)
            menu.setToolTipsVisible(True)
            for item in items:
                if item is None:
                    menu.addSeparator()
                    continue
                name, text, key, run = item
                action = self.actions_[name] = QAction(text, self)
                action.setShortcut(QKeySequence(key))
                action.triggered.connect(lambda _, run=run: self.guard(run))
                menu.addAction(action)
                if name.startswith("mode_"):
                    action.setCheckable(True)
                    modes.addAction(action)
                if name == "save_all":
                    menu.addSeparator()
                    self.add_backups(menu.addMenu("バックアップ間隔"))
            if title == "表示":
                menu.addSeparator()
                self.add_looks(menu)
        self.shortcuts = {}
        # 参照を残さないと、Python 側の後始末でボタンごと消える。
        self.corner = corner = QWidget()
        line = QHBoxLayout(corner)
        line.setContentsMargins(0, 2, 8, 2)
        for name, text in (("undo", "元に戻す"), ("redo", "やり直す"), ("save", "保存"), ("deploy", "デプロイ"), (None, ""), ("mode_map", "F1 マップ"),
                           ("mode_image", "F2 画像"), (None, ""), ("preview", "F3 プレビュー")):
            if name is None:
                line.addSpacing(16)
                continue
            action = self.actions_[name]
            button = self.shortcuts[name] = QPushButton(text, checkable=action.isCheckable())
            button.clicked.connect(lambda _, action=action: (action.trigger(), self.update_actions()))
            line.addWidget(button)
        self.menuBar().setCornerWidget(corner)

    def add_looks(self, menu):
        """配色と TIPS。マップを開いていなくても使える。"""
        self.themes, group = {}, QActionGroup(menu)
        for name, text, tip in ((theme.LIGHT, "ライトモード", "明るい配色にします"), (theme.DARK, "ダークモード", "暗い配色にします")):
            action = self.themes[name] = group.addAction(menu.addAction(text))
            action.setCheckable(True)
            action.setToolTip(tip)
            action.triggered.connect(lambda _, name=name: self.set_theme(name))
        self.themes[theme.current].setChecked(True)
        menu.addSeparator()
        self.tips_action = menu.addAction("TIPS を表示")
        self.tips_action.setCheckable(True)
        self.tips_action.setChecked(Tips.enabled)
        self.tips_action.setToolTip(SWITCH)
        self.tips_action.triggered.connect(self.set_tips)

    def set_theme(self, name):
        settings.save(theme=name)
        self.show_theme()

    def show_theme(self):
        """今の配色を画面に反映する。開いているダイアログにも伝わる。"""
        before = theme.current
        theme.restore()
        self.themes[theme.current].setChecked(True)
        if theme.current != before:
            self.setStyleSheet(theme.style())

    def set_tips(self, on):
        settings.save(tips=on)
        Tips.set_enabled(on)
        self.tips_box.setChecked(on)
        self.tips_action.setChecked(on)

    def showEvent(self, event):
        super().showEvent(event)
        attach(self)

    def add_backups(self, menu):
        """自動退避の間隔を選ぶメニュー。選択中の印は apply_settings で付ける。"""
        menu.setToolTipsVisible(True)
        self.backups, group = {}, QActionGroup(menu)
        for minutes in settings.BACKUPS:
            action = self.backups[minutes] = group.addAction(menu.addAction(f"{minutes} 分" if minutes else "無し"))
            action.setCheckable(True)
            action.setToolTip(f"保存していない変更があれば、{minutes} 分ごとに退避します" if minutes else
                              "退避しません。プロジェクトを開いた直後に、復元するかも尋ねません")
            action.triggered.connect(lambda _, minutes=minutes: self.guard(lambda: self.set_backup(minutes)))

    # ---- 表示の更新

    def refresh(self):
        """選択中のマップに合わせて、全体の表示を更新する。"""
        if self.tab and self.mode == "image":
            self.tab.fit()
            self.studio.refresh()
        elif self.tab:
            tab, data = self.tab, self.tab.session.data
            if tab.origin is None:
                tab.origin = [0, 0]
                # 画面の配置が決まってから合わせる。
                QTimer.singleShot(0, lambda: self.canvas.fit() if self.tab is tab else None)
            self.layers.show_layers(data, tab.layer, tab.hidden)
            self.layer_settings.show_layer(tab.layer, data.layers[tab.layer], tab.layer == data.definition["baseLayer"]["number"])
            self.canvas.prepare()
            self.attributes.show_items(data.attributes, self.canvas.key, tab.attribute)
            self.chips.show_items({name: chip.definition for name, chip in data.chips.items()}, data.chips, tab.chip)
            self.show_attribute()
            self.scope.setCurrentIndex(tab.whole)
            self.show_zoom()
            self.canvas.update()
        self.player.refresh()
        if self.tab is None:
            # 閉じたマップの項目を、後から描こうとしないようにする。
            self.attributes.show_items({}, None, None)
            self.chips.show_items({}, None, None)
            self.studio.chips.show_items({}, None, None)
            self.studio.elements.show_items({}, None, None)
        self.update_actions()
        self.update_status()

    def show_attribute(self):
        name = self.tab.attribute
        self.attribute_settings.setVisible(name is not None)
        if name is not None:
            data = self.tab.session.data
            definition = data.attributes[name]
            self.attribute_settings.show_attribute(name, definition, data.chips, self.chip_tile(definition["chipImage"]),
                                                   data.definition["chipSize"])

    def show_cell(self, cell):
        self.cell_label.setText("セル ({}, {})".format(*cell) if cell else "")

    def show_zoom(self):
        if self.tab and self.mode != "image":
            with quiet(self.zoom_box):
                self.zoom_box.setCurrentIndex(ZOOMS.index(self.tab.zoom))
            self.zoom_label.setText(f"{self.tab.zoom}%")

    def update_status(self):
        self.lock_label.setText("" if not self.space else "AI の作業中" if self.work_lock.suspended else "編集中" if self.space.holding else "閲覧中")
        for place, tab in enumerate(self.opened, 1):
            self.tabs.setTabText(place, ("● " if tab.session.dirty else "") + tab.session.name)
        state = self.output_state() if self.tab else None
        self.output_label.setText("" if not state else "出力は最新" if state["upToDate"] else "出力が古い" if state["exists"]
                                  else "未出力")
        self.output_label.setToolTip("保存済みの制作データと、前回のデプロイを比べた結果です")
        self.show_source()
        count = len(self.tab.session.data.warnings) if self.tab else 0
        self.warning_button.setVisible(bool(self.tab))
        self.warning_button.setText(f"警告 {count} 件")
        self.warning_button.setEnabled(bool(count))
        if not self.tab:
            self.zoom_label.clear()
            self.cell_label.clear()

    def update_actions(self):
        """使えない操作を無効にし、理由を示す。"""
        tab = self.tab
        session = tab.session if tab else None
        placing = tab is not None and self.mode == "map"
        mapping = placing and not tab.whole
        watching = "全レイヤーの表示中は編集できません"
        drawing = tab is not None and self.mode == "image"
        pixels = drawing and tab.element
        none = "マップを開いてください"
        layers = len(session.data.layers) if tab else 0
        rules = dict(
            create_map=(self.space, "プロジェクトを開いてください"), save=(tab and session.dirty, "未保存の変更がありません"),
            save_all=(any(t.session.dirty for t in self.opened), "未保存の変更がありません"), close_map=(tab, none),
            undo=(tab and session.undo_stack, "元に戻せる操作がありません"), redo=(tab and session.redo_stack, "やり直せる操作がありません"),
            paste=(mapping and self.clipboard, "コピーした配置がありません"), map_settings=(tab, none), mode_map=(tab, none),
            mode_image=(tab, none), preview=(tab, none),
            select_all=(mapping or pixels, watching if placing else "マップモードと画像モードで使います"))
        for name in ("deploy", "validate", "find_uses"):
            rules[name] = tab, none
        for name in ("validate_all", "show_history", "show_recovery"):
            rules[name] = self.space, "プロジェクトを開いてください"
        if drawing:
            rules["paste"] = pixels, "チップ画像がありません"
        for name in ("cut", "copy", "clear", "deselect"):
            chosen = mapping and tab.selection or pixels and (tab.marquee or self.studio.canvas.floating)
            rules[name] = chosen, "範囲を選択してください"
        if placing and tab.whole:
            for name in ("cut", "copy", "paste", "clear", "deselect"):
                rules[name] = False, watching
        if pixels:
            # 画像では、範囲を選んでいなければ全体をコピーする。
            rules["copy"] = True, ""
            rules["clear"] = rules["clear"][0] or self.studio.timeline.table.chosen, "範囲かキーを選択してください"
        for name in PIXEL_TOOLS:
            usable = mapping and name in TOOLS or pixels
            rules[f"tool_{name}"] = usable, "画像モードで使います" if placing and name not in TOOLS else \
                watching if placing else "マップモードと画像モードで使います"
            self.actions_[f"tool_{name}"].setText(TOOLS[name][0] if placing and name in TOOLS else LABELS[name])
        foreign = pixels and any("chipImage" in image for image in self.studio.images())
        for name in ("import_png", "reduce_colors", "replace_color", "detach", "manage_palettes", *(item[0] for item in TURNS)):
            rules[name] = pixels, "画像モードで使います"
        rules["manage_palettes"] = drawing, "画像モードで使います"
        if pixels:
            rules["detach"] = foreign, "他のチップ画像から借りている画像はありません"
        for name, stack in (("undo", "undo_stack"), ("redo", "redo_stack")):
            labels = getattr(session, stack) if tab else []
            text = dict(undo="元に戻す", redo="やり直す")[name]
            self.actions_[name].setText(f"{text}: {labels[-1].label}" if labels else text)
        for name, (ready, reason) in rules.items():
            action = self.actions_[name]
            action.setEnabled(bool(ready))
            action.setToolTip(action.text() if ready else reason)
            if name in self.shortcuts:
                self.shortcuts[name].setEnabled(bool(ready))
                self.shortcuts[name].setToolTip(f"{action.text()}  {action.shortcut().toString()}" if ready else reason)
        for widget in (*self.tool_buttons.values(), self.checks["show_others"], self.checks["skip_empty"]):
            widget.setEnabled(mapping or not placing)
        self.scope.setToolTip("ゲームと同じ位置に重ねます。カメラは原点、時刻は 0 です" if placing and tab.whole else "")
        for name in ("map", "image"):
            for item in (self.actions_[f"mode_{name}"], self.shortcuts[f"mode_{name}"]):
                item.setChecked(self.mode == name)
        chosen = tab is not None and tab.attribute is not None
        for button, ready, reason in (
                (self.add_button, layers < 8, "レイヤーは 8 枚までです"),
                (self.delete_button, layers > 1, "最後のレイヤーは削除できません"),
                (self.sheet_button, tab and session.data.chips, "チップ画像がありません"),
                (self.attribute_buttons["create"], tab and session.data.chips, "チップ画像がありません"),
                *((self.attribute_buttons[name], chosen, "属性を選んでください") for name in ("duplicate", "rename", "delete"))):
            button.setEnabled(bool(ready))
            button.setToolTip("" if ready else reason)
        self.studio.update_buttons()
