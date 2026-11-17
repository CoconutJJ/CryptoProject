"""Semantic and conservative-fallback tests for the compiled CoR pass.

Run with: python3 tests/test_cor.py build/llzk_mlir_app
Only the small straight-line field/R1CS subset used by these fixtures is
interpreted here; expected values come from independent iterative execution.
"""

import pathlib
import random
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
from benchmark_mimc7 import benchmark


BINARY = str(pathlib.Path(sys.argv.pop(1)).resolve())
ROOT = pathlib.Path(__file__).resolve().parents[1]
SSA = r"%[\w]+"


def run(source, *passes):
    result = subprocess.run(
        [BINARY, *passes], input=source, text=True, capture_output=True, timeout=20
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout


def fixture(body, yields="%na, %nb", lower=0, upper=10, step=1,
            iv_type="index", field=None, attributes=""):
    f = "!felt.type" if field is None else '!felt.type<"small">'
    module_attrs = "llzk.lang" if field is None else f'llzk.lang, llzk.fields = #felt.field<"small", {field}>'
    iv_annotation = "" if iv_type == "index" else f" : {iv_type}"
    return f"""module attributes {{{module_attrs}}} {{
      function.def @test(%a0: {f}, %b0: {f}, %x: {f}) -> ({f}, {f}) {attributes} {{
        %lb = arith.constant {lower} : {iv_type}
        %ub = arith.constant {upper} : {iv_type}
        %step = arith.constant {step} : {iv_type}
        %r:2 = scf.for %i = %lb to %ub step %step
            iter_args(%a = %a0, %b = %b0) -> ({f}, {f}){iv_annotation} {{
          {body.replace('!F', f)}
          scf.yield {yields} : {f}, {f}
        }}
        function.return %r#0, %r#1 : {f}, {f}
      }}
    }}"""


TRIANGULAR = """
%na = felt.add %a, %b : !F, !F
%nb = felt.add %b, %x : !F, !F
"""


def evaluate_fields(ir, inputs, prime):
    """Interpret the transformed straight-line function and return its results."""
    values = {f"%arg{i}": x % prime for i, x in enumerate(inputs)}
    for line in ir.splitlines():
        if match := re.search(rf"({SSA}) = felt.const\s+(-?\d+)", line):
            values[match[1]] = int(match[2]) % prime
        elif match := re.search(rf"({SSA}) = felt\.(add|sub|mul) ({SSA}), ({SSA})", line):
            a, b = values[match[3]], values[match[4]]
            values[match[1]] = {"add": a + b, "sub": a - b, "mul": a * b}[match[2]] % prime
        elif match := re.search(rf"({SSA}) = felt.neg ({SSA})", line):
            values[match[1]] = -values[match[2]] % prime
        elif "function.return" in line:
            return tuple(values[x] for x in re.findall(SSA, line))
    raise AssertionError("No return in transformed function")


def r1cs_satisfied(ir, inputs, output, prime):
    """Evaluate every row of the example's emitted R1CS, including bad outputs."""
    values = {f"%arg{i}": x % prime for i, x in enumerate(inputs)}
    rows = []
    for line in ir.splitlines():
        if match := re.search(rf"({SSA}) = r1cs.def 1 :", line):
            values[match[1]] = output % prime
        elif match := re.search(rf"({SSA}) = r1cs.const (-?\d+)", line):
            values[match[1]] = int(match[2]) % prime
        elif match := re.search(rf"({SSA}) = r1cs.to_linear ({SSA})", line):
            values[match[1]] = values[match[2]]
        elif match := re.search(rf"({SSA}) = r1cs.mul_const ({SSA}), (-?\d+)", line):
            values[match[1]] = values[match[2]] * int(match[3]) % prime
        elif match := re.search(rf"({SSA}) = r1cs.add ({SSA}), ({SSA})", line):
            values[match[1]] = (values[match[2]] + values[match[3]]) % prime
        elif match := re.search(rf"r1cs.constrain ({SSA}), ({SSA}), ({SSA})", line):
            rows.append(values[match[1]] * values[match[2]] % prime == values[match[3]])
    if not rows:
        raise AssertionError("No R1CS rows evaluated")
    return all(rows)


class CoRTests(unittest.TestCase):
    def test_triangular_over_small_fields(self):
        rng = random.Random(6469)
        for p in (2, 7, 97):
            for lower, upper, step in ((0, 0, 1), (5, 2, 1), (-3, 14, 3), (0, 20, 1)):
                source = fixture(TRIANGULAR, lower=lower, upper=upper, step=step, field=p)
                ir = run(source, "--zk-cor-condense")
                self.assertNotIn("scf.for", ir)
                for _ in range(20):
                    a, b, x = inputs = tuple(rng.randrange(p) for _ in range(3))
                    for _ in range(lower, upper, step):
                        a, b = (a + b) % p, (b + x) % p
                    self.assertEqual(evaluate_fields(ir, inputs, p), (a, b))

    def test_subtraction_scaling_and_negation(self):
        body = """
          %negative = felt.neg %x : !F
          %delta = felt.mul %b, %negative : !F, !F
          %na = felt.sub %a, %delta : !F, !F
          %nb = felt.add %x, %b : !F, !F
        """
        ir = run(fixture(body), "--zk-cor-condense")
        self.assertNotIn("scf.for", ir)
        for inputs in ((2, 3, 4), (0, 0, 0), (96, 95, 94)):
            a, b, x = inputs
            for _ in range(10):
                a, b = (a + b * x) % 97, (b + x) % 97
            self.assertEqual(evaluate_fields(ir, inputs, 97), (a, b))

    def test_cubic_recurrence_and_constant_increment(self):
        source = fixture(TRIANGULAR, upper=30, field=7)
        f = '!felt.type<"small">'
        source = source.replace(
            f"iter_args(%a = %a0, %b = %b0) -> ({f}, {f})",
            f"iter_args(%a = %a0, %b = %b0, %c = %x) -> ({f}, {f}, {f})",
        ).replace("%r:2 =", "%r:3 =").replace(
            f"%nb = felt.add %b, %x : {f}, {f}",
            f'''%nb = felt.add %b, %c : {f}, {f}
                %one = felt.const 1 : <"small">
                %nc = felt.add %c, %one : {f}, {f}''',
        ).replace(
            f"scf.yield %na, %nb : {f}, {f}",
            f"scf.yield %na, %nb, %nc : {f}, {f}, {f}",
        )
        ir = run(source, "--zk-cor-condense")
        self.assertNotIn("scf.for", ir)
        for inputs in ((2, 3, 4), (0, 0, 0), (6, 5, 4)):
            a, b, c = inputs
            for _ in range(30):
                a, b, c = (a + b) % 7, (b + c) % 7, (c + 1) % 7
            self.assertEqual(evaluate_fields(ir, inputs, 7), (a, b))

    def test_large_trip_count_is_not_enumerated(self):
        count = 10**12
        ir = run(fixture(TRIANGULAR, upper=count, iv_type="i64"), "--zk-cor-condense")
        self.assertNotIn("scf.for", ir)
        self.assertLess(len(ir), 4000)
        self.assertEqual(evaluate_fields(ir, (2, 3, 4), 97),
                         ((2 + count * 3 + count * (count - 1) // 2 * 4) % 97,
                          (3 + count * 4) % 97))

    def test_multiplicative_recurrences(self):
        body = """
          %factor = felt.add %x, %x : !F, !F
          %na = felt.mul %factor, %a : !F, !F
          %nb = felt.add %b, %x : !F, !F
        """
        for prime in (2, 7, 97):
            for count in (0, 1, 2, 3, 7, 16, 255):
                ir = run(fixture(body, upper=count, field=prime), "--zk-cor-condense")
                self.assertNotIn("scf.for", ir)
                for inputs in ((0, 0, 0), (2, 3, 1), (6, 5, 4)):
                    a, b, x = inputs
                    for _ in range(count):
                        a, b = a * (2 * x) % prime, (b + x) % prime
                    self.assertEqual(evaluate_fields(ir, inputs, prime), (a % prime, b % prime))

    def test_full_mimc7_and_shared_power_degree_lowering(self):
        # Evaluates all rows using the actual emitted auxiliary assignments.
        # Also regresses stale SSA-value caches in LLZK degree lowering.
        report = benchmark(pathlib.Path(BINARY), samples=2)
        baseline, cor = report["baseline"], report["cor"]
        self.assertLess(cor["rows"], baseline["rows"])
        self.assertLess(cor["nnz_total"], baseline["nnz_total"])
        self.assertLess(cor["columns_including_one"], baseline["columns_including_one"])
        self.assertEqual(cor["rows"], report["manual_chain_with_cleanup"]["rows"])

    def test_identity_and_idempotence(self):
        ir = run(fixture("", yields="%a, %b"), "--zk-cor-condense")
        self.assertEqual(evaluate_fields(ir, (2, 3, 4), 97), (2, 3))
        once = run(fixture(TRIANGULAR), "--zk-cor-condense", "--canonicalize")
        self.assertEqual(run(once, "--zk-cor-condense", "--canonicalize"), once)

    def test_effects_and_unsupported_recurrences_are_retained(self):
        cases = [
            (TRIANGULAR + "constrain.eq %a, %b : !F, !F", "attributes {function.allow_constraint}"),
            (TRIANGULAR + "%flag = arith.constant false\nbool.assert %flag", ""),
            ("%na = felt.mul %a, %a : !F, !F\n%nb = felt.add %b, %x : !F, !F", ""),
            ("%na = felt.add %a, %b : !F, !F\n%nb = felt.add %b, %a : !F, !F", ""),
            ("%na = felt.add %a, %b : !F, !F\n%nb = felt.mul %b, %x : !F, !F", ""),
            (TRIANGULAR + "%cast = cast.tofelt %i : index, !F", ""),
        ]
        for body, attrs in cases:
            with self.subTest(body=body):
                ir = run(fixture(body, attributes=attrs), "--zk-cor-condense")
                self.assertIn("scf.for", ir)
                self.assertEqual(ir, run(fixture(body, attributes=attrs)))

        # Even when unreachable, the conservative whitelist keeps the loop.
        source = fixture(TRIANGULAR + "%flag = arith.constant false\nbool.assert %flag", upper=0)
        self.assertIn("scf.for", run(source, "--zk-cor-condense"))

    def test_unknown_calls_and_storage_writes_are_retained(self):
        source = (ROOT / "examples/cor_triangular.llzk").read_text()
        source = source.replace(
            "%next_a = felt.add %a, %b",
            "struct.writem %self[@out] = %a : !struct.type<@Main>, !felt.type\n"
            "        %next_a = felt.add %a, %b", 1,
        )
        ir = run(source, "--zk-cor-condense")
        self.assertIn("scf.for", ir)
        self.assertIn("struct.writem", ir)
        source = fixture(TRIANGULAR + "%unused = function.call @helper(%x) : (!F) -> !F")
        source = source.replace(
            "function.def @test",
            "function.def @helper(%x: !felt.type) -> !felt.type {\n"
            "function.return %x : !felt.type\n}\nfunction.def @test", 1,
        )
        self.assertEqual(run(source, "--zk-cor-condense"), run(source))

    def test_limits_dynamic_bounds_and_overflow(self):
        self.assertIn("scf.for", run(fixture(TRIANGULAR), "--zk-cor-condense=max-degree=1"))
        self.assertIn("scf.for", run(fixture(TRIANGULAR), "--zk-cor-condense=max-nodes=1"))
        source = fixture(TRIANGULAR, lower=120, upper=127, step=5, iv_type="i8")
        self.assertIn("scf.for", run(source, "--zk-cor-condense"))
        source = fixture(TRIANGULAR).replace(
            "%x: !felt.type)", "%x: !felt.type, %bound: index)"
        ).replace("to %ub step", "to %bound step")
        self.assertIn("scf.for", run(source, "--zk-cor-condense"))

    def test_example_through_r1cs_and_witness_snapshot(self):
        source = (ROOT / "examples/cor_triangular.llzk").read_text()
        baseline = run(source, "--llzk-constraint-flattening-r1cs-lowering")
        with tempfile.TemporaryDirectory() as directory:
            snapshot = pathlib.Path(directory) / "witness.llzk"
            layout = pathlib.Path(directory) / "layout.csv"
            optimized = run(source, "--zk-cor-condense",
                            f"--llzk-constraint-flattening-r1cs-lowering=output-llzk={snapshot} output-layout={layout}")
            self.assertIn("@compute", snapshot.read_text())
            self.assertNotIn("scf.for", snapshot.read_text())
            self.assertIn("access_path,llzk_layout_id,r1cs_wire_id", layout.read_text())
        self.assertEqual(optimized.count("r1cs.constrain "), 1)
        self.assertEqual(baseline.count("r1cs.constrain "), 1)
        for a, b, x in ((2, 3, 4), (0, 0, 0), (96, 95, 94)):
            expected = a
            running_b = b
            for _ in range(10):
                expected, running_b = expected + running_b, running_b + x
            for ir in (baseline, optimized):
                for p in (2, 7, 97):
                    self.assertTrue(r1cs_satisfied(ir, (a, b, x), expected, p))
                    self.assertFalse(r1cs_satisfied(ir, (a, b, x), expected + 1, p))


if __name__ == "__main__":
    unittest.main()
