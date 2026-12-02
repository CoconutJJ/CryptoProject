"""Run a bounded R1CS search grid on the same Circom artifacts."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import product
import json
from math import ceil
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter


DEFAULT_GRID = tuple(product((4, 8, 16), (2, 3, 4)))
SEARCH = Path(__file__).with_name("egglog_r1cs_search.py").resolve()
METRICS = ("rows", "columns_including_one", "nnz_total")


def parse_setting(value):
    try:
        window, size = map(int, value.split(":"))
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected WINDOW:COMBINATION") from error
    if size not in (2, 3, 4) or not size <= window <= 32:
        raise argparse.ArgumentTypeError("expected a combination of 2–4 and a window of that size through 32")
    return window, size


def compile_case(compiler, output, source):
    output.mkdir()
    try:
        result = subprocess.run([compiler, str(source.resolve()), "--O2", "--r1cs", "-o", str(output)],
                                capture_output=True, text=True, timeout=40)
    except subprocess.TimeoutExpired:
        return {"source": str(source), "status": "compile_timeout"}
    if result.returncode:
        return {"source": str(source), "status": "compile_error", "diagnostic": result.stderr[-700:]}
    return {"source": str(source), "r1cs": str(output / source.with_suffix(".r1cs").name)}


def measure(case, settings, timeout):
    window, size = settings
    record = {"source": case["source"], "window_rows": window, "combination_size": size}
    started = perf_counter()
    try:
        process = subprocess.run([sys.executable, "-B", str(SEARCH), case["r1cs"], "--summary-only",
                                  "--window-rows", str(window), "--combination-size", str(size)],
                                 capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return dict(record, status="timeout", wall_seconds=round(perf_counter() - started, 3))
    record["wall_seconds"] = round(perf_counter() - started, 3)
    if process.returncode:
        return dict(record, status="error", diagnostic=process.stderr[-1500:])
    return dict(record, status="success", **json.loads(process.stdout))


def summarize(results, grid):
    successful_settings = Counter(r["source"] for r in results if r["status"] == "success")
    common = {source for source, count in successful_settings.items() if count == len(grid)}
    summary = []
    for window, size in grid:
        trials = [r for r in results if (r["window_rows"], r["combination_size"]) == (window, size)]
        successful = [r for r in trials if r["status"] == "success"]
        cohorts = [r for r in successful if r["source"] in common]
        times = sorted(r["wall_seconds"] for r in trials)
        summary.append({"window_rows": window, "combination_size": size,
                        "status": dict(Counter(r["status"] for r in trials)),
                        "improved": sum(r["before"] != r["after"] for r in successful),
                        "improved_common": sum(r["before"] != r["after"] for r in cohorts),
                        "common_savings": {key: sum(r["before"][key] - r["after"][key] for r in cohorts)
                                           for key in METRICS},
                        "accepted_at_least_three": sum(r["max_accepted_combination"] >= 3 for r in successful),
                        "accepted_four": sum(r["max_accepted_combination"] == 4 for r in successful),
                        "multi_budget_cases": sum(r["statistics"]["multi_budget_hits"] > 0 for r in successful),
                        "p50_wall_seconds": times[ceil(len(times) * 0.5) - 1],
                        "p90_wall_seconds": times[ceil(len(times) * 0.9) - 1]})
    return {"common_cases": len(common), "settings": summary}


def run(cases, grid, timeout, pool):
    compiled = [case for case in cases if "r1cs" in case]
    if not compiled:
        raise ValueError("no Circom artifacts to measure")
    tasks = []
    # Rotate the starting setting to distribute any load effects across the grid.
    for i, case in enumerate(compiled):
        offset = i % len(grid)
        for settings in grid[offset:] + grid[:offset]:
            tasks.append(pool.submit(measure, case, settings, timeout))
    results = []
    for future in as_completed(tasks):
        results.append(future.result())
        if len(results) % len(compiled) == 0:
            print(f"Completed {len(results)}/{len(tasks)} trials", flush=True)
    results.sort(key=lambda r: (r["window_rows"], r["combination_size"], r["source"]))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler")
    parser.add_argument("sources", nargs="*", type=Path)
    parser.add_argument("--compiled-index", type=Path, help="JSON of precompiled source and r1cs paths")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=5, help="wall-clock seconds per search")
    parser.add_argument("--setting", action="append", type=parse_setting, help="repeat WINDOW:COMBINATION to select a grid")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.jobs < 1 or args.timeout <= 0:
        parser.error("jobs and timeout must be positive")
    if bool(args.sources) == bool(args.compiled_index):
        parser.error("pass source paths or --compiled-index")
    compiler = str(Path(args.compiler).resolve()) if "/" in args.compiler else args.compiler
    grid = tuple(dict.fromkeys(args.setting)) if args.setting else DEFAULT_GRID
    with TemporaryDirectory(prefix="egglog-r1cs-grid-") as temporary, ThreadPoolExecutor(args.jobs) as pool:
        if args.compiled_index:
            cases = json.loads(args.compiled_index.read_text())
        else:
            cases = list(pool.map(lambda item: compile_case(compiler, Path(temporary) / str(item[0]), item[1]),
                                  enumerate(args.sources)))
        failures = [case for case in cases if "r1cs" not in case]
        print(f"Using {len(cases) - len(failures)}/{len(cases)} compiled circuits", flush=True)
        results = run(cases, grid, args.timeout, pool)
    report = dict(summarize(results, grid), timeout_seconds=args.timeout, jobs=args.jobs,
                  compile_failures=failures, trials=results)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({key: report[key] for key in ("common_cases", "settings")}, indent=2))


if __name__ == "__main__":
    main()
