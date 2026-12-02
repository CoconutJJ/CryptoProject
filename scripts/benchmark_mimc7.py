"""Measure and validate the full 91-round MiMC7 egglog benchmark.

Uses Python's native modular pow as the independent arithmetic reference.
Counts actual canonical sparse matrix entries, not arithmetic IR operations.
"""

import argparse
import csv
import io
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PARAMETERS = json.loads((ROOT / "examples/mimc7_constants.json").read_text())
PRIME = int(PARAMETERS["prime"])
CONSTANTS = tuple(map(int, PARAMETERS["constants"]))
SSA = r"%[\w]+"


def reference_trace(message, key):
    """Round states of the circomlib MiMC7 primitive."""
    state = message
    states = []
    for constant in CONSTANTS:
        state = pow((state + key + constant) % PRIME, 7, PRIME)
        states.append(state)
    return states


def reference(message, key):
    """circomlib MiMC7 primitive, including the final key addition."""
    return (reference_trace(message, key)[-1] + key) % PRIME


def compile_circuit(binary, source, optimized, snapshot, layout, cleanup=False):
    outputs = f"output-llzk={snapshot} output-layout={layout}"
    if optimized:
        passes = [f"--zk-optimize-r1cs={outputs}"]
    elif cleanup:
        passes = ["--llzk-constraint-flattening", "--canonicalize", "--cse",
                   "--llzk-poly-lowering-pass=main-only=true max-degree=2",
                   f"--llzk-r1cs-lowering={outputs}", "--cse"]
    else:
        passes = [f"--llzk-constraint-flattening-r1cs-lowering={outputs}"]
    process = subprocess.run([str(binary), *passes], input=source, text=True,
                             capture_output=True, timeout=60)
    if process.returncode:
        raise RuntimeError(process.stderr)
    return process.stdout


class R1CS:
    """Decode the linear-expression subset emitted by the LLZK R1CS converter."""

    def __init__(self, ir):
        signals, expressions = {}, {}
        self.rows = []
        input_line = next(line for line in ir.splitlines() if "r1cs.circuit" in line)
        inputs = re.findall(SSA, input_line)
        labels = re.search(r"r1cs.input_labels = array<i64: ([\d, ]+)>", ir)
        if not labels:
            raise ValueError("Missing input wire labels")
        signals.update(zip(inputs, map(int, labels[1].split(","))))

        def normalize(terms):
            return {wire: coefficient % PRIME for wire, coefficient in terms.items()
                    if coefficient % PRIME}

        for line in ir.splitlines():
            if match := re.search(rf"({SSA}) = r1cs.def (\d+) :", line):
                signals[match[1]] = int(match[2])
            elif match := re.search(rf"({SSA}) = r1cs.const (-?\d+)", line):
                expressions[match[1]] = normalize({0: int(match[2])})
            elif match := re.search(rf"({SSA}) = r1cs.to_linear ({SSA})", line):
                expressions[match[1]] = {signals[match[2]]: 1}
            elif match := re.search(rf"({SSA}) = r1cs.mul_const ({SSA}), (-?\d+)", line):
                expressions[match[1]] = normalize({
                    wire: coefficient * int(match[3])
                    for wire, coefficient in expressions[match[2]].items()})
            elif match := re.search(rf"({SSA}) = r1cs.add ({SSA}), ({SSA})", line):
                terms = expressions[match[2]].copy()
                for wire, coefficient in expressions[match[3]].items():
                    terms[wire] = terms.get(wire, 0) + coefficient
                expressions[match[1]] = normalize(terms)
            elif match := re.search(rf"r1cs.constrain ({SSA}), ({SSA}), ({SSA})", line):
                self.rows.append(tuple(expressions[match[i]] for i in (1, 2, 3)))
            elif "r1cs." in line and not any(
                    marker in line for marker in ("r1cs.circuit", "r1cs.input_labels")):
                raise ValueError(f"Unsupported R1CS operation: {line}")
        if not self.rows:
            raise ValueError("No rows parsed")
        self.columns = 1 + max(signals.values())

    def metrics(self):
        counts = [sum(len(row[i]) for row in self.rows) for i in range(3)]
        return {"rows": len(self.rows), "columns_including_one": self.columns,
                "internal_variables": self.columns - 4,
                "round_state_variables": 91,
                "auxiliary_variables": self.columns - 95,
                "nnz_A": counts[0], "nnz_B": counts[1], "nnz_C": counts[2],
                "nnz_total": sum(counts)}

    def satisfied(self, witness):
        def dot(terms):
            return sum(coefficient * witness[wire] for wire, coefficient in terms.items()) % PRIME
        return all(dot(a) * dot(b) % PRIME == dot(c) for a, b, c in self.rows)


