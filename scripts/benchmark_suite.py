"""Run LLZK benchmark artifacts and record failures as well as matrix costs.

Legacy syntax adaptation only changes spelling and explicitly selects each
available struct as a separate entry point. It never removes constraints,
lookups, column attributes, or unsupported operations to obtain a result.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
SSA = r"%[\w.$-]+"


def diagnostic_excerpt(log):
    """Keep actual errors visible even after thousands of frontend remarks."""
    errors = [line for line in log.splitlines() if "error:" in line or "optimization failed:" in line]
    return ("\n".join(errors) if errors else log)[:2000]


def read_source(source, binary, artifact_root, timeout, assembly_frontend=None):
    """Noir emits MLIR bytecode with a .llzk suffix; decode with the driver."""
    data = source.read_bytes()
    if not data.startswith(b"ML\xefR"):
        return data.decode("utf-8")
    directory = artifact_root / "decoded"
    directory.mkdir(parents=True, exist_ok=True)
    decoded = directory / (hashlib.sha256(data).hexdigest() + ".llzk")
    complete = decoded.with_suffix(".complete")
    if not decoded.exists() or not complete.exists():
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
            temporary = Path(temp.name)
        try:
            if assembly_frontend and source.with_suffix(".json").exists():
                # Request assembly for identical saved ACIR, retaining every constraint.
                argv = [str(assembly_frontend), str(source.with_suffix(".json")), "--emit", "assembly"]
                # Stdout is buffered by Rust; its direct File writer flushes
                # MLIR's tiny printing fragments individually on large modules.
                with temporary.open("w") as output:
                    process = subprocess.run(argv, stdout=output, stderr=subprocess.PIPE, text=True, timeout=timeout)
            else:
                argv = [str(binary), str(source), "--mlir-print-op-on-diagnostic=false", "-o", str(temporary)]
                process = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
            if process.returncode:
                raise ValueError(f"LLZK assembly preparation failed (exit {process.returncode}): {process.stderr[:1000]}")
            temporary.replace(decoded)
            complete.touch()
        finally:
            temporary.unlink(missing_ok=True)
    return decoded.read_text()


def matrix_metrics(path, prime=None):
    """Count canonical sparse entries in the actual emitted R1CS dialect."""
    signals, expressions, rows = {}, {}, []
    circuits = 0

    def normalize(terms):
        if prime:
            terms = {wire: n % prime for wire, n in terms.items()}
        return {wire: n for wire, n in terms.items() if n}

    for line in path.read_text().splitlines():
        if "r1cs.circuit" in line:
            circuits += 1
            inputs = re.findall(SSA, line)
        elif match := re.search(r"r1cs.input_labels = array<i64(?::\s*([\d, ]+))?>", line):
            labels = list(map(int, match[1].split(","))) if match[1] else []
            signals.update(zip(inputs, labels, strict=True))
        elif match := re.search(rf"({SSA}) = r1cs.def (\d+) :", line):
            signals[match[1]] = int(match[2])
        elif match := re.search(rf"({SSA}) = r1cs.const (-?\d+)", line):
            expressions[match[1]] = normalize({"one": int(match[2])})
        elif match := re.search(rf"({SSA}) = r1cs.to_linear ({SSA})", line):
            # Use SSA names until the trailing input_labels attribute is read.
            expressions[match[1]] = {match[2]: 1}
        elif match := re.search(rf"({SSA}) = r1cs.mul_const ({SSA}), (-?\d+)", line):
            expressions[match[1]] = normalize({
                wire: n * int(match[3]) for wire, n in expressions[match[2]].items()})
        elif match := re.search(rf"({SSA}) = r1cs.add ({SSA}), ({SSA})", line):
            terms = expressions[match[2]].copy()
            for wire, n in expressions[match[3]].items():
                terms[wire] = terms.get(wire, 0) + n
            expressions[match[1]] = normalize(terms)
        elif match := re.search(rf"r1cs.constrain ({SSA}), ({SSA}), ({SSA})", line):
            rows.append(tuple(expressions[match[i]] for i in (1, 2, 3)))
        elif "r1cs." in line and "r1cs.signal" not in line:
            raise ValueError(f"Unsupported R1CS operation: {line}")
    if circuits != 1:
        raise ValueError(f"Expected one circuit, found {circuits}")
    nnz = [sum(len(row[i]) for row in rows) for i in range(3)]
    labels = set(signals.values())
    if labels and labels != set(range(1, max(labels) + 1)):
        raise ValueError("Non-contiguous wire labels; cannot infer matrix width")
    return {"rows": len(rows), "columns_including_one": 1 + max(labels, default=0),
            "nnz_A": nnz[0], "nnz_B": nnz[1], "nnz_C": nnz[2],
            "nnz_total": sum(nnz), "coefficient_modulus": prime}


def adapt(source):
    """Migrate unambiguous old operation spellings, preserving all semantics."""
    changes = []
    for before, after in (("veridise.lang = \"llzk\"", "llzk.lang"),
                          ("struct.field", "struct.member"),
                          ("struct.readf", "struct.readm"),
                          ("struct.writef", "struct.writem")):
        if before in source:
            changes.append(f"{before} -> {after}")
            source = source.replace(before, after)
    source, count = re.subn(r"(struct.def\s+@[\w.$-]+)<\[\]>", r"\1", source)
    if count:
        changes.append("remove empty template list on struct definitions")
    return source, changes


def command(binary, source, flags, directory, label, timeout):
    output, log = directory / f"{label}.mlir", directory / f"{label}.stderr"
    argv = [str(binary), str(source), "--mlir-print-op-on-diagnostic=false", *flags, "-o", str(output)]
    start = time.monotonic()
    with log.open("w") as stderr:
        try:
            process = subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=stderr, timeout=timeout)
            status, code = ("success" if process.returncode == 0 else "failure"), process.returncode
        except subprocess.TimeoutExpired:
            status, code = "timeout", None
    result = {"status": status, "exit_code": code, "seconds": round(time.monotonic() - start, 4),
              "command": argv, "log": str(log.relative_to(ROOT)),
              "diagnostic": diagnostic_excerpt(log.read_text(errors="replace"))}
    if not result["diagnostic"] and status != "success":
        result["diagnostic"] = f"outer timeout after {timeout}s" if code is None else f"compiler exit code {code}"
    if status == "success":
        result["output"] = str(output.relative_to(ROOT))
    return result, output


def field_prime(source):
    names = set(re.findall(r'!felt.type<"([^"\n]+)">', source))
    builtins = {"bn128": 21888242871839275222246405745257275088548364400416034343698204186575808495617,
                "bn254": 21888242871839275222246405745257275088548364400416034343698204186575808495617,
                "babybear": 2013265921, "mersenne31": 2147483647, "goldilocks": 18446744069414584321}
    for name, prime in re.findall(r'#felt.field<"([^"\n]+)",\s*(\d+)>', source):
        builtins[name] = int(prime)
    return builtins.get(next(iter(names))) if len(names) == 1 else None


def run_case(binary, source, entry, changes, artifact_root, timeout, arithmetic_fallback=True,
             assembly_frontend=None):
    identity = str(source.relative_to(ROOT)) + (f"::{entry}" if entry else "")
    directory = artifact_root / hashlib.sha256(identity.encode()).hexdigest()[:16]
    directory.mkdir(parents=True, exist_ok=True)
    try:
        original = read_source(source, binary, artifact_root, timeout, assembly_frontend)
    except (ValueError, UnicodeDecodeError, subprocess.TimeoutExpired) as error:
        result = {"case": identity, "source": str(source.relative_to(ROOT)), "entry": entry,
                  "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "adaptations": changes,
                  "preparation_error": str(error)}
        for label, flag in (("baseline", "--llzk-constraint-flattening-r1cs-lowering"), ("egglog", "--zk-optimize-r1cs")):
            result[label], _ = command(binary, source, [flag], directory, label, timeout)
        (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        return result
    adapted, _ = adapt(original)
    if entry:
        adapted = adapted.replace("module attributes {",
                                  f"module attributes {{llzk.main = !struct.type<@{entry}>, ", 1)
    program = directory / "input.llzk"
    program.write_text(adapted)
    result = {"case": identity, "source": str(source.relative_to(ROOT)), "entry": entry,
              "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "adaptations": changes + ([f"select llzk.main=@{entry}"] if entry else [])}
    for label, flag in (("baseline", "--llzk-constraint-flattening-r1cs-lowering"),
                        ("egglog", "--zk-optimize-r1cs")):
        run, output = command(binary, program, [flag], directory, label, timeout)
        if run["status"] == "success":
            try:
                run["metrics"] = matrix_metrics(output, field_prime(adapted))
            except (ValueError, KeyError) as error:
                run.update(status="measurement_failure", diagnostic=str(error))
        result[label] = run
    # Keep a useful arithmetic-only comparison for circuits the R1CS frontend
    # cannot represent. These are explicitly IR op counts, never R1CS estimates.
    if arithmetic_fallback and (result["baseline"]["status"] != "success" or result["egglog"]["status"] != "success"):
        cheap = ["--llzk-remove-unnecessary-ops", "--zk-field-peephole", "--canonicalize", "--cse"]
        before, before_path = command(binary, program, cheap, directory, "arithmetic_baseline", timeout)
        result["arithmetic_baseline"] = before
        if before["status"] == "success":
            after, after_path = command(binary, before_path,
                                        ["--zk-egglog-opt", "--zk-field-peephole", "--canonicalize", "--cse"],
                                        directory, "arithmetic_egglog", timeout)
            for run, path in ((before, before_path), (after, after_path)):
                if run["status"] == "success":
                    counts = Counter(re.findall(r"\bfelt\.(add|sub|mul|neg)\s", path.read_text()))
                    run["arithmetic_operations"] = dict(counts)
            result["arithmetic_egglog"] = after
    (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def write_report(report_dir, results, inventory):
    report_dir.mkdir(parents=True, exist_ok=True)
    for case in results:
        for mode in ("baseline", "egglog", "arithmetic_baseline", "arithmetic_egglog"):
            if mode in case:
                run = case[mode]
                if run["status"] == "measurement_failure" and run.get("output"):
                    try:
                        prime = field_prime(Path(run["command"][1]).read_text())
                        run["metrics"] = matrix_metrics(ROOT / run["output"], prime)
                        run["status"] = "success"
                        run["diagnostic"] = ""
                    except (ValueError, KeyError) as error:
                        run["diagnostic"] = str(error)
                log = ROOT / run["log"]
                if log.exists() and run["status"] != "measurement_failure":
                    excerpt = diagnostic_excerpt(log.read_text(errors="replace"))
                    if excerpt:
                        run["diagnostic"] = excerpt
                if not run["diagnostic"] and run["status"] != "success":
                    run["diagnostic"] = ("outer compiler timeout" if run["exit_code"] is None else
                                         f"compiler exit code {run['exit_code']}")
                if "egglog worker failed (status -2)" in run["diagnostic"]:
                    run["status"] = "timeout"
                match = re.search(r"error: ([^\n]+)", run["diagnostic"])
                run["failure_reason"] = match[1] if match else run["diagnostic"].split("\n")[0]
    (report_dir / "results.json").write_text(json.dumps({"inventory": inventory, "results": results}, indent=2) + "\n")
    fields = ["case", "mode", "status", "seconds", "rows", "columns_including_one", "nnz_total",
              "ir_mul", "ir_add", "ir_sub", "ir_neg", "diagnostic"]
    with (report_dir / "results.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fields)
        writer.writeheader()
        for case in results:
            for mode in ("baseline", "egglog", "arithmetic_baseline", "arithmetic_egglog"):
                if mode in case:
                    run = case[mode]
                    row = {"case": case["case"], "mode": mode, "status": run["status"],
                           "seconds": run["seconds"], "diagnostic": run["diagnostic"][:500].replace("\n", " ")}
                    row.update({k: v for k, v in run.get("metrics", {}).items() if k in fields})
                    row.update({f"ir_{k}": v for k, v in run.get("arithmetic_operations", {}).items()})
                    writer.writerow(row)
    paired = [r for r in results if all(r[m]["status"] == "success" for m in ("baseline", "egglog"))]
    lines = ["# Benchmark suite results", "", f"Attempted {len(results)} LLZK entry-point cases.", "",
             "Source syntax was adapted only in generated copies. No unsupported constraints were removed.", "",
             "| Mode | Success | Failure | Timeout |", "| --- | ---: | ---: | ---: |"]
    for mode in ("baseline", "egglog", "arithmetic_baseline", "arithmetic_egglog"):
        counts = Counter(r[mode]["status"] for r in results if mode in r)
        lines.append(f"| {mode} | {counts['success']} | {counts['failure'] + counts['measurement_failure']} | {counts['timeout']} |")
    lines += ["", f"Comparable R1CS pairs: {len(paired)}.", "",
              "Arithmetic-only operation counts are not R1CS costs. These runs do not verify witnesses or prove equivalence.", "",
              "See results.csv for every outcome and results.json for commands, source hashes, adaptations, and log paths.", ""]
    for repo in inventory:
        lines.append(f"- {repo['repository']}: {repo['description']}")
    lines += ["", "## Failure reasons", ""]
    for mode in ("baseline", "egglog", "arithmetic_egglog"):
        counts = Counter(r[mode]["failure_reason"] for r in results
                         if mode in r and r[mode]["status"] != "success")
        lines.append(f"{mode}:")
        lines.append("")
        lines.extend(f"- {count}: {reason}" for reason, count in counts.most_common(8))
        lines.append("")
    (report_dir / "README.md").write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--benchmark-dir", type=Path, default=ROOT / "benchmarks")
    parser.add_argument("--artifacts", type=Path, default=ROOT / "build/benchmark-suite")
    parser.add_argument("--report", type=Path, default=ROOT / "reports/benchmark-suite")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--generated-dir", type=Path, action="append", default=[],
                        help="Also lower LLZK artifacts produced by source frontends")
    parser.add_argument("--skip-checked-in", action="store_true",
                        help="Process only the generated-dir inputs")
    parser.add_argument("--settle-seconds", type=int, default=0,
                        help="Ignore recently modified generated files while frontends are running")
    parser.add_argument("--no-arithmetic-fallback", action="store_true",
                        help="Record R1CS failures without extra arithmetic-only runs")
    parser.add_argument("--acir2llzk", type=Path,
                        help="Re-emit assembly from saved ACIR if Noir bytecode cannot be decoded")
    parser.add_argument("--retry-preparation-failures", action="store_true",
                        help="Retry bytecode inputs previously measured without normalized assembly")
    args = parser.parse_args()
    sources = [] if args.skip_checked_in else sorted(args.benchmark_dir.resolve().rglob("*.llzk"))
    checked_in_count = len(sources)
    generated = set()
    for directory in args.generated_dir:
        generated.update(p for p in directory.resolve().rglob("*.llzk")
                         if time.time() - p.stat().st_mtime >= args.settle_seconds)
    sources += sorted(generated)
    args.report.mkdir(parents=True, exist_ok=True)
    (args.report / "run_info.json").write_text(json.dumps({
        "command": sys.argv, "python": sys.version,
        "binary_sha256": hashlib.sha256(args.binary.read_bytes()).hexdigest(),
        "jobs": args.jobs, "timeout_seconds": args.timeout,
        "submodules": subprocess.check_output(["git", "submodule", "status"], cwd=ROOT, text=True),
    }, indent=2) + "\n")
    tasks, inventory = [], []
    for source in sources:
        if ".git" in source.parts:
            continue
        if source in generated:
            # Frontends select llzk.main themselves. Decode and prepare these
            # potentially large modules inside workers instead of serially.
            tasks.append((source, None, ["frontend-selected llzk.main; re-emit assembly for saved Noir ACIR when needed"]))
            continue
        try:
            original = read_source(source, args.binary.resolve(), args.artifacts.resolve(), args.timeout,
                                   args.acir2llzk.resolve() if args.acir2llzk else None)
        except (ValueError, UnicodeDecodeError, subprocess.TimeoutExpired) as error:
            tasks.append((source, None, [str(error)[:1200]]))
            continue
        migrated, changes = adapt(original)
        if source.read_bytes().startswith(b"ML\xefR"):
            changes.insert(0, "decode MLIR bytecode or re-emit assembly from identical saved ACIR")
        # Benchmark AIR files may contain several independent opcode structs.
        entries = [None] if "llzk.main" in migrated else re.findall(r"(?m)^  struct.def\s+@([\w.$-]+)", migrated)
        for entry in entries or [None]:
            tasks.append((source, entry, changes))
    inventory.append({"repository": "llzk-benchmarks", "description": f"{checked_in_count} checked-in LLZK files; {len(sources) - checked_in_count} generated LLZK files; {len(tasks)} selected entries."})
    for repo, filename in (("circom-benchmarks", "metadata/self.json"), ("noir-benchmarks", "benchmark_metadata.json")):
        path = args.benchmark_dir / repo / filename
        if path.exists():
            entries = json.loads(path.read_text())
            enabled = [e for e in entries if e.get("enabled") is True]
            inventory.append({"repository": repo, "description": f"{len(enabled)} enabled metadata entries; requires source frontend.",
                              "entries": enabled})
    results = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = []
        for source, entry, changes in tasks:
            identity = str(source.relative_to(ROOT)) + (f"::{entry}" if entry else "")
            cached = args.artifacts / hashlib.sha256(identity.encode()).hexdigest()[:16] / "result.json"
            existing = json.loads(cached.read_text()) if args.resume and cached.exists() else None
            valid = existing and existing["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
            valid = valid and all(existing[m].get("exit_code") not in (-2, 130) for m in ("baseline", "egglog"))
            if valid and args.retry_preparation_failures:
                valid = Path(existing["baseline"]["command"][1]).name == "input.llzk"
            if valid:
                results.append(existing)
            else:
                futures.append(pool.submit(run_case, args.binary.resolve(), source, entry, changes,
                                           args.artifacts.resolve(), args.timeout, not args.no_arithmetic_fallback,
                                           args.acir2llzk.resolve() if args.acir2llzk else None))
        try:
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                print(f"[{len(results)}/{len(tasks)}] {result['case']}: baseline={result['baseline']['status']} egglog={result['egglog']['status']}", flush=True)
                write_report(args.report, sorted(results, key=lambda r: r["case"]), inventory)
        except KeyboardInterrupt:
            for future in futures:
                future.cancel()
            raise
    write_report(args.report, sorted(results, key=lambda r: r["case"]), inventory)


if __name__ == "__main__":
    main()
