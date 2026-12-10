"""Measure the final search pass on the saved Circom-to-LLZK benchmark cohort."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
REPORT = Path(__file__).resolve().parent
BUILD = ROOT / "build/integrated-row-search/cohort"
BINARY = ROOT / "build/llzk_mlir_app"
PRIME = 21888242871839275222246405745257275088548364400416034343698204186575808495617
METRICS = ("rows", "columns_including_one", "nnz_total")
sys.path.insert(0, str(ROOT / "scripts"))
from benchmark_suite import diagnostic_excerpt, matrix_metrics

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def run_case(entry):
    name = entry["benchmark"]
    frontend = entry["frontend"]
    case_dir = BUILD / hashlib.sha256(name.encode()).hexdigest()[:16]
    case_dir.mkdir(exist_ok=True, parents=True)
    source = ROOT / frontend["artifact"]
    assert digest(source) == frontend["sha256"], source
    result = dict(benchmark=name, source=frontend["artifact"], source_sha256=frontend["sha256"])
    for label, flag in (("before", "--zk-optimize-r1cs=row-search=false"),
                        ("after", "--zk-optimize-r1cs")):
        output = case_dir / f"{label}.mlir"
        log = case_dir / f"{label}.stderr"
        command = [BINARY, source, flag, "--mlir-print-op-on-diagnostic=false", "-o", output]
        start = time.monotonic()
        with log.open("w") as stderr:
            try:
                process = subprocess.run(command, cwd=ROOT, stdout=subprocess.DEVNULL,
                                         stderr=stderr, timeout=45)
                code = process.returncode
                status = "success" if code == 0 else "failure"
            except subprocess.TimeoutExpired:
                status, code = "timeout", None
        elapsed = round(time.monotonic() - start, 4)
        diagnostics = log.read_text(errors="replace")
        measured = dict(status=status, exit_code=code, seconds=elapsed,
                        command=list(map(str, command)), log=str(log.relative_to(ROOT)),
                        row_search_timeout="R1CS row search timed out" in diagnostics,
                        row_search_skipped="R1CS row search requires a known odd prime" in diagnostics)
        if status == "success":
            try:
                measured["metrics"] = matrix_metrics(output, PRIME)
            except (ValueError, KeyError, OSError) as error:
                measured.update(status="measurement_failure", diagnostic=str(error))
        else:
            measured["diagnostic"] = diagnostic_excerpt(diagnostics)
        output.unlink(missing_ok=True)
        result[label] = measured
    if all(result[key]["status"] == "success" for key in ("before", "after")):
        for metric in METRICS:
            assert result["after"]["metrics"][metric] <= result["before"]["metrics"][metric], (name, metric)
    (case_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result

def main():
    all_inputs = json.loads((ROOT / "reports/circom-o2-comparison/results.json").read_text())
    cases = [case for case in all_inputs if case["frontend"]["status"] == "success"]
    assert len(cases) == 258
    files = [BINARY, ROOT / "src/R1CSRowSearch.cpp", ROOT / "src/ArithmeticOptimization.cpp",
             ROOT / "scripts/egglog_r1cs_search.py"]
    hashes = {str(path.relative_to(ROOT)): digest(path) for path in files}
    jobs = 8
    info = dict(cases=len(cases), source_cases=len(all_inputs), jobs=jobs,
                compiler_timeout_seconds=45, row_search_timeout_seconds=5,
                source_and_binary_sha256=hashes,
                git_head=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                                  text=True).strip())
    (REPORT / "run_info.json").write_text(json.dumps(info, indent=2) + "\n")
    # Distribute larger inputs across the run instead of queuing them together.
    cases.sort(key=lambda case: hashlib.sha256(case["benchmark"].encode()).digest())
    results = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for task in as_completed([pool.submit(run_case, case) for case in cases]):
            result = task.result()
            results.append(result)
            print(len(results), result["benchmark"], result["before"]["status"],
                  result["after"]["status"], flush=True)
    assert hashes == {str(path.relative_to(ROOT)): digest(path) for path in files}
    results.sort(key=lambda row: row["benchmark"])
    (REPORT / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    fields = ["benchmark", "before_status", "after_status", "row_search_timeout"]
    fields += [f"{mode}_{key}" for mode in ("before", "after") for key in METRICS]
    with (REPORT / "results.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fields, lineterminator="\n")
        writer.writeheader()
        for row in results:
            data = dict(benchmark=row["benchmark"], row_search_timeout=row["after"]["row_search_timeout"])
            for mode in ("before", "after"):
                data[f"{mode}_status"] = row[mode]["status"]
                data.update({f"{mode}_{key}": row[mode].get("metrics", {}).get(key, "")
                             for key in METRICS})
            writer.writerow(data)
    print(Counter((r["before"]["status"], r["after"]["status"]) for r in results), flush=True)

if __name__ == "__main__":
    main()
