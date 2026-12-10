"""Arithmetic equivalence, MLIR integration, and actual R1CS regression tests."""

import itertools
import csv
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(sys.argv.pop(1)).resolve()
sys.path.insert(0, str(ROOT / "scripts"))
from egglog_optimizer import optimize_group
from benchmark_mimc7 import PRIME, R1CS, benchmark, compile_circuit, compute_witness, reference_trace
from benchmark_mimc7_shifted_state import circomlib_llzk, measure_llzk


def run(source, *passes, success=True):
    result = subprocess.run([str(BINARY), *passes], input=source, text=True,
                            capture_output=True, timeout=60)
    if success and result.returncode:
        raise AssertionError(result.stderr)
    if not success and not result.returncode:
        raise AssertionError("Expected pass failure")
    return result.stdout if success else result.stderr


def function(body, returns="%r", field='!felt.type<"bn128">', attrs=""):
    count = len(returns.split(","))
    types = ", ".join(["!F"] * count)
    flags = []
    if "constrain." in body:
        flags.append("function.allow_constraint")
    if "felt.inv" in body:
        flags.append("function.allow_non_native_field_ops")
    constraint_attr = " attributes {" + ", ".join(flags) + "}" if flags else ""
    return f"""module attributes {{llzk.lang{attrs}}} {{
 function.def @f(%x: !F, %y: !F, %z: !F) -> ({types}){constraint_attr} {{
 {body}
 function.return {returns} : {types}
 }}
}}""".replace("!F", field)


def evaluate_ir(ir, inputs, modulus):
    """Independent interpreter for the straight-line test functions."""
    header = next(line for line in ir.splitlines() if "function.def @f(" in line)
    values = dict(zip(re.findall(r"(%\w+):", header), inputs, strict=True))
    for line in ir.splitlines():
        if match := re.search(r"(%\w+) = felt.const\s+(-?\d+)", line):
            values[match[1]] = int(match[2]) % modulus
        elif match := re.search(r"(%\w+) = felt.(add|mul|sub) (%\w+), (%\w+)", line):
            a, b = values[match[3]], values[match[4]]
            values[match[1]] = {"add": a + b, "mul": a * b, "sub": a - b}[match[2]] % modulus
        elif match := re.search(r"(%\w+) = felt.neg (%\w+)", line):
            values[match[1]] = -values[match[2]] % modulus
        elif "function.return" in line:
            return tuple(values[name] for name in re.findall(r"%\w+", line))
    raise AssertionError("No return")


def evaluate_dag(group, inputs, modulus):
    values = []
    for node in group["nodes"]:
        op = node["op"]
        args = [values[i] for i in node.get("args", [])]
        if op == "leaf":
            value = inputs[node["leaf"]]
        elif op == "const":
            value = int(node["value"])
        elif op == "neg":
            value = -args[0]
        elif op == "add":
            value = args[0] + args[1]
        elif op == "sub":
            value = args[0] - args[1]
        else:
            value = args[0] * args[1]
        values.append(value % modulus)
    return tuple(values[i] for i in group["roots"])


