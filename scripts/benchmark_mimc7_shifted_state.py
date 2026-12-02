"""Compare circomlib MiMC7 with a hand-written shifted-state circuit."""

import argparse
import json
from pathlib import Path
import random
import re
import subprocess
from tempfile import TemporaryDirectory

from benchmark_mimc7 import CONSTANTS, PRIME, ROOT, R1CS, compile_circuit, compute_witness, reference


CIRCOMLIB = (ROOT / "benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib"
             / "circuits/mimc.circom")


def shifted_state(source):
    start = source.index("    var t;")
    end = source.index("\n}", start)
    return source[:start] + """    var t;
    signal t2[nrounds];
    signal t4[nrounds];
    signal t6[nrounds];
    signal nextBase[nrounds-1];

    for (var i=0; i<nrounds; i++) {
        t = (i==0) ? k+xin : nextBase[i-1];
        t2[i] <== t*t;
        t4[i] <== t2[i]*t2[i];
        t6[i] <== t4[i]*t2[i];
        if (i<nrounds-1) {
            nextBase[i] <== t6[i]*t + k + c[i+1];
        } else {
            out <== t6[i]*t + k;
        }
    }""" + source[end:]


def measure(compiler, directory, source, vectors):
    directory.mkdir()
    (directory / "mimc.circom").write_text(source + "\ncomponent main = MiMC7(91);\n")
    compile_result = subprocess.run(
        [compiler, "mimc.circom", "--O2", "--r1cs", "--json", "--wasm"],
        cwd=directory, check=True, capture_output=True, text=True, timeout=60,
    )
    wires = int(re.search(r"wires:\s*(\d+)", compile_result.stdout)[1])
    constraints = json.loads((directory / "mimc_constraints.json").read_text())["constraints"]

    # Use Circom's witness generator, then check the emitted rows independently.
    witness_script = """
        const fs = require('node:fs');
        const build = require('./mimc_js/witness_calculator.js');
        (async () => {
            const calculator = await build(fs.readFileSync('./mimc_js/mimc.wasm'));
            const witnesses = [];
            for (const [xin, k] of JSON.parse(fs.readFileSync(0, 'utf8'))) {
                const witness = await calculator.calculateWitness({xin, k}, true);
                witnesses.push(witness.map(String));
            }
            process.stdout.write(JSON.stringify(witnesses));
        })().catch(error => { console.error(error); process.exitCode = 1; });
    """
    result = subprocess.run(
        ["node", "-e", witness_script], cwd=directory, check=True, capture_output=True,
        input=json.dumps([[str(message), str(key)] for message, key in vectors]),
        text=True, timeout=60,
    )
    for (message, key), encoded in zip(vectors, json.loads(result.stdout), strict=True):
        witness = list(map(int, encoded))
        if len(witness) != wires or witness[1] != reference(message, key):
            raise AssertionError("Circom witness differs from the independent MiMC7 reference")
        for row in constraints:
            a, b, c = (sum(int(coefficient) * witness[int(wire)]
                           for wire, coefficient in form.items()) for form in row)
            if (a * b - c) % PRIME:
                raise AssertionError("Circom witness violates an emitted R1CS row")

    return {"rows": len(constraints), "columns_including_one": wires,
            "nnz_total": sum(len(form) for row in constraints for form in row)}


