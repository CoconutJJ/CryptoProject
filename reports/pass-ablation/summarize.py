"""Summarize the pass ablations and retain circuit-specific before/after counts."""
from collections import Counter
import json
from pathlib import Path

report = Path(__file__).resolve().parent
records = json.loads((report / "results.json").read_text())
info = json.loads((report / "run_info.json").read_text())
native = json.loads((report / "native-search.json").read_text())
by_key = {(row["case"], row["variant"]): row for row in records}
metrics = ("rows", "columns_including_one", "nnz_total")
names = (
    "Canonicalization before specialization", "Template specialization",
    "Expose child members", "Canonicalization before flattening", "Constraint flattening",
    "Redundant read/write elimination before Egglog", "Redundant operation elimination before Egglog",
    "Field peepholes before Egglog", "Canonicalization before Egglog",
    "Common subexpression elimination before Egglog", "Egglog arithmetic extraction",
    "Field peepholes after Egglog", "Canonicalization after Egglog",
    "Common subexpression elimination after Egglog", "Redundant read/write elimination after Egglog",
    "Redundant operation elimination after Egglog", "Polynomial degree lowering",
    "Canonicalization after degree lowering", "Common subexpression elimination after degree lowering",
    "Private variable shifting", "R1CS conversion", "Final common subexpression elimination",
)


def scores(record):
    if record["status"] != "success":
        return record["status"].replace("_", " ")
    return " / ".join(f"{record['metrics'][key]:,}" for key in metrics)


lines = [
    "Ablation study of the standard LLZK pipeline",
    "",
    f"Compiler revision: {info['revision']}",
    "All counts are rows / columns including constant one / nonzeros.",
    f"Each compiler or search invocation had a {info['timeout_seconds']}-second limit with up to {info['jobs']} jobs.",
    "The standard pipeline was compared with an instrumented control and 22 one-pass omissions.",
    "The pass sequence was checked against the expanded pipeline for each omission.",
    "The baseline is LLZK's built-in flattening and R1CS-lowering pipeline.",
    "Successful MiMC7 results also had their witnesses checked on four input pairs.",
    "",
    "Baseline and complete pipelines",
    "",
]
for case in info["inputs"]:
    baseline, std, full = (by_key[case, variant] for variant in ("baseline", "standard", "full"))
    lines.append(f"{case}: baseline {scores(baseline)} → standard {scores(std)}")
    if std["status"] != "success":
        lines.append("  " + std.get("diagnostic", "").splitlines()[0])
    elif full["status"] != "success":
        lines.append("  Instrumented control: " + full["status"])

lines += ["", "One-pass omissions", "",
          "Matrix changes below compare each omission with its complete standard pipeline.",
          "A changed case can gain on one metric and lose on another.",
          "A missing result on both configurations is recorded as unavailable.",
          ""]
aggregate = []
for number, name in enumerate(names, 1):
    variant = f"omit-{number:02}"
    outcomes = Counter()
    details = []
    for case in info["inputs"]:
        before, after = (by_key[case, v] for v in ("standard", variant))
        if before["status"] == after["status"] == "success":
            same = scores(before) == scores(after)
            outcomes["equal" if same else "changed"] += 1
            if not same:
                details.append((case, scores(before), scores(after)))
        elif before["status"] == "success":
            outcomes["lost_matrix"] += 1
            details.append((case, scores(before), scores(after)))
        elif after["status"] == "success":
            outcomes["gained_matrix"] += 1
            details.append((case, scores(before), scores(after)))
        else:
            outcomes["unavailable_both"] += 1
    lines.append(f"{number:02d}. {name}")
    lines.append("    " + ", ".join(f"{key.replace('_', ' ')} {count}" for key, count in outcomes.items()))
    lines.extend(f"    {case}: {before} → {after}" for case, before, after in details)
    aggregate.append(dict(position=number, pass_name=name, outcomes=dict(outcomes)))

lines += ["", "Standalone comparison on native Circom O2 output", "",
          "The standalone row search runs separately from the 22 compiler passes.",
          "These seven cases use native R1CS from the installed Circom 2.2.3 fork.",
          "The earlier slide results used Circom 2.2.2.", ""]
for row in native:
    if "baseline" not in row:
        lines.append(f'{row["case"]}: native compile {row["circom"]["status"]}')
    else:
        baseline = dict(status="success", metrics=row["baseline"])
        lines.append(f'{row["case"]}: native {scores(baseline)} → search {scores(row["search"])}')

lines += ["", "Reproduction (from the repository root)", "",
          "  cmake --build build --target llzk_mlir_app -j 4",
          "  .venv/bin/python -B reports/pass-ablation/build_driver.py",
          "  .venv/bin/python -B reports/pass-ablation/run.py",
          "  .venv/bin/python -B reports/pass-ablation/summarize.py",
          "",
          "The driver expects the existing CMake build and saved Circom frontend artifacts.",
          "results.json records every compiler invocation and its diagnostic log.",
          "native-search.json records each native compile and standalone search invocation.",
          "The retired recurrence pass appears in the slides as a historical comparison.",
          "The triangular loop example is included as a supplemental case."]
(report / "SUMMARY.txt").write_text("\n".join(lines) + "\n")
(report / "summary.json").write_text(json.dumps(aggregate, indent=2) + "\n")