def compute_witness(snapshot, layout, message, key):
    """Evaluate generated straight-line auxiliary assignments in main @compute.

    The original MiMC helper call is evaluated using the independent reference.
    Extracted arithmetic is evaluated independently from the original loops.
    """
    main = re.search(r"llzk.main = !struct.type<@([^>]+)>", snapshot)[1]
    body = snapshot.split(f"struct.def @{main} {{", 1)[1]
    body = body.split("function.def @compute", 1)[1].split("function.def @constrain", 1)[0]
    values = {"%arg0": message % PRIME, "%arg1": key % PRIME}
    members = {}
    for line in body.splitlines():
        if match := re.search(rf"({SSA}) = felt.const\s+(-?\d+)", line):
            values[match[1]] = int(match[2]) % PRIME
        elif match := re.search(rf"({SSA}) = arith.constant (-?\d+) : index", line):
            values[match[1]] = int(match[2])
        elif match := re.search(rf"({SSA}) = felt\.(add|sub|mul) ({SSA}), ({SSA})", line):
            a, b = values[match[3]], values[match[4]]
            values[match[1]] = {"add": a + b, "sub": a - b, "mul": a * b}[match[2]] % PRIME
        elif match := re.search(rf"({SSA}) = felt.neg ({SSA})", line):
            values[match[1]] = -values[match[2]] % PRIME
        elif match := re.search(rf"({SSA}) = function.call @mimc7_trace[\w]*\(({SSA}), ({SSA})\)", line):
            values[match[1]] = reference_trace(values[match[2]], values[match[3]])
        elif match := re.search(rf"({SSA}) = array.new ([^:]+):", line):
            values[match[1]] = [values[name] for name in re.findall(SSA, match[2])]
        elif match := re.search(rf"({SSA}) = struct.readm {SSA}\[@([\w]+)\]", line):
            values[match[1]] = members[match[2]]
        elif match := re.search(rf"({SSA}) = array.read ({SSA})\[({SSA})\]", line):
            values[match[1]] = values[match[2]][values[match[3]]]
        elif match := re.search(rf"struct.writem {SSA}\[@([\w]+)\] = ({SSA})", line):
            members[match[1]] = values[match[2]]
        elif " = " in line and "struct.new" not in line:
            raise ValueError(f"Unsupported compute operation: {line}")
    wires = {0: 1}
    for row in csv.DictReader(io.StringIO(layout)):
        path, wire = row["access_path"], int(row["r1cs_wire_id"])
        if path == "arg1":
            wires[wire] = message % PRIME
        elif path == "arg2":
            wires[wire] = key % PRIME
        else:
            member = re.fullmatch(r'main\["([\w]+)"\](?:\[(\d+)\])?', path)
            if not member:
                raise ValueError(f"Unsupported storage path: {path}")
            value = members[member[1]]
            wires[wire] = value if member[2] is None else value[int(member[2])]
    return wires


def manually_chained(source):
    """Use circomlib's four-multiplication S-box as a stronger reference."""
    start = source.index("    %power = scf.for")
    end = source.index("    function.return %power", start)
    return source[:start] + """    %t2 = felt.mul %base, %base : !F, !F
    %t4 = felt.mul %t2, %t2 : !F, !F
    %t6 = felt.mul %t4, %t2 : !F, !F
    %power = felt.mul %t6, %base : !F, !F
""" + source[end:]


def benchmark(binary, samples=5):
    # Published circomlibjs tests anchor the independently written pow oracle
    # and the copied numeric constants to the actual cryptographic construction.
    # https://github.com/iden3/circomlibjs/blob/main/test/mimc7.js
    for messages, expected in (
        ([1, 2], "b91ebbd35d7448ecc13e75a7ceb1ce5bbe428090acfae0da2c3867a874ce6ea"),
        ([1, 2, 3, 4], "19ce9298d9e8ada63b2fb30c938d25cc9116aca2795f8b90fd9530687b4ad075"),
    ):
        state = 0
        for message in messages:
            state = (state + message + reference(message, state)) % PRIME
        if state != int(expected, 16):
            raise AssertionError("Native oracle disagrees with circomlibjs test vector")
    source = (ROOT / "examples/cor_mimc7.llzk").read_text()
    rng = random.Random(6469)
    vectors = [(0, 0), (1, 2), (PRIME - 1, PRIME - 1)]
    vectors += [(1, 0), (2, (1 + reference(1, 0)) % PRIME)]
    vectors += [(rng.randrange(PRIME), rng.randrange(PRIME)) for _ in range(samples)]
    report = {}
    cases = [("baseline", False, False, source), ("egglog", True, False, source),
             ("baseline_with_cleanup", False, True, source),
             ("manual_chain_with_cleanup", False, True, manually_chained(source))]
    with tempfile.TemporaryDirectory(prefix="mimc7-egglog-") as directory:
        for name, optimized, cleanup, program in cases:
            snapshot, layout = Path(directory) / "witness.llzk", Path(directory) / "layout.csv"
            ir = compile_circuit(binary, program, optimized, snapshot, layout, cleanup)
            circuit = R1CS(ir)
            compute, mapping = snapshot.read_text(), layout.read_text()
            for message, key in vectors:
                witness = compute_witness(compute, mapping, message, key)
                if witness[1] != reference(message, key) or not circuit.satisfied(witness):
                    raise AssertionError(f"{name}: incorrect witness/circuit")
                wrong = witness.copy()
                wrong[1] = (wrong[1] + 1) % PRIME
                if circuit.satisfied(wrong):
                    raise AssertionError(f"{name}: accepted wrong output")
                auxiliary = witness.copy()
                auxiliary[circuit.columns - 1] = (auxiliary[circuit.columns - 1] + 1) % PRIME
                if circuit.satisfied(auxiliary):
                    raise AssertionError(f"{name}: accepted corrupted auxiliary")
            report[name] = circuit.metrics()
    report["validation_vectors_per_case"] = len(vectors)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.binary.resolve(), args.samples), indent=2))