def circomlib_llzk():
    """Transcribe the original Circom constraints with the same explicit wires."""
    members = ["struct.member @out : !F {llzk.pub}"]
    compute = ["%self = struct.new : <@Main>"]
    constrain = []
    for round_index, constant in enumerate(CONSTANTS):
        prefix = f"%r{round_index}"
        state = "%xin" if round_index == 0 else f"%r{round_index - 1}state"
        operations = [f"{prefix}keyed = felt.add {state}, %key : !F, !F"]
        base = f"{prefix}keyed"
        if constant:
            operations.extend([f"{prefix}constant = felt.const {constant} : <\"bn128\">",
                               f"{prefix}base = felt.add {base}, {prefix}constant : !F, !F"])
            base = f"{prefix}base"
        compute.extend(operations)
        constrain.extend(operations)
        for exponent, lhs, rhs in ((2, base, base), (4, f"{prefix}p2", f"{prefix}p2"),
                                   (6, f"{prefix}p4", f"{prefix}p2"), (7, f"{prefix}p6", base)):
            final = exponent == 7 and round_index == len(CONSTANTS) - 1
            value = f"{prefix}result{exponent}"
            logical = f"{prefix}state" if exponent == 7 else f"{prefix}p{exponent}"
            member = "out" if final else logical[1:]
            product = f"felt.mul {lhs}, {rhs} : !F, !F"
            compute_value = value if final else logical
            compute.append(f"{compute_value} = {product}")
            constrain.append(f"{value} = {product}")
            if not final:
                members.append(f"struct.member @{member} : !F {{signal}}")
            else:
                operation = f"{prefix}output = felt.add {value}, %key : !F, !F"
                compute.append(operation)
                constrain.append(operation)
                value = f"{prefix}output"
                compute_value = value
            compute.append(f"struct.writem %self[@{member}] = {compute_value} : <@Main>, !F")
            constrain.extend([f"{logical} = struct.readm %self[@{member}] : <@Main>, !F",
                              f"constrain.eq {logical}, {value} : !F, !F"])

    declarations = "\n    ".join(members)
    witness_body = "\n      ".join(compute)
    constraint_body = "\n      ".join(constrain)
    return f'''!F = !felt.type<"bn128">
module attributes {{llzk.lang, llzk.main = !struct.type<@Main>}} {{
  struct.def @Main {{
    {declarations}
    function.def @compute(%xin: !F, %key: !F) -> !struct.type<@Main> {{
      {witness_body}
      function.return %self : !struct.type<@Main>
    }}
    function.def @constrain(%self: !struct.type<@Main>, %xin: !F, %key: !F) {{
      {constraint_body}
      function.return
    }}
  }}
}}'''


def measure_llzk(compiler, directory, vectors):
    source = circomlib_llzk()
    report = {}
    for label, optimized in (("llzk", False), ("llzk_egglog", True)):
        snapshot, layout = directory / f"{label}.llzk", directory / f"{label}.csv"
        circuit = R1CS(compile_circuit(compiler, source, optimized, snapshot, layout))
        compute, mapping = snapshot.read_text(), layout.read_text()
        for message, key in vectors:
            witness = compute_witness(compute, mapping, message, key)
            if witness[1] != reference(message, key) or not circuit.satisfied(witness):
                raise AssertionError(f"{label}: incorrect witness or R1CS")
            witness[1] = (witness[1] + 1) % PRIME
            if circuit.satisfied(witness):
                raise AssertionError(f"{label}: accepted a corrupted public output")
        metrics = circuit.metrics()
        report[label] = {key: metrics[key] for key in ("rows", "columns_including_one", "nnz_total")}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", nargs="?", default="circom")
    parser.add_argument("--llzk", type=Path, help="also compare LLZK on the same circuit structure")
    args = parser.parse_args()
    compiler = str(Path(args.compiler).resolve()) if "/" in args.compiler else args.compiler
    source = CIRCOMLIB.read_text()
    rng = random.Random(6469)
    vectors = [(0, 0), (1, 2), (PRIME - 1, PRIME - 1)]
    vectors.extend((rng.randrange(PRIME), rng.randrange(PRIME)) for _ in range(10))
    with TemporaryDirectory(prefix="mimc7-circom-") as directory:
        root = Path(directory)
        report = {"circomlib": measure(compiler, root / "original", source, vectors),
                  "shifted_state": measure(compiler, root / "shifted", shifted_state(source), vectors),
                  "validation_vectors_per_case": len(vectors)}
        if args.llzk:
            report.update(measure_llzk(args.llzk.resolve(), root, vectors))
    print(json.dumps(report, indent=2))
