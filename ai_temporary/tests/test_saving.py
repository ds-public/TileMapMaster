"""排他制御、保存、中断後の復旧。"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from tile_map_master.adapters import locking, transactions
from tile_map_master.adapters.project import Project
from tile_map_master.application import saving
from tile_map_master.cli import execute
from tile_map_master.core.problem import Problem

ROOT = Path(__file__).resolve().parents[2]
# 強制終了の試験で同時に起動する数。run_tests.py は、過負荷にならないように減らす
WORKERS = int(os.environ.get("TILEMAPMASTER_TEST_WORKERS") or os.cpu_count())
CHANGE = [dict(op="SetMap", displayName="変更後"), dict(op="FillRect", layer=1, rect=[0, 0, 3, 2], attribute="soil"),
          dict(op="CreateChipImage", id="new"), dict(op="CreateAttribute", id="new", chipImage="new")]


def operations(items):
    return json.dumps(dict(type="Operations", formatVersion=1, operations=items), ensure_ascii=False).encode()


def tree(root):
    """制作データと通し番号。ロックの表示用情報と、日時を含む管理ファイルと保存履歴は除く。"""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and not p.name.startswith("Session.") and not p.name.endswith(".tmm.json")
            and "History" not in p.parts}


def apply(sandbox, items=CHANGE, checkpoint=lambda phase: None, **options):
    return saving.apply(Project(sandbox.root), "Demo", operations(items), [], checkpoint=checkpoint, **options)


def code(action):
    with pytest.raises(Problem) as caught:
        action()
    return caught.value.code


def start(script, *args, **options):
    return subprocess.Popen([sys.executable, *script, *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=ROOT, **options)


def test_kill_at_every_file_change(sandbox, tmp_path):
    """ファイルを変える処理 1 回ごとに、その直前で強制終了して復旧を確かめる。"""
    source = tmp_path / "Operations.json"
    source.write_bytes(operations(CHANGE))
    before = tree(sandbox.root)

    def attempt(number):
        root = tmp_path / f"run{number}"
        shutil.copytree(sandbox.root, root)
        process = start([ROOT / "ai_temporary/tests/killer.py"], number, "apply", "Demo", "--input", source, "--project", root)
        _, errors = process.communicate()
        read = execute(["info", "Demo", "--project", str(root)])["exitCode"]
        stopped = tree(root)
        # 復旧そのものも途中で強制終了させ、もう一度復旧できることを確かめる。
        empty = tmp_path / f"empty{number}.json"
        empty.write_bytes(operations([]))
        command = ["apply", "Demo", "--input", empty, "--project", root]
        interrupted = start([ROOT / "ai_temporary/tests/killer.py"], 1 + number % 7, *command)
        interrupted.communicate()
        done = execute([str(c) for c in command])
        assert done["success"], (number, done["errors"])
        return process.returncode, errors, read, stopped, tree(root)

    status, errors, _, _, after = attempt(0)
    assert status == 0 and after != before
    count = int(errors.split()[-1])
    assert count > 30
    print(f"kill points: {count}")
    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(attempt, range(1, count + 1)))
    outcomes = set()
    for number, (status, _, read, _, final) in enumerate(results, 1):
        assert status == 99, number
        assert final in (before, after), number
        assert read in (0, 5), number
        outcomes.add((read, final == after))
    # 反映前、反映の途中、反映後のすべてを通ったこと。
    assert outcomes == {(0, False), (5, False), (0, True)}


@pytest.mark.parametrize("phase", ["Prepared", "Applying", "Applied"])
def test_error_while_saving_restores_everything(sandbox, phase):
    before = tree(sandbox.root)

    def fail(current):
        if current == phase:
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        apply(sandbox, checkpoint=fail)
    assert tree(sandbox.root) == before
    assert not (sandbox.map / "ChipImages/new").exists()


def test_failed_restore_keeps_backup(sandbox):
    """戻す前に他のプログラムが書き換えた場合は上書きせず、退避も消さない。"""
    def fail(phase):
        if phase == "Applied":
            (sandbox.map / "Map.json").write_bytes(b"other")
            raise KeyboardInterrupt
    assert code(lambda: apply(sandbox, checkpoint=fail)) == "EXTERNAL_MODIFICATION"
    assert (sandbox.map / "Map.json").read_bytes() == b"other"
    assert transactions.pending(sandbox.root)
    assert code(lambda: apply(sandbox)) == "EXTERNAL_MODIFICATION"
    assert (sandbox.map / "Map.json").read_bytes() == b"other"
    folder, = (sandbox.root / transactions.FOLDER).iterdir()
    assert any(p.read_bytes().startswith(b"{") for p in (folder / "Original").iterdir())


@pytest.mark.parametrize("file", ["Map.json", "Attributes/soil.json", "Attributes/new.json"])
def test_external_change_before_saving(sandbox, file):
    """読み込み後に、変更対象かどうかによらず制作データが変わっていたら保存しない。"""
    def change(phase):
        if phase == "Prepared":
            sandbox.put(file, b"{}")
    assert code(lambda: apply(sandbox, checkpoint=change)) == "EXTERNAL_MODIFICATION"
    sandbox_files = tree(sandbox.map)
    assert sandbox_files[file] == b"{}" and "ChipImages/new/new.json" not in sandbox_files
    assert not list((sandbox.root / transactions.FOLDER).iterdir())


def test_second_writer_is_refused(sandbox, tmp_path):
    source = tmp_path / "Operations.json"
    source.write_bytes(operations(CHANGE))
    holder = start(["-c"], (
        "import pathlib, sys; from tile_map_master.adapters.locking import editing\n"
        "with editing(pathlib.Path(sys.argv[1]), 'GUI'): print('ready', flush=True); sys.stdin.read()"), sandbox.root,
        stdin=subprocess.PIPE)
    assert holder.stdout.readline().strip() == b"ready"
    before = tree(sandbox.root)
    args = ["Demo", "--input", str(source), "--project", str(sandbox.root)]
    result = execute(["apply", *args])
    assert result["exitCode"] == 5 and result["errors"][0]["code"] == "SESSION_LOCKED"
    assert result["errors"][0]["value"]["owner"] == "GUI"
    assert tree(sandbox.root) == before
    # 読み取りと --dry-run は、他のセッションの編集中でも使える。
    assert execute(["info", "Demo", "--project", str(sandbox.root)])["success"]
    assert execute(["apply", *args, "--dry-run"])["success"]
    assert tree(sandbox.root) == before
    holder.kill()
    holder.communicate()
    # 強制終了した所有者のロックは残らない。
    assert execute(["apply", *args])["success"]


def test_simultaneous_writers(sandbox, tmp_path):
    """同時に起動しても、成功した分だけが反映される。"""
    processes = []
    for number in range(8):
        source = tmp_path / f"{number}.json"
        source.write_bytes(operations([dict(op="CreateAttribute", id=f"a{number}", chipImage="soil")]))
        processes.append(start(["-m", "tile_map_master"], "apply", "Demo", "--input", source, "--project", sandbox.root, "--json"))
    results = [json.loads(p.communicate()[0]) for p in processes]
    assert {r["exitCode"] for r in results} <= {0, 5} and any(r["success"] for r in results)
    data = Project(sandbox.root).load("Demo")
    expected = {f"a{n}" for n, r in enumerate(results) if r["success"]}
    assert not data.problems and set(data.attributes) == expected | {"soil", "grass"}
    assert json.loads((sandbox.root / saving.STATE).read_bytes())["serial"] == len(expected)


def test_readers_wait_for_writer(sandbox):
    with locking.access(sandbox.root):
        with locking.access(sandbox.root, wait=0):
            pass
        with pytest.raises(Problem) as caught:
            with locking.access(sandbox.root, write=True, wait=0.1):
                pass
        assert caught.value.code == "SESSION_BUSY"


def test_links_are_not_followed(sandbox, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(sandbox.map / "Attributes/link"), str(outside)],
                          capture_output=True)
    assert done.returncode == 0
    assert code(lambda: transactions.save(sandbox.root, {"Maps/Demo/Attributes/link/a.json": b"x"})) == "WRITE_FAILED"
    for name in ("../a.json", "C:/a.json", "/a.json", "a\\b.json"):
        assert code(lambda: transactions.save(sandbox.root, {name: b"x"})) == "INVALID_VALUE"
    assert not list(outside.iterdir())


def test_locked_target_file(sandbox):
    """ゲームなどがファイルを開いたままの場合は、書き込みに失敗しても元の状態に戻る。"""
    before = tree(sandbox.root)
    with (sandbox.map / "Map.json").open("rb"):
        result = None
        with pytest.raises(Problem) as caught:
            result = apply(sandbox)
    assert result is None and caught.value.code == "WRITE_FAILED"
    assert tree(sandbox.root) == before