class OptimizerTests(unittest.TestCase):
    def test_factoring_and_small_field_equivalence(self):
        body = """%a = felt.mul %x, %y : !F, !F
        %b = felt.mul %x, %z : !F, !F
        %r = felt.add %a, %b : !F, !F"""
        for prime in (2, 7, 97):
            with self.subTest(prime=prime):
                source = function(body, field='!felt.type<"test">',
                                  attrs=f', llzk.fields = #felt.field<"test", {prime}>')
                baseline = run(source)
                result = run(source, "--zk-egglog-opt", "--canonicalize", "--cse")
                self.assertEqual(result.count("felt.mul"), 1)
                vectors = itertools.product(range(prime), repeat=3) if prime < 10 else (
                    (0, 0, 0), (96, 96, 96), (12, 71, 9))
                for vector in vectors:
                    self.assertEqual(evaluate_ir(baseline, vector, prime),
                                     evaluate_ir(result, vector, prime))

    def test_peepholes_bigints_and_unspecified_field(self):
        for field, expected in (('!felt.type<"bn128">', 1), ("!felt.type", PRIME + 1)):
            source = function(f"""%a = felt.const {PRIME} : !F
            %b = felt.const 1 : !F
            %c = felt.add %a, %b : !F, !F
            %d = felt.sub %x, %x : !F, !F
            %e = felt.mul %d, %y : !F, !F
            %r = felt.add %c, %e : !F, !F""", field=field)
            result = run(source, "--zk-field-peephole", "--canonicalize")
            self.assertRegex(result, rf"felt.const\s+{expected}\b")
            self.assertNotRegex(result, r"felt\.(add|mul|sub)")

    def test_worker_random_dags(self):
        rng = random.Random(6469)
        for prime in (2, 7, 97, PRIME, None):
            for case in range(5):
                nodes = [{"op": "leaf", "leaf": i} for i in range(3)]
                nodes += [{"op": "const", "value": str(-2**260 + case)},
                          {"op": "const", "value": str((prime or PRIME) + 1)}]
                for _ in range(9):
                    op = rng.choice(("add", "sub", "neg", "mul"))
                    nodes.append({"op": op, "args": [rng.randrange(len(nodes))
                                                    for _ in range(1 if op == "neg" else 2)]})
                group = {"modulus": str(prime) if prime else "", "nodes": nodes,
                         "roots": [len(nodes) - 1, len(nodes) - 2, len(nodes) - 3]}
                output = optimize_group(group, {"iterations": 3, "max_nodes": 3000})
                statistics = output["statistics"]
                self.assertLessEqual(
                    (output["estimated_auxiliaries"], output["score"]),
                    (statistics["input_estimated_auxiliaries"], statistics["input_score"]),
                )
                for _ in range(12):
                    modulus = prime or 101
                    inputs = [rng.randrange(modulus) for _ in range(3)]
                    self.assertEqual(evaluate_dag(group, inputs, modulus),
                                     evaluate_dag(output, inputs, modulus))

    def test_worker_factors_differences_and_shares_powers(self):
        leaves = [{"op": "leaf", "leaf": i} for i in range(3)]
        difference = leaves + [
            {"op": "mul", "args": [0, 1]}, {"op": "mul", "args": [2, 0]},
            {"op": "sub", "args": [3, 4]},
        ]
        seventh_power = leaves[:1] + [{"op": "mul", "args": [i, 0]} for i in range(6)]
        for nodes, expected_auxiliaries, expected_products in (
            (difference, 0, 1), (seventh_power, 3, 4),
        ):
            with self.subTest(expected_products=expected_products):
                group = {"modulus": "7", "nodes": nodes, "roots": [len(nodes) - 1]}
                output = optimize_group(group, {})
                self.assertEqual(output["estimated_auxiliaries"], expected_auxiliaries)
                self.assertEqual(sum(node["op"] == "mul" for node in output["nodes"]),
                                 expected_products)
                for vector in itertools.product(range(7), repeat=3):
                    self.assertEqual(evaluate_dag(group, vector, 7),
                                     evaluate_dag(output, vector, 7))

    def test_worker_prefers_fewer_auxiliaries_over_arithmetic_sharing(self):
        nodes = [{"op": "leaf", "leaf": i} for i in range(3)]
        nodes += [{"op": "mul", "args": [0, 1]}, {"op": "mul", "args": [0, 2]},
                  {"op": "add", "args": [3, 4]}]
        # Both products have their own uses. Keeping them shared in the sum
        # saves a multiplication but requires an auxiliary in that equation.
        group = {"nodes": nodes, "roots": [3, 4, 5]}
        output = optimize_group(group, {})
        statistics = output["statistics"]
        self.assertEqual(statistics["input_estimated_auxiliaries"], 1)
        self.assertEqual(output["estimated_auxiliaries"], 0)
        self.assertGreater(output["score"], statistics["input_score"])

    def test_shared_roots_and_dominance(self):
        source = function("""%a = felt.mul %x, %y : !F, !F
        %b = felt.mul %y, %x : !F, !F
        %r = felt.add %a, %z : !F, !F""", returns="%a, %b, %r")
        result = run(source, "--zk-egglog-opt", "--canonicalize", "--cse")
        self.assertEqual(result.count("felt.mul"), 1)
        self.assertEqual(evaluate_ir(result, (3, 4, 5), PRIME), (12, 12, 17))
        # First root is consumed before a later leaf is defined. Extraction
        # must emit shared arithmetic where its leaves dominate the uses.
        source = function("""%a = felt.mul %x, %y : !F, !F
        constrain.eq %a, %z : !F, !F
        %late = felt.inv %z : !F
        %b = felt.mul %x, %late : !F, !F
        %r = felt.add %a, %b : !F, !F""")
        result = run(source, "--zk-egglog-opt", "--canonicalize", "--cse")
        self.assertIn("felt.inv", result)
        self.assertIn("constrain.eq", result)

    def test_assertions_are_not_assumptions(self):
        source = function("""%a = felt.mul %x, %y : !F, !F
        %b = felt.mul %x, %z : !F, !F
        constrain.eq %a, %b : !F, !F
        %r = felt.sub %a, %b : !F, !F""")
        result = run(source, "--zk-egglog-opt", "--zk-field-peephole", "--canonicalize", "--cse")
        assertion = next(line for line in result.splitlines() if "constrain.eq" in line)
        lhs, rhs = re.findall(r"%\w+", assertion)
        self.assertNotEqual(lhs, rhs)
        self.assertEqual(evaluate_ir(result, (2, 3, 5), PRIME), (PRIME - 4,))

    def test_nondeterministic_leaves_are_distinct(self):
        source = function("""%a = llzk.nondet : !F
        %b = llzk.nondet : !F
        %p = felt.mul %a, %x : !F, !F
        %q = felt.mul %b, %x : !F, !F
        constrain.eq %p, %y : !F, !F
        constrain.eq %q, %z : !F, !F
        %r = felt.sub %p, %q : !F, !F""")
        result = run(source, "--zk-egglog-opt", "--canonicalize", "--cse")
        self.assertEqual(result.count("llzk.nondet"), 2)
        self.assertEqual(result.count("constrain.eq"), 2)
        self.assertEqual(result.count("felt.mul"), 2)

    def test_soft_saturation_budget_returns_equivalent_dag(self):
        nodes = [{"op": "leaf", "leaf": i} for i in range(3)]
        nodes += [{"op": "mul", "args": [0, 1]}, {"op": "mul", "args": [0, 2]},
                  {"op": "add", "args": [3, 4]}]
        group = {"modulus": "7", "nodes": nodes, "roots": [5]}
        output = optimize_group(group, {"iterations": 10, "max_nodes": 1})
        self.assertTrue(output["statistics"]["node_limit_hit"])
        for vector in itertools.product(range(7), repeat=3):
            self.assertEqual(evaluate_dag(group, vector, 7), evaluate_dag(output, vector, 7))

    def test_nested_control_flow_is_retained(self):
        source = function("""%zero = arith.constant 0 : index
        %one = arith.constant 1 : index
        %two = arith.constant 2 : index
        %r = scf.for %i = %zero to %two step %one iter_args(%acc = %x) -> !F {
          %a = felt.mul %acc, %y : !F, !F
          scf.yield %a : !F
        }""")
        result = run(source, "--zk-egglog-opt")
        self.assertIn("scf.for", result)

    def test_worker_failure_and_input_budget_are_reported(self):
        source = function("%r = felt.mul %x, %y : !F, !F")
        error = run(source, "--zk-egglog-opt=worker=/nonexistent/egglog.py", success=False)
        self.assertIn("egglog worker failed", error)
        error = run(source, "--zk-egglog-opt=max-nodes=1", success=False)
        self.assertIn("exceeds max-nodes", error)

    def test_worker_timeout_and_malformed_dag(self):
        source = function("%r = felt.mul %x, %y : !F, !F")
        with tempfile.TemporaryDirectory() as directory:
            worker = Path(directory) / "worker.py"
            worker.write_text("import time\ntime.sleep(5)\n")
            error = run(source, f"--zk-egglog-opt=worker={worker} timeout=1", success=False)
            self.assertIn("egglog worker failed", error)
            worker.write_text('''import json, sys
from pathlib import Path
Path(sys.argv[2]).write_text(json.dumps({"groups": [{
    "nodes": [{"op": "mul", "args": [0, 0]}], "roots": [0]}]}))
''')
            error = run(source, f"--zk-egglog-opt=worker={worker}", success=False)
            self.assertIn("not a topological DAG", error)

    def test_actual_factoring_r1cs_and_invalid_outputs(self):
        source = (ROOT / "examples/arithmetic_factor.llzk").read_text()
        circuits = []
        with tempfile.TemporaryDirectory() as directory:
            for optimized in (False, True):
                snapshot, layout = Path(directory) / "w.llzk", Path(directory) / "l.csv"
                circuit = R1CS(compile_circuit(BINARY, source, optimized, snapshot, layout))
                circuits.append(circuit)
                self.assertTrue(snapshot.stat().st_size)
                self.assertTrue(layout.stat().st_size)
                for x, y, z in ((0, 0, 0), (2, 3, 5), (PRIME - 1, 2, PRIME - 1)):
                    output = x * (y + z) % PRIME
                    witness = {0: 1, 1: output, 2: x, 3: y, 4: z}
                    if not optimized:
                        witness[5] = x * y % PRIME
                    self.assertTrue(circuit.satisfied(witness))
                    witness[1] = (output + 1) % PRIME
                    self.assertFalse(circuit.satisfied(witness))
        self.assertEqual([len(c.rows) for c in circuits], [2, 1])
        self.assertEqual([c.columns for c in circuits], [6, 5])
        self.assertEqual([sum(len(v) for row in c.rows for v in row) for c in circuits], [7, 4])

    def test_row_search_projects_witness_layout(self):
        source = (ROOT / "tests/fixtures/r1cs_row_search.llzk").read_text()
        with tempfile.TemporaryDirectory() as directory:
            snapshot, layout = Path(directory) / "w.llzk", Path(directory) / "layout.csv"
            outputs = f"output-llzk={snapshot} output-layout={layout}"
            before = R1CS(run(source, f"--zk-optimize-r1cs=row-search=false {outputs}"))
            original_snapshot = snapshot.read_text()
            with layout.open() as stream:
                original = {row["access_path"]: int(row["r1cs_wire_id"])
                            for row in csv.DictReader(stream)}
            after = R1CS(run(source, f"--zk-optimize-r1cs={outputs}"))
            with layout.open() as stream:
                projection = {row["access_path"]: int(row["r1cs_wire_id"])
                              for row in csv.DictReader(stream)}
            self.assertEqual(original_snapshot, snapshot.read_text())
            self.assertEqual(original['main["square"]'], 6)
            self.assertEqual(projection['main["square"]'], 5)
            self.assertNotIn('main["product"]', projection)
            self.assertEqual((len(before.rows), before.columns), (3, 7))
            self.assertEqual((len(after.rows), after.columns), (2, 6))
            for x, y, z in itertools.product(range(4), repeat=3):
                values = {"arg1": x, "arg2": y, "arg3": z,
                          'main["out"]': x * (y + z), 'main["product"]': x * y,
                          'main["square"]': z * z}
                witness = {0: 1, **{index: values[path] for path, index in original.items()}}
                self.assertTrue(before.satisfied(witness))
                witness = {0: 1, **{index: values[path] for path, index in projection.items()}}
                self.assertTrue(after.satisfied(witness))
                witness[1] += 1
                self.assertFalse(after.satisfied(witness))

    def test_full_mimc7(self):
        report = benchmark(BINARY, samples=3)
        self.assertEqual(report["baseline"]["rows"], 547)
        self.assertEqual(report["baseline_with_cleanup"]["rows"], 547)
        self.assertEqual(report["egglog"]["rows"], 365)
        self.assertEqual(report["egglog"]["columns_including_one"], 368)
        self.assertEqual(report["manual_chain_with_cleanup"]["nnz_total"], 1638)
        self.assertEqual(report["egglog"]["nnz_total"], 1278)

    def test_mimc7_wire_shifts_match_handwritten_circom(self):
        with tempfile.TemporaryDirectory() as directory:
            report = measure_llzk(BINARY, Path(directory), [(0, 0), (1, 2), (PRIME - 1, PRIME - 1)])
        self.assertEqual(report["llzk"], {
            "rows": 364, "columns_including_one": 367, "nnz_total": 1636,
        })
        self.assertEqual(report["llzk_egglog"], {
            "rows": 364, "columns_including_one": 367, "nnz_total": 1276,
        })

    def test_wire_shift_preserves_public_round_state(self):
        source = circomlib_llzk().replace("@r0state : !F {signal}", "@r0state : !F {llzk.pub}")
        with tempfile.TemporaryDirectory() as directory:
            snapshot, layout = Path(directory) / "w.llzk", Path(directory) / "l.csv"
            circuit = R1CS(compile_circuit(BINARY, source, True, snapshot, layout))
            witness = compute_witness(snapshot.read_text(), layout.read_text(), 7, 11)
        self.assertEqual(witness[2], reference_trace(7, 11)[0])
        self.assertTrue(circuit.satisfied(witness))
        self.assertEqual(circuit.metrics()["nnz_total"], 1280)


if __name__ == "__main__":
    unittest.main(verbosity=2)
