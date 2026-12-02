"""Compare stock Circom --O2 with the experimental Egglog row search."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from egglog_r1cs_search import metrics, optimize, read_circom, verify_trace


def measure(compiler, source):
    started = perf_counter()
    with TemporaryDirectory(prefix="egglog-r1cs-") as temporary:
        try:
            compile_result = subprocess.run(
                [compiler, str(source.resolve()), "--O2", "--r1cs", "-o", temporary],
                capture_output=True, text=True, timeout=25,
            )
        except subprocess.TimeoutExpired:
            return {"source": str(source), "status": "compile_timeout"}
        if compile_result.returncode:
            return {"source": str(source), "status": "compile_error",
                    "diagnostic": compile_result.stderr.strip()[:500]}
        rows, prime, wires, boundary = read_circom(Path(temporary) / source.with_suffix(".r1cs").name)
    compile_seconds = perf_counter() - started
    started = perf_counter()
    result = optimize(rows, prime, wires, boundary)
    verify_trace(rows, result, prime, wires, boundary)
    return {"source": str(source), "status": "success", "circom_O2": metrics(rows, wires),
            "egglog": metrics(result["constraints"], len(result["original_wire_ids"])),
            "steps": len(result["steps"]), "compile_seconds": round(compile_seconds, 3),
            "search_and_verify_seconds": round(perf_counter() - started, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler")
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    compiler = str(Path(args.compiler).resolve()) if "/" in args.compiler else args.compiler
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(lambda source: measure(compiler, source), args.sources))
    args.output.write_text(json.dumps(results, indent=2) + "\n")
    successes = [result for result in results if result["status"] == "success"]
    improvements = [result for result in successes if result["circom_O2"] != result["egglog"]]
    print(f"Compiled {len(successes)}/{len(results)} circuits. Improved {len(improvements)}.")
    for result in improvements:
        print(result["source"], result["circom_O2"], "->", result["egglog"])


if __name__ == "__main__":
    main()
