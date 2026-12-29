"""全試験を、互いに独立したまとまりに分けて同時に実行する。

個人設定の保存先は、ai_temporary/tests/conftest.py が試験ごとに分ける。
使い方: python ai_temporary/tools/run_tests.py [--jobs 数] [pytest に渡す引数]
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "ai_temporary" / "tests"
WORK = ROOT / "ai_temporary" / "work"
# 単独で長くかかる試験。1 件ずつ、先に始める。ここにない試験は、ファイルごとにまとめて動かす
SLOW = [
    *(f"test_managing.py::test_kill_at_every_file_change[command{n}]" for n in (1, 2, 0, 4, 3)),
    "test_deploying.py::test_kill_at_every_file_change",
    "test_saving.py::test_kill_at_every_file_change",
    *(f"test_deploying.py::test_largest_output[{size}]" for size in ("8-204", "16-113")),
    *(f"test_editing.py::test_random_operations_keep_data_valid[{n}]" for n in range(6)),
]
# 所要時間で合否を決める試験と、利用者のレジストリの前後を比べる試験。最後に、ほかの試験と重ねずに動かす
ALONE = [
    "test_editing.py::test_flood_speed",
    "test_operations.py::test_many_operations_speed",
    "test_operations.py::test_dense_layer_save_speed",
    "test_reading.py::test_dense_layer_speed",
    "test_rendering.py::test_speed",
    "test_system_folder.py",
    "test_performance.py",
]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    cpus = os.cpu_count() or 2
    parser.add_argument("--jobs", type=int, default=max(2, min(8, cpus // 3)), help="同時に動かす数")
    args, extra = parser.parse_known_args()
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    # 強制終了の試験は、それぞれがプロセスを多数起動する。合わせて CPU の数ほどに収め、最も長い先頭の 1 件に多く割り当てる
    workers = max(2, cpus // 8)
    start = perf_counter()
    WORK.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="tests_", dir=WORK))
    failed = []

    def run(item):
        number, name, targets, options = item
        begin = perf_counter()
        command = [sys.executable, "-X", "utf8", "-m", "pytest", "-q", *(f"ai_temporary/tests/{t}" for t in targets),
                   *options, "-o", f"cache_dir={work / f'cache{number}'}", f"--basetemp={work / str(number)}", *extra]
        result = subprocess.run(command, cwd=ROOT, env=env | dict(TILEMAPMASTER_TEST_WORKERS=str(workers if number else workers * 2)),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return name, result.returncode, result.stdout.decode("utf-8", "replace"), perf_counter() - begin

    def show(name, code, text, seconds):
        # 5 は、対象の試験がなかったまとまり
        good = code in (0, 5)
        if not good:
            failed.append(name)
            print(text)
        print(f"{'OK' if good else 'NG'}  {name}  {(text.strip().splitlines() or ['出力なし'])[-1]}  全体 {seconds:.0f} 秒",
              flush=True)

    # 別に動かすものを除いて、残りをファイルごとに動かす。上の一覧にない試験も、必ずここで動く
    separate = [f"--deselect=ai_temporary/tests/{name}" for name in (*SLOW, *ALONE) if "::" in name]
    files = [f.name for f in sorted(TESTS.glob("test_*.py")) if f.name not in ALONE]
    items = [(name, [name], []) for name in SLOW] + [(name, [name], separate) for name in files]
    with ThreadPoolExecutor(args.jobs) as pool:
        for result in pool.map(run, [(number, *item) for number, item in enumerate(items)]):
            show(*result)
    show(*run((len(items), "単独で動かす試験", ALONE, [])))
    print(f"所要時間 {perf_counter() - start:.0f} 秒")
    if failed:
        print(f"記録 {work}")
    else:
        shutil.rmtree(work, ignore_errors=True)
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
