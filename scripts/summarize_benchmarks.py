"""Combine frontend coverage and measured R1CS results into one reviewable report."""

from collections import Counter
import csv
import json
from pathlib import Path
import sys

from benchmark_suite import write_report


def summarize(root):
    frontend = json.loads((root / "frontends/run_info.json").read_text())
    records = []
    for directory in (root, root / "generated"):
        document = json.loads((directory / "results.json").read_text())
        write_report(directory, document["results"], document["inventory"])
        records += document["results"]
    circom = {r["Benchmark"]: r for r in csv.DictReader((root / "frontends/circom.csv").open())}
    noir = {r["Benchmark"]: r for r in csv.DictReader((root / "frontends/noir.csv").open())}
    for record in records:
        source = record["source"]
        if "concrete/circuits/" in source:
            record["suite"] = "Circom"
            record["benchmark"] = source.split("concrete/circuits/", 1)[1].split(".circom/", 1)[0] + ".circom"
            record["frontend_status"] = circom[record["benchmark"]]["Result"]
        elif "/benchmark-frontends/noir/" in source:
            record["suite"] = "Noir"
            record["benchmark"] = source.split("/benchmark-frontends/noir/", 1)[1].removesuffix(".llzk")
            record["frontend_status"] = noir[record["benchmark"]]["Result"]
        else:
            record["suite"] = "LLZK"
            record["benchmark"] = source.split("llzk-benchmarks/", 1)[1] + "::" + str(record["entry"])
            record["frontend_status"] = "checked_in"
    valid = [r for r in records if r["frontend_status"] in ("success", "checked_in")]
    partial = [r for r in records if r not in valid]
    paired = [r for r in valid if r["baseline"]["status"] == r["egglog"]["status"] == "success"]
    (root / "all_results.json").write_text(json.dumps({"records": records}, indent=2) + "\n")
    expected = 109 + sum(frontend[s]["counts"].get("success", 0) for s in ("circom", "noir"))
    progress = (f"Complete: all {expected} artifact cases attempted." if len(valid) == expected else
                f"In progress: {len(valid)} of {expected} expected artifact cases recorded.")
    lines = ["# Benchmark run", "", progress, "", "## Frontend coverage", "",
             "| Suite | Source cases | LLZK generated | Error | Timeout |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for suite in ("circom", "noir"):
        counts = frontend[suite]["counts"]
        lines.append(f"| {suite} | {sum(counts.values())} | {counts.get('success', 0)} | {counts.get('error', 0)} | {counts.get('timeout', 0)} |")
    lines += ["", "The native LLZK suite contains 79 files and 109 selected struct entry points.", "",
              "## R1CS lowering coverage", "",
              "| Suite | Artifact cases | Baseline succeeds | Egglog succeeds | Both succeed |",
              "| --- | ---: | ---: | ---: | ---: |"]
    for suite in ("LLZK", "Circom", "Noir"):
        group = [r for r in valid if r["suite"] == suite]
        lines.append(f"| {suite} | {len(group)} | {sum(r['baseline']['status'] == 'success' for r in group)} | {sum(r['egglog']['status'] == 'success' for r in group)} | {sum(r in paired for r in group)} |")
    preparation_failures = [r for r in valid if r["suite"] == "Noir"
                            and Path(r["baseline"]["command"][1]).name != "input.llzk"]
    lines += ["", f"Noir assembly preparation failed within its bound for {len(preparation_failures)} artifact(s); raw bytecode was still attempted, and its reader failures are included above."]
    lines += ["", f"{len(partial)} additional partial artifact(s) from timed-out frontends were attempted for diagnostics and excluded from comparisons.", "",
              "## Matrix costs", "", f"Comparable successful pairs: **{len(paired)}**.", "",
              "| Metric | Baseline total | Egglog total | Improved cases | Equal | Regressed cases |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for metric in ("rows", "columns_including_one", "nnz_total"):
        a = [r["baseline"]["metrics"][metric] for r in paired]
        b = [r["egglog"]["metrics"][metric] for r in paired]
        lines.append(f"| {metric} | {sum(a)} | {sum(b)} | {sum(y < x for x, y in zip(a, b))} | {sum(y == x for x, y in zip(a, b))} | {sum(y > x for x, y in zip(a, b))} |")
    lines += ["", "Totals cover the same successful inputs on both pipelines. Columns include constant one.",
              f"Zero-row pairs: {sum(r['baseline']['metrics']['rows'] == 0 for r in paired)}. No reduction percentage is attributed to these.", "",
              "## Changed costs", "", "| Benchmark | Rows before → after | Columns before → after | Nonzeros before → after |",
              "| --- | ---: | ---: | ---: |"]
    changed = [r for r in paired if any(r["baseline"]["metrics"][k] != r["egglog"]["metrics"][k]
                                      for k in ("rows", "columns_including_one", "nnz_total"))]
    for r in sorted(changed, key=lambda r: r["baseline"]["metrics"]["rows"] - r["egglog"]["metrics"]["rows"], reverse=True):
        a, b = r["baseline"]["metrics"], r["egglog"]["metrics"]
        lines.append(f"| {r['suite']}: {r['benchmark']} | {a['rows']} → {b['rows']} | {a['columns_including_one']} → {b['columns_including_one']} | {a['nnz_total']} → {b['nnz_total']} |")
    lines += ["", "## Optimizer coverage regressions", ""]
    regressions = [r for r in valid if r["baseline"]["status"] == "success" and r["egglog"]["status"] != "success"]
    lines.append(f"{len(regressions)} cases lower in the baseline and fail or time out with the optimizer.")
    # Full commands and source diagnostics remain in the JSON/CSV files.
    categories = Counter()
    for r in regressions:
        reason = r["egglog"]["failure_reason"]
        category = ("Python recursion limit" if "recursion" in r["egglog"]["diagnostic"] else
                    "Egglog worker timeout" if "status -2" in reason else
                    "Egglog input node budget" if "max-nodes" in reason else reason)
        categories[category] += 1
    lines.append("")
    lines.extend(f"- {count}: {reason}" for reason, count in categories.most_common())
    lines += ["", "## Files and limits", "",
              "- [Native LLZK results](results.csv)",
              "- [Generated LLZK results](generated/results.csv)",
              "- [All annotated results and commands](all_results.json)",
              "- [Run setup, versions, adaptations, and limits](PROVENANCE.md)", "",
              "Frontend stages were capped at 20 seconds; lowering invocations at 45 seconds, with the default 30-second egglog worker cap. No unsupported constraints were removed. This batch measures compilation and matrices; it does not validate every witness or run a prover.", ""]
    (root / "SUMMARY.md").write_text("\n".join(lines))
    print(f"{len(valid)} artifact cases; {len(paired)} R1CS pairs; {len(regressions)} optimizer coverage regressions")


if __name__ == "__main__":
    summarize(Path(sys.argv[1] if len(sys.argv) > 1 else "reports/benchmark-suite"))
