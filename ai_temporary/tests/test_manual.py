"""付属の説明書とリリースノートのリンクと、画面の「ヘルプ」を確かめる。"""

from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import unquote

import pytest

from tile_map_master import VERSION
from tile_map_master.cli.commands import COMMANDS
from tile_map_master.gui import help as help_module

from test_gui import blank, gui  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
PAGES = sorted((ROOT / "Manual").glob("*.html"))
NOTE = ROOT / "ReleaseNote" / "index.html"
VOID = {"meta", "link", "img", "br"}


class Page(HTMLParser):
    """リンク先と id を集め、タグの対応を調べる。"""

    def __init__(self, path):
        super().__init__()
        self.links, self.ids, self.stack = [], [], []
        self.feed(path.read_text("utf-8"))
        assert not self.stack

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        self.links += [values[key] for key in ("href", "src") if key in values]
        self.ids += [values["id"]] if "id" in values else []
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack.pop() == tag, (tag, self.getpos())


@pytest.mark.parametrize("path", [*PAGES, NOTE], ids=lambda path: f"{path.parent.name}-{path.stem}")
def test_links(path):
    page = Page(path)
    assert len(page.ids) == len(set(page.ids))
    # 説明書のどのページの目次からも、全ページへ移れる。
    assert path == NOTE or {*(other.name for other in PAGES), "../ReleaseNote/index.html"} <= set(page.links)
    for link in page.links:
        if link.startswith("https://"):
            continue
        name, _, anchor = unquote(link).partition("#")
        target = path.parent / name if name else path
        assert target.is_file(), link
        assert not anchor or anchor in Page(target).ids, link


def test_every_image_is_used():
    used = {link for path in PAGES for link in Page(path).links}
    assert [path.name for path in (ROOT / "Manual" / "images").iterdir() if f"images/{path.name}" not in used] == []


def test_commands_exist():
    text = (ROOT / "Manual" / "ai.html").read_text("utf-8")
    names = re.findall(r"<tr><td><code>([^<]+)</code>", text) + re.findall(r"^(?:<pre><code>|\s*<pre><code>)?tmm\.bat (\S+)", text, re.M)
    assert len(names) > 10 and set(names) <= set(COMMANDS)


def test_release_note():
    """最も新しい版が先頭にあり、同じ版の中では、日付が重ならず新しい順に並ぶ。"""
    versions = re.split(r"<h2>Version ([^<]+)</h2>", NOTE.read_text("utf-8"))[1:]
    assert versions[0] == VERSION
    for text in versions[1::2]:
        dates = re.findall(r'<time datetime="([^"]+)">([^<]+)</time>', text)
        assert dates and all(value == shown.replace("/", "-") for value, shown in dates)
        days = [datetime.strptime(value, "%Y-%m-%d") for value, _ in dates]
        assert days == sorted(set(days), reverse=True)


def test_readme_links():
    for link in re.findall(r"\]\(([^)]+)\)", (ROOT / "README.md").read_text("utf-8")):
        assert link.startswith("https://") or (ROOT / link).is_file(), link


def test_help_menu(gui, monkeypatch):  # noqa: F811
    menu = gui.window.menuBar().actions()[-1].menu()
    assert menu.title() == "ヘルプ" and [action.text() for action in menu.actions()] == ["マニュアル", "困ったとき", "リリースノート"]
    opened, works = [], True
    monkeypatch.setattr(help_module.QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or works)
    for action in menu.actions():
        action.trigger()
    assert opened == [ROOT / "Manual" / "index.html", ROOT / "Manual" / "trouble.html", NOTE] and not gui.asked
    works = False
    menu.actions()[0].trigger()
    assert len(gui.asked) == 1 and "ページを開けません" in str(gui.asked[0])
