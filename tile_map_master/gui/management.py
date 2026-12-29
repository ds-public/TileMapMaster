"""主画面の管理機能。デプロイ、出力データの表示、保存履歴、自動復旧、検証、該当箇所への移動、個人設定。"""

from dataclasses import dataclass, field
from datetime import datetime
import re

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit

from ..adapters import autosaves, locking, runtime, settings
from ..adapters.locking import access
from ..application import deploying, managing, queries
from ..application.saving import reading
from ..application.session import whole
from ..core.colors import canonical
from ..core.problem import Problem, Problems
from .dialogs import DeployDialog, Listing
from .state import Job, describe
from .widgets import Number, identity, named

COMMANDS = dict(save="保存", apply="一括操作", recover="復元")
COMMANDS["import"] = "取り込み"
KINDS = dict(attribute="属性", chipImage="チップ画像", element="要素画像", palette="パレット")


@dataclass
class Spot:
    """一覧に示す場所。Problem と同じように扱える。"""

    message: str
    place: dict = field(default_factory=dict)
    code: str = ""


def local(text):
    """ISO 8601 の日時を、この PC の時刻で示す。"""
    try:
        return datetime.fromisoformat(text).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return text


class Management:
    """Window に組み込む操作。"""

    def choose(self, title, texts, buttons, note="", close="閉じる", allowed=lambda button, row: ""):
        """一覧を示し、(押したボタンの番号, 選んだ行) を返す。閉じた場合は None。"""
        dialog = Listing(self, title, texts, buttons, note, close, allowed)
        return dialog.chosen if self.open_dialog(dialog) else None

    # ---- デプロイと出力データ

    def deploy(self):
        self.commit_editing()
        tab, project = self.tab, self.space.project
        name = tab.session.name
        if tab.session.dirty:
            text = f"{name} に未保存の変更があります。デプロイするのは保存済みの内容です。"
            if self.hold(lambda: self.ask("デプロイ", text, ["保存して続ける", "中止"])) or not self.save_tabs([tab]):
                return

        def plan(mode):
            warnings = []
            try:
                result = self.work("出力する内容を確かめています…", lambda: deploying.deploy(
                    project, name, warnings, mode, dry_run=True), True)
            except (Problem, Problems) as exc:
                failed.append(exc)
                return None
            foreign[:] = [file for w in warnings if w.code == "EXTERNAL_MODIFICATION" for file in w.place["value"]["files"]]
            texts = [describe(w) for w in warnings if w.code != "EXTERNAL_MODIFICATION"]
            if foreign:
                texts.insert(0, f"出力先に、記録のないファイルか変更されたファイルが {len(foreign)} 件あります。")
            return result, texts

        failed, foreign = [], []
        dialog = DeployDialog(self, name, plan)
        if failed:
            dialog.deleteLater()
            raise failed[0]
        if not self.open_dialog(dialog):
            return
        if foreign:
            listed = "\n".join(foreign[:10]) + (f"\nほか {len(foreign) - 10} 件" if len(foreign) > 10 else "")
            if self.hold(lambda: self.ask("出力先の上書き", "次のファイルを置き換えるか、削除します。元に戻せません。\n" + listed,
                                          ["置き換えてデプロイ", "キャンセル"])):
                return
        mode, verify, expected = dialog.mode.currentData(), dialog.verify.isChecked(), dialog.result_["revision"]
        result = self.work(f"{name} をデプロイしています…", lambda: deploying.deploy(
            project, name, [], mode, verify=verify, confirm=bool(foreign), expected=expected, held=self.space.holding), True)
        tab.session.numbered()
        text = f"{name} をデプロイしました" if result["changed"] else f"{name} の出力は最新です。変更はありません"
        self.notify(text + (f"（{result['comparedImages']} 枚を描き比べ、すべて一致）" if verify else ""))
        self.update_status()
        self.load_output()

    def set_source(self, source):
        """プレビューの入力元を切り替える。選び直すと、出力データを読み直す。"""
        self.tab.source, self.tab.output = source, None
        self.load_output()

    def load_output(self):
        """必要なら出力データを読み込み、プレビューを更新する。"""
        tab = self.tab
        if tab and self.player.isVisible() and tab.source == "deployed":
            if self.busy or self.asking:
                QTimer.singleShot(100, self.load_output)
                return
            stamp = self.space.state()
            if tab.output is None or tab.output[0] != stamp:
                tab.output = stamp, *self.read_output(tab.session)
        self.show_source()
        self.preview.update()

    def read_output(self, session):
        """(Scene または None, 読み込めない理由)。"""
        def read():
            with access(self.space.project.root):
                files = runtime.files(session.folder, session.name)
            return None if files is None else runtime.load(files, f"Output/{session.name}/")
        try:
            return self.work("出力データを読み込んでいます…", read), ""
        except (Problem, Problems) as exc:
            return None, describe(exc.items[0] if isinstance(exc, Problems) else exc)

    def output_state(self):
        session = self.tab.session
        return runtime.status(session.folder, session.name, session.saved.revision)

    def show_source(self):
        """プレビューの入力元についての注意を、プレビューの窓の上に示す。"""
        tab, text = self.tab, ""
        if tab and tab.source == "deployed" and tab.output:
            _, scene, reason = tab.output
            if reason:
                text = f"出力データを読み込めないため、制作データを表示しています。{reason}"
            elif scene is None:
                text = "出力データがないため、制作データを表示しています。"
            elif not self.output_state()["upToDate"]:
                text = "出力後に制作データが変更されています。"
        self.player.banner.setText(text)
        self.player.banner.setVisible(bool(text))

    # ---- 保存履歴

    def show_history(self):
        name = self.tab.session.name if self.tab else self.home.selected()
        if name is None:
            raise Problem("INVALID_ARGUMENT", "マップを選んでください。")
        project = self.space.project
        while True:
            with reading(project.root):
                book = managing.list_history(project, name)
            items = book["generations"]
            texts = [f"{local(item['createdAt'])}　{item['owner']}　{COMMANDS.get(item['command'], item['command'])}"
                     f"　{item['fileCount']} ファイル　{item['message']}" + ("" if item["applied"] else "（取り消し済み）")
                     for item in items]

            def allowed(button, row):
                if self.space.holding:
                    return "未保存の変更があります。先に保存するか、元に戻してください"
                return "" if book["redoCount" if button else "undoCount"] else \
                    "やり直せる保存がありません" if button else "戻せる保存がありません"
            note = "戻すのは最も新しい保存から順です。選んだ行には左右されません。" if items else "保存履歴がありません。"
            choice = self.choose(f"{name} の保存履歴", texts, ["1 世代戻す", "1 世代やり直す"], note, allowed=allowed)
            if choice is None:
                return
            undo = choice[0] == 0
            if undo:
                last = texts[book["redoCount"]]
                if self.hold(lambda: self.ask("保存履歴を戻す", f"次の保存を取り消します。\n{last}", ["戻す", "キャンセル"],
                                              "編集中の「元に戻す」の履歴は消えます。取り消した保存は、後からやり直せます。")):
                    continue
            self.manage(lambda: managing.step(project, name, undo, []))
            tab = next((tab for tab in self.opened if tab.session.name == name), None)
            if tab:
                self.work(f"{name} を読み直しています…", tab.session.load)
                tab.fit()
            self.refresh()
            self.load_output()
            self.notify("1 世代戻しました" if undo else "1 世代やり直しました")

    # ---- 自動復旧

    def autosave(self, done=()):
        """未保存の変更を退避する。ZIP の作成は別スレッドで行い、編集を止めない。done は、今回の周期で退避を終えたマップ。"""
        if self.saving or not self.space or self.work_lock.suspended:
            return
        for session in self.space.sessions.values():
            if session.dirty:
                if session not in done and session.stashed is not session.data:
                    break
            elif session.stashes:
                # 元に戻して未保存の変更がなくなった。
                session.forget(False)
        else:
            return
        build, keep = session.snapshot()
        job = self.saving = Job(self, build)
        done = *done, session
        job.finished.connect(lambda: self.finish_autosave(job, keep, done))
        job.start()

    def finish_autosave(self, job, keep, done):
        if self.busy:
            # 保存と重なると、保存した後に古い退避が残ってしまう。
            QTimer.singleShot(100, lambda: self.finish_autosave(job, keep, done))
            return
        self.saving = None
        job.deleteLater()
        try:
            if job.error:
                raise job.error
            keep(job.result)
        except Problem as exc:
            self.notify(f"自動退避に失敗しました。{exc.message}")
            return
        self.autosave(done)

    def offer_recovery(self):
        """プロジェクトを開いたとき、退避したデータがあれば知らせる。他が編集中なら、その退避かもしれないので触れない。間隔が「無し」なら知らせない。"""
        if not settings.backup():
            return
        root = self.space.project.root
        if not any(self.recent(name, item) for name, item in autosaves.listing(root)):
            return
        try:
            with locking.editing(root, "GUI"):
                pass
        except Problem:
            return
        self.show_recovery(recent=True)

    def recent(self, name, item):
        """最後に保存した後の退避データかどうか。"""
        saved = managing.saved_at(self.space.project, name)
        return saved is None or datetime.fromisoformat(item["createdAt"]).timestamp() > saved

    def show_recovery(self, quiet=True, recent=False):
        """退避データの一覧。recent なら、最後に保存した後のものだけを示す。"""
        project, restored = self.space.project, set()
        while True:
            def find():
                with reading(project.root):
                    return managing.list_autosaves(project, [])
            items = [item for item in self.work("自動復旧用データを確かめています…", find)["autosaves"]
                     if item["map"] not in restored and (not recent or self.recent(item["map"], item))]
            if not items:
                if not quiet:
                    self.notify("自動復旧用データはありません")
                return
            texts = []
            for item in items:
                note = "マップがありません" if not item["mapExists"] else \
                    "退避した後に、正式データが変更されています" if item["baseChanged"] else ""
                texts.append(f"{item['map']}　{local(item['createdAt'])}" + (f"\n　{note}" if note else ""))
            choice = self.choose(
                "自動復旧", texts, ["復元", "破棄"],
                "保存されていない変更が残っています。復元すると、未保存の変更として開きます。"
                "正式データが変更されている場合、その変更は編集画面に反映されません。"
                "このマップを保存するか変更を破棄すると、残りの退避データも削除されます。", "後で決める",
                lambda button, row: "マップがありません" if button == 0 and not items[row]["mapExists"] else "")
            if choice is None:
                return
            quiet, item = True, items[choice[1]]
            if choice[0] == 0:
                try:
                    self.restore(item["map"], item["id"])
                    restored.add(item["map"])
                except (Problem, Problems) as exc:
                    # 壊れた退避データがあっても、残りを選べるようにする。
                    self.report(exc)
            elif not self.hold(lambda: self.ask("退避データの破棄", f"{texts[choice[1]]}\nこの退避データを削除します。元に戻せません。",
                                                ["破棄", "キャンセル"])):
                if self.space.holding:
                    autosaves.discard(project.root, item["map"], item["id"])
                else:
                    managing.discard_autosave(project, item["map"], item["id"])

    def restore(self, name, token):
        self.open_map(name)
        session = self.tab.session
        if self.work(f"{name} を復元しています…", lambda: session.restore(token)):
            self.tab.follow(session.moves)
            self.notify(f"{name} を復元しました。まだ保存していません")
        else:
            self.notify(f"{name} の退避データは、現在の内容と同じです")
        self.refresh()

    # ---- 検証と該当箇所への移動

    def validate(self):
        """未保存の変更も含めて検証する。"""
        self.commit_editing()
        session = self.tab.session

        def check():
            data = managing.snapshot(self.space.project, session.name, whole(session.data))
            return data.problems + data.warnings
        self.show_result(self.work(f"{session.name} を検証しています…", check, True))

    def validate_all(self):
        project = self.space.project

        def check():
            warnings = []
            with reading(project.root):
                try:
                    queries.validate(project, project.maps(warnings.append), warnings, True)
                except Problems as exc:
                    return exc.items + warnings
            return warnings
        self.show_result(self.work("すべてのマップを検証しています…", check, True), "保存済みの内容を検証しました。")

    def show_result(self, items, note=""):
        if items:
            self.show_problems(f"検証結果　{len(items)} 件", items, note)
        else:
            self.notify("問題はありません")

    def show_warnings(self):
        self.show_problems("警告の一覧", self.tab.session.data.warnings)

    def show_problems(self, title, items, note=""):
        """問題や参照元の一覧。該当箇所へ移動するか、ファイルのあるフォルダを開ける。"""
        targets = [self.target(item) for item in items]

        def allowed(button, row):
            if button:
                return "" if "file" in items[row].place else "対応するファイルがありません"
            return "" if targets[row] else "移動できる場所がありません"
        choice = self.choose(title, [describe(item) for item in items], ["該当箇所へ移動", "フォルダを開く"], note,
                             allowed=allowed)
        if choice is None:
            return
        if choice[0] == 0:
            targets[choice[1]]()
        else:
            self.reveal_file(items[choice[1]])

    def reveal_file(self, item):
        project = self.space.project
        name = item.place.get("map") or (self.tab.session.name if self.tab else None)
        file = item.place["file"]
        path = project.root / (f"Maps/{name}/{file}" if name and not file.startswith((".TileMapMaster", "Maps/")) else file)
        while not path.is_dir():
            path = path.parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def target(self, problem):
        """問題の該当箇所を開く関数。移動先がなければ None。"""
        place = problem.place
        if problem.code == "REFERENCE_IN_USE" and isinstance(place.get("value"), dict) and "kind" in place["value"]:
            return lambda: self.show_uses(place["value"])
        name, file = place.get("map"), place.get("file", "")
        if not self.space or name is None and self.tab is None or name is not None and name not in self.space.project.maps():
            return None
        found = re.fullmatch(
            r"(Map)\.json|GridMaps/Layer_(\d)\.json|Attributes/([^/]+)\.json|ChipImages/Palettes/([^/]+)\.json"
            r"|ChipImages/([^/]+)/(?:Elements/([^/]+)\.png|Animations/([^/]+)\.json|[^/]+\.json|\.TileMapMaster/Editor\.json)",
            file)
        if not found:
            return None
        top, layer, attribute, palette, chip, element, animation = found.groups()

        def go():
            data = self.tab.session.data
            known = {"レイヤー": (layer and int(layer), data.layers), "属性": (attribute, data.attributes),
                     "パレット": (palette, data.palettes), "チップ画像": (chip, data.chips)}
            if chip in data.chips:
                known |= {"要素画像": (element, data.chips[chip].elements),
                          "アニメーション": (animation, data.chips[chip].animations)}
            for label, (item, store) in known.items():
                if item is not None and item not in store:
                    raise Problem("UNKNOWN_ID", f"{label} {item} は、編集中の内容にはありません。")
            if top:
                self.map_settings()
            elif layer:
                self.show_place(int(layer), place.get("cell"))
            elif attribute:
                self.set_mode("map")
                self.pick_attribute(attribute)
            elif palette:
                self.set_mode("image")
                self.studio.manage_palettes(palette)
            else:
                self.edit_chip(chip)
                if element:
                    self.studio.choose_element(f"{chip}/{element}")
                if animation:
                    self.studio.timeline.choose(animation)

        def move():
            if name is not None and (self.tab is None or self.tab.session.name != name):
                self.open_map(name)
            # 開いた直後は、全体を表示する処理が終わってから移動する。
            QTimer.singleShot(0, lambda: self.guard(go))
        return move

    def show_place(self, layer, cell=None):
        """レイヤーを選び、セルを画面の中央に表示する。"""
        self.set_mode("map")
        self.set_whole(False)
        self.select_layer(layer)
        if cell:
            self.set_tool("select")
            canvas = self.canvas
            self.tab.origin = [(n + .5) * canvas.size_ - side * 50 / canvas.zoom for n, side in zip(cell, canvas.extent())]
            canvas.select((*cell, 1, 1))

    def find_uses(self):
        """選択中の項目の参照元を調べる。"""
        tab, data = self.tab, self.tab.session.data
        targets = [(kind, name) for kind, name in (
            ("attribute", tab.attribute), ("chipImage", tab.chip), ("element", tab.element),
            ("palette", data.chips[tab.chip].editor.get("palette") if tab.chip else None)) if name]
        if self.mode == "image" or self.catalogs.currentWidget() is self.chips:
            targets.sort(key=lambda item: item[0] == "attribute")
        box = QComboBox()
        for kind, name in targets:
            definition = self.definition(kind, name)
            box.addItem(f"{KINDS[kind]}　{named(name, definition)}", (kind, name))
            box.setItemData(box.count() - 1, identity(name, definition), Qt.ItemDataRole.ToolTipRole)
        if not targets:
            raise Problem("INVALID_ARGUMENT", "属性かチップ画像を選んでください。")
        if not self.form("参照元を調べる", [("対象", box)]):
            return
        kind, name = box.currentData()
        run = dict(attribute=queries.attribute_uses, chipImage=queries.chip_uses, element=queries.element_uses,
                   palette=queries.palette_uses)[kind]
        self.show_uses(run(data, name))

    def definition(self, kind, name, animation=None):
        """名前と説明を持つ項目の定義。編集中の内容になければ、空とみなす。"""
        data = self.tab.session.data if self.tab else None
        if data and kind == "attribute":
            return data.attributes.get(name, {})
        if data and kind == "palette":
            return data.palettes.get(name, {})
        chip = data.chips.get(name) if data and kind == "chipImage" else None
        return {} if chip is None else chip.definition if animation is None else chip.animations.get(animation, {})

    def show_uses(self, uses):
        """参照元の一覧。uses は queries の結果。ID は、続けて示すファイルの名前で分かる。"""
        def chip(name):
            return named(name, self.definition("chipImage", name))
        spots = [Spot(f"レイヤー {item['layer']}",
                      dict(file=f"GridMaps/Layer_{item['layer']}.json", cell=item["cell"])) for item in uses.get("cells", ())]
        spots += [Spot(f"属性 {named(name, self.definition('attribute', name))}", dict(file=f"Attributes/{name}.json")) for name in uses.get("attributes", ())]
        spots += [Spot(f"チップ画像 {chip(name)}", dict(file=f"ChipImages/{name}/{name}.json")) for name in uses.get("chipImages", ())]
        for item in uses.get("imageUses", ()):
            name, animation = item["chipImage"], item["animation"]
            spots.append(Spot(f"チップ画像 {chip(name)} の" + (f"アニメーション {named(animation, self.definition('chipImage', name, animation))}" if animation else "静止画像"),
                              dict(file=f"ChipImages/{name}/" + (f"Animations/{animation}.json" if animation else f"{name}.json"))))
        label = f"{KINDS.get(uses['kind'], uses['kind'])} {named(uses['id'], self.definition(uses['kind'], uses['id']))}"
        if not spots:
            self.notify(f"{label} は、どこからも参照されていません")
            return
        rest = uses["count"] - len(spots)
        self.show_problems(f"{label} の参照元　{uses['count']} か所", spots, f"ほか {rest} か所は省略しています。" if rest > 0 else "")

    def report(self, exc, title="エラー"):
        """問題を示す。該当箇所が分かるものは、そこへ移動できるようにする。"""
        items = exc.items if isinstance(exc, Problems) else [exc]
        if items[0].code == "CANCELLED":
            self.notify(items[0].message)
            return
        texts = [describe(item) for item in items[:8]]
        if len(items) > 8:
            texts.append(f"ほか {len(items) - 8} 件")
        target = None if QApplication.activeModalWidget() else next(filter(None, map(self.target, items)), None)
        buttons = ["該当箇所へ移動" if len(items) == 1 else "一覧を表示"] if target else []
        if self.hold(lambda: self.ask(title, "\n".join(texts), [*buttons, "閉じる"])) == 0 and buttons:
            if len(items) == 1:
                self.guard(target)
            else:
                self.guard(lambda: self.show_problems(title, items))

    # ---- 個人設定

    def edit_settings(self):
        fields = {}
        for name in settings.NUMBERS:
            _, low, high = settings.NUMBERS[name]
            fields[name] = Number(low, high)
            fields[name].setValue(settings.number(name))
        color = QLineEdit(settings.grid_color() or "")
        color.setPlaceholderText("#AARRGGBB。空欄なら既定の色")
        if not self.form("個人設定", [
                ("「元に戻す」の上限（回）", fields["undoLimit"]),
                ("保存履歴の上限（世代）", fields["historyGenerations"]), ("保存履歴の容量（MiB）", fields["historyMegabytes"]),
                ("グリッドの色", color)], "保存履歴の上限は、次の保存から CLI にも適用されます。グリッドの色は、マップ、プレビュー、チップのプレビューに使います。"):
            return
        text = color.text().strip()
        settings.save(**{name: box.number() for name, box in fields.items()}, gridColor=canonical(text) if text else None)
        self.apply_settings()

    def set_backup(self, minutes):
        """自動退避の間隔（分）を変える。0 なら、退避せず、開いた直後にも知らせない。"""
        settings.set_backup(minutes)
        self.apply_settings()

    def apply_settings(self):
        self.canvas.set_grid_color(settings.grid_color())
        self.preview.set_grid_color(settings.grid_color())
        minutes = settings.backup()
        self.backups[minutes].setChecked(True)
        self.saver.setInterval(minutes * 60_000)
        self.saver.start() if minutes else self.saver.stop()
        if self.space:
            self.space.limit = settings.number("undoLimit")
            self.space.trim()
            self.update_actions()
