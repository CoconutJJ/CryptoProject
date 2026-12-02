# Run setup and interpretation

The complete batch attempts the 79 checked-in LLZK files (109 struct entry
points), all 319 enabled Circom metadata entries, and all 147 Noir metadata
groups. The latter expand to 199 binary packages. Noir's 20 originally disabled
groups were enabled only in a generated copy under `build/frontends/`; the
benchmark submodules were not edited.

Frontend generation finished with these outcomes, using four parallel jobs:

| Frontend | Cases | LLZK generated | Error | Timeout |
| --- | ---: | ---: | ---: | ---: |
| Circom | 319 | 258 | 0 | 61 |
| Noir | 199 | 125 | 41 | 33 |

The timeout was 20 seconds per frontend stage: one Circom invocation, or each
of Nargo compilation and ACIR-to-LLZK conversion. Dependency fetching and cache
lock waits count toward the Nargo limit. Outcomes apply to these bounds and
this environment, rather than establishing that a program can never compile.
Frontends' CSV files and binary/source provenance are in [frontends/](frontends/).

The LLZK optimizer uses the existing `lib/llzk-lib` submodule plus the documented
degree-lowering lifetime patch, in both baseline and optimized modes. No
optimizer source was changed during this batch. The initial generated-artifact
batch used four jobs and was resumed with eight; timings are diagnostic wall
times under concurrent load, not a controlled speed comparison.

The Circom frontend was built from `fbd9887967f8dfb8eb87049b346f4a700eed8888`.
The Noir adapter was built from `ea1b1b291c4bd50d457a4a806199ca612a4f5cd7`.
Nargo is `1.0.0-beta.19`, matching the adapter's pinned Noir revision
`74d6be658e1ad252f87943292ba09bdd4da80bd4`.
Both adapters were built locally against LLVM/MLIR 23.1.5 and the vendored
LLZK C API. The Noir adapter requires PCL support, built in a separate CMake
directory so the benchmark optimizer binary was unchanged.

The Noir adapter's pinned Rust bindings were missing the `MlirOpPassManager`
type import needed by the available LLZK C API. The exact local build fix is
[noir-bindings-compat.patch](noir-bindings-compat.patch); it changes only a Rust
type import. No circuit operations or constraints were changed for this fix.

Noir emits bytecode by default. Some of those files fail the current LLZK
bytecode reader (`expected mlir::ArrayAttr, but got ...`). For measurement, the
same adapter re-emits **assembly from the identical saved ACIR JSON** using
`--emit assembly`. Generated assembly is cached under the artifact directory.
Re-emission or parsing failures remain failures in the report.
Assembly re-emission is also capped at 45 seconds. The adapter's direct file
writer was too slow on large modules; affected preparations were retried using
its buffered stdout. This changes the output destination, not the IR.
One Circom invocation wrote a partial artifact before its frontend timeout;
that artifact was attempted for diagnostics and excluded from comparisons.

The matrix comparison uses:

```text
baseline: --llzk-constraint-flattening-r1cs-lowering
egglog:   --zk-optimize-r1cs
```

Each compiler invocation has a 45-second outer timeout. Egglog retains the
implementation defaults: 30-second worker timeout, four saturation rounds,
30,000-node input/soft-growth limit, nonlinear cost 1000 and linear cost 1.
Failures and timeouts are included, without dropping unsupported constraints.
These modes compare the complete pipelines, not an ablation isolating egglog
from the additional peepholes and cleanup.

Rows, columns (including constant one), and nonzeros are counted from emitted
R1CS, not estimated from arithmetic operations. Coefficients are combined and
reduced modulo the declared field when one unambiguous field is known. A null
`coefficient_modulus` means coefficients were counted over the integers;
interpreting them in a chosen finite field could cancel additional entries.
Zero-row circuits are reported as such, without claiming a useful optimization.
Some benchmark sources use dummy components.

The checked-in LLZK suite also has an arithmetic-only fallback comparison,
since AIR columns/lookups and other unsupported operations block R1CS lowering.
Its counts cover field arithmetic across the whole module, including unchanged
witness code. Multiple selected entries from one source may have identical
arithmetic-only results. Those counts are **not** R1CS costs.

The batch checks compilation and measures matrices. It does not generate or
verify witnesses for every benchmark, run a prover, or prove rewrite soundness.
The matrix counter was cross-checked against the existing MiMC7 counter on
both pipelines for MiMC7 and the small factoring example.

Full logs, normalized inputs, and emitted matrices are under
`build/benchmark-suite/` and `build/benchmark-suite-generated/`. The reports
retain source hashes and exact commands. Resume using the same driver and
worker; use a fresh artifact directory after changing either optimizer.

Re-run native inputs:

```sh
.venv/bin/python scripts/benchmark_suite.py build/llzk_mlir_app \
  --timeout 45 --jobs 2 --resume
```

Re-run generated inputs with the frontends already built:

```sh
.venv/bin/python scripts/benchmark_suite.py build/llzk_mlir_app \
  --skip-checked-in \
  --generated-dir build/benchmark-frontends/circom \
  --generated-dir build/frontends/noir-benchmarks-all/build/benchmark-frontends/noir \
  --acir2llzk build/frontend-target/debug/acir2llzk \
  --no-arithmetic-fallback --timeout 45 --jobs 8 --resume \
  --artifacts build/benchmark-suite-generated \
  --report reports/benchmark-suite/generated
```
