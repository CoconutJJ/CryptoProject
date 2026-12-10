"""Summarize paired integrated results and compare with archived native matrices."""
from collections import Counter
import csv
import json
from pathlib import Path

REPORT = Path(__file__).resolve().parent
ROOT = REPORT.parents[1]
METRICS = ("rows", "columns_including_one", "nnz_total")
records = json.loads((REPORT / "results.json").read_text())
native = {row["benchmark"]: row for row in json.loads(
    (ROOT / "reports/circom-o2-comparison/results.json").read_text())}
assert len(records) == len({row["benchmark"] for row in records}) == 258
assert all(row["source_sha256"] == native[row["benchmark"]]["frontend"]["sha256"] for row in records)

def is_success(record):
    return record["status"] == "success"

def deltas(before, after):
    return tuple(after["metrics"][k] - before["metrics"][k] for k in METRICS)

def aggregate(pairs):
    result = {}
    for key, index in zip(METRICS, range(len(METRICS)), strict=True):
        counts = Counter((delta[index] > 0) - (delta[index] < 0)
                         for _, _, delta in pairs)
        result[key] = dict(before=sum(before["metrics"][key] for before, _, _ in pairs),
                           after=sum(after["metrics"][key] for _, after, _ in pairs),
                           fewer=counts[-1], equal=counts[0], more=counts[1])
    return result

paired = []
native_paired = []
improved = []
other_coverage = []
for row in records:
    before, after = row["before"], row["after"]
    if is_success(before) and is_success(after):
        delta = deltas(before, after)
        assert all(change <= 0 for change in delta), row["benchmark"]
        if after["row_search_timeout"] or after["row_search_skipped"]:
            assert not any(delta), row["benchmark"]
        paired.append((before, after, delta))
        if any(delta):
            improved.append(dict(benchmark=row["benchmark"], before=before["metrics"],
                                 after=after["metrics"], delta=dict(zip(METRICS, delta))))
    elif is_success(before) != is_success(after):
        other_coverage.append(row["benchmark"])

    circom = native[row["benchmark"]]["circom_o2"]
    if is_success(circom) and is_success(after):
        native_paired.append((circom, after, deltas(circom, after)))

summary = dict(cases=len(records), paired=len(paired), improved=len(improved),
               coverage={mode: dict(Counter(row[mode]["status"] for row in records))
                         for mode in ("before", "after")},
               differing_coverage=other_coverage,
               search_timeouts=sum(row["after"]["row_search_timeout"] for row in records),
               field_skips=sum(row["after"]["row_search_skipped"] for row in records),
               integrated_comparison=aggregate(paired),
               archived_circom_pairs=len(native_paired),
               archived_circom_comparison=aggregate(native_paired),
               improvements=sorted(improved, key=lambda row: row["delta"]["nnz_total"]))
(REPORT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")

fields = ["benchmark", "circom_status", "integrated_status"]
fields += [f"{mode}_{metric}" for mode in ("circom", "integrated") for metric in METRICS]
with (REPORT / "native-comparison.csv").open("w", newline="") as stream:
    writer = csv.DictWriter(stream, fields, lineterminator="\n")
    writer.writeheader()
    for case in records:
        row = dict(benchmark=case["benchmark"])
        for name, data in (("circom", native[case["benchmark"]]["circom_o2"]),
                           ("integrated", case["after"])):
            row[f"{name}_status"] = data["status"]
            row.update({f"{name}_{key}": data.get("metrics", {}).get(key, "") for key in METRICS})
        writer.writerow(row)
for key, value in summary.items():
    if key != "improvements":
        print(key, value)
