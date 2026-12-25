import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

from tile_map_master import VERSION
from tile_map_master.application.operations import OPERATIONS
from tile_map_master.cli import commands, execute, parse
from tile_map_master.core.problem import EXIT_CODES, Problem

ROOT = Path(__file__).resolve().parents[1]


def call(*args, cwd=None):
    return subprocess.run([sys.executable, str(ROOT / "tilemapmaster.py"), *args], capture_output=True, cwd=cwd)


def test_json_is_one_utf8_line_from_any_folder(tmp_path):
    done = call("version", "--json", cwd=tmp_path)
    assert done.returncode == 0 and done.stderr == b""
    assert done.stdout.count(b"\n") == 1 and b"\r" not in done.stdout
    result = json.loads(done.stdout)
    assert list(result) == ["type", "formatVersion", "success", "exitCode", "command", "target",
                            "data", "warnings", "errors"]
    assert result["data"]["version"] == VERSION


def test_capabilities_lists_only_implemented():
    data = execute(["capabilities"])["data"]
    assert set(data["commands"]) == set(commands.COMMANDS)
    assert data["operations"] == sorted(OPERATIONS) and len(OPERATIONS) >= 10


@pytest.mark.parametrize("name", commands.COMMANDS)
def test_help_for_every_command(name):
    direct = execute(["help", name])
    assert direct["success"] and direct["data"]["summary"]
    assert execute([name, "--help"])["data"] == direct["data"]
    for example in direct["data"]["examples"]:
        assert parse(example.split()[1:])[0] == name


def test_no_command_shows_help():
    assert execute([])["data"] == execute(["help"])["data"] == execute(["--help"])["data"]


@pytest.mark.parametrize("args", [
    ["bogus"], ["deploy"], ["render"], ["rename"], ["version", "extra"], ["version", "--unknown"], ["version", "--pretty"],
    ["version", "--js"], ["--bogus"], ["help", "bogus"],
])
def test_bad_arguments_exit_2(args):
    result = execute(args)
    assert (result["success"], result["exitCode"], result["data"]) == (False, 2, None)
    assert result["errors"][0]["code"] == "INVALID_ARGUMENT"


def test_error_keeps_stdout_json_only():
    done = call("bogus", "--json")
    assert done.returncode == 2 and json.loads(done.stdout)["exitCode"] == 2
    done = call("bogus")
    assert done.returncode == 2 and done.stdout == b"" and "INVALID_ARGUMENT" in done.stderr.decode()


def swap(monkeypatch, run):
    monkeypatch.setitem(commands.COMMANDS, "version", commands.Command("試験", run))


@pytest.mark.parametrize("error, code, status", [
    (KeyboardInterrupt(), "CANCELLED", 130), (RuntimeError("x"), "INTERNAL_ERROR", 1),
    (Problem("SESSION_LOCKED", "使用中"), "SESSION_LOCKED", 5),
])
def test_failures_become_responses(monkeypatch, error, code, status):
    def fail(args, warnings):
        raise error
    swap(monkeypatch, fail)
    result = execute(["version"])
    assert result["errors"][0]["code"] == code and result["exitCode"] == status


def test_strict_turns_warnings_into_error(monkeypatch):
    def warn(args, warnings):
        warnings.append(Problem("UNKNOWN_FILE", "試験"))
        return {}
    swap(monkeypatch, warn)
    assert execute(["version"])["success"]
    result = execute(["version", "--strict"])
    assert result["exitCode"] == 3 and len(result["warnings"]) == 1


def test_diagnostic_keeps_only_given_places():
    problem = Problem("OUT_OF_RANGE", "範囲外", cell=[1, 2], operation=0)
    assert problem.diagnostic() == dict(code="OUT_OF_RANGE", message="範囲外", operation=0, cell=[1, 2])
    with pytest.raises(TypeError):
        Problem("OUT_OF_RANGE", "範囲外", line=1)


def test_exit_codes_match_specification():
    text = (ROOT / "Documents/CliSpecification.md").read_text("utf-8")
    table = text.split("\n## 6.")[1].split("\n## 7.")[0]
    rows = re.findall(r"^\| (\d+) \|[^|]*\|([^|]*)\|", table, re.M)
    assert {code: int(number) for number, cell in rows for code in re.findall("`([A-Z_]+)`", cell)} == EXIT_CODES
