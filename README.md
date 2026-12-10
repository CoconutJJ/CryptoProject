# LLZK arithmetic optimizer

This application lowers LLZK programs to R1CS through a staged optimizer:

```text
LLZK constraint flattening / bounded-loop unrolling / call expansion
  → field peepholes + canonicalization + CSE
  → egglog equality saturation and shared-DAG extraction
  → field peepholes + canonicalization + CSE
  → degree lowering (introduce auxiliary witnesses)
  → R1CS conversion
  → bounded R1CS row search
```

The C++ driver registers LLZK's and R1CS's dialects and passes, plus the
application passes in [src/ArithmeticOptimization.cpp](src/ArithmeticOptimization.cpp).
The old CoR pass is no longer registered or built. Existing `cor_*.llzk` inputs
are retained as benchmark programs; they run through ordinary unrolling.

## Build

LLZK and the three benchmark repositories are pinned Git submodules:

```sh
git clone --recurse-submodules git@github.com:CoconutJJ/CryptoProject.git
cd CryptoProject
# For an existing checkout:
git submodule update --init --recursive
```

The degree-lowering lifetime fix needed for correct MiMC7 constraints is saved
in [patches/llzk-poly-lowering-lifetime.patch](patches/llzk-poly-lowering-lifetime.patch).
On a fresh checkout, apply it once before building:

```sh
git -C lib/llzk-lib apply --check ../../patches/llzk-poly-lowering-lifetime.patch
git -C lib/llzk-lib apply ../../patches/llzk-poly-lowering-lifetime.patch
```

Skip this step if the fix is already applied. The patch keeps dead multiplication
results alive until cleanup, because LLZK's degree-lowering caches retain their
SSA values. The submodule intentionally appears modified after applying it.

Install Python 3.12+ and the pinned egglog dependency:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Configure and build in LLZK's Nix development environment:

```sh
cd lib/llzk-lib
nix develop --command bash -c 'cmake -S ../.. -B ../../build && cmake --build ../../build --target llzk_mlir_app'
cd ../..
```

For an external LLVM/MLIR installation, configure from the project root with
`-DLLVM_DIR=... -DMLIR_DIR=... -DClang_DIR=...` as needed. Set
`-DZK_EGGLOG_PYTHON=/absolute/path/to/python` if egglog is installed outside
`.venv`. Rebuild the application after changing that CMake setting.

## Run

Optimize the constraint arithmetic while keeping LLZK output:

```sh
build/llzk_mlir_app examples/arithmetic_factor.llzk --zk-optimize-arithmetic
```

Optimize and lower to R1CS, optionally saving the witness program and wire map:

```sh
build/llzk_mlir_app examples/arithmetic_factor.llzk \
  --zk-optimize-r1cs='output-llzk=/tmp/witness.llzk output-layout=/tmp/layout.csv'
```

The factoring example rewrites `x*y + x*z` to `x*(y+z)`. The actual lowered
matrices have **2 → 1 rows, 6 → 5 columns, and 7 → 4 nonzeros**. Columns include
the constant-one wire. For `(x,y,z)=(2,3,5)`, both versions enforce `out=16`.
Compare with LLZK's baseline using:

```sh
build/llzk_mlir_app examples/arithmetic_factor.llzk \
  --llzk-constraint-flattening-r1cs-lowering
```

The standalone `--zk-field-peephole` and `--zk-egglog-opt` passes are also
available. To customize equality saturation, spell out the pipeline:

```sh
build/llzk_mlir_app examples/arithmetic_factor.llzk \
  --llzk-constraint-flattening --llzk-remove-unnecessary-ops \
  --zk-field-peephole --canonicalize --cse \
  --zk-egglog-opt='iterations=4 max-nodes=30000 timeout=30 nonlinear-cost=1000 linear-cost=1' \
  --zk-field-peephole --canonicalize --cse \
  --llzk-remove-unnecessary-ops \
  --llzk-poly-lowering-pass='main-only=true max-degree=2' \
  --canonicalize --cse --llzk-r1cs-lowering --cse
```

The egglog pass also accepts `python=...` and `worker=...`. The subprocess
bridge sends a typed expression DAG as JSON to
[scripts/egglog_optimizer.py](scripts/egglog_optimizer.py), keeping egglog's
runtime separate from MLIR's LLVM libraries. No user program is executed by
the worker. Missing dependencies, timeouts, or malformed responses fail the pass.

## Rewrites and extraction

Directed peepholes perform constant folding, neutral/absorbing element
elimination, subtraction of identical values, double negation, and additive
cancellation. These cheap rules run before saturation and after extraction.
Egglog factors sums and differences of products, commutes products to expose
shared factors, and regroups repeated factors to share squares. The search
avoids general distributive expansion and reassociation.

Each straight-line block and field type gets an independent e-graph. Only
`felt.const`, `felt.add`, `felt.sub`, `felt.mul`, and `felt.neg` are imported.
Other SSA values are distinct opaque leaves: no equality is inferred between
different reads, calls, nondeterministic values, or witnesses. Assertions remain
separate obligations and are never added as e-class unions. No division,
integer-overflow, comparison, range, or Boolean-specific identities are assumed.
Known fields use arbitrary-precision coefficients reduced modulo their prime;
unspecified fields use exact integer coefficients and universal ring identities.

Extraction considers all roots of a group together. Egglog's tree and greedy DAG
extractors generate candidates using the arithmetic weights (1000 for nonlinear
multiplication and 1 for addition, negation, or multiplication by a constant).
The final selection compares both candidates with the original DAG. It first
minimizes the estimated number of auxiliary wires and defining rows needed to
fit one product per row, counting shared intermediates once. Only expressions
feeding an equality are included in this estimate, and each side is modeled
independently. Arithmetic cost breaks ties and guides rewrites of other
expressions. Actual row, column, and nonzero counts come from R1CS lowering.

The pass checks leaf dominance before rebuilding expressions at their uses.
The struct witness `@compute` is not exported to egglog; LLZK generates the
auxiliary witness assignments during degree lowering. Blocks containing nested
regions are skipped by the standalone egglog pass. The staged pipelines first
ask LLZK to flatten supported constraint control flow. They do not add new
support for arbitrary loops or dynamic branches.

Saturation defaults to four rounds. `max-nodes` rejects oversized input groups
and stops saturation after a round exceeds the budget; it is a **soft growth
limit**, since one round may overshoot. `timeout` is a hard subprocess time
limit for the whole module. Large circuits may require partitioning or different
limits. The rewrites are handwritten; automated Hydra-style rule synthesis is
not implemented.

## Cryptographic benchmark and tests

[examples/cor_mimc7.llzk](examples/cor_mimc7.llzk) implements the full 91-round
MiMC7 block-cipher primitive over BN254 with symbolic message and key inputs,
91 constrained round-state signals, and a public output. Parameters are copied
from [circomlib's MiMC7](https://github.com/iden3/circomlib/blob/master/circuits/mimc.circom).
This is the primitive used inside MiMC hashing, rather than the complete
multi-input hash construction. Its repeated-product S-box is unrolled before
egglog recovers a shared four-multiplication seventh-power chain.

| Metric | LLZK baseline | Baseline + canonicalize/CSE | egglog pipeline | Handwritten chain |
| --- | ---: | ---: | ---: | ---: |
| Rows | 547 | 547 | 365 | 365 |
| Columns, including constant-one | 550 | 550 | 368 | 368 |
| Additional auxiliary variables | 455 | 455 | 273 | 273 |
| Total nonzeros | 2,908 | 2,908 | 1,278 | 1,638 |

Reproduce the counts and run the regression suite:

```sh
.venv/bin/python scripts/benchmark_mimc7.py build/llzk_mlir_app
cmake --build build --target check-optimizer
```

The benchmark counts actual sparse matrix coefficients modulo BN254 and
evaluates every R1CS row with the generated auxiliary assignments. It checks
boundary/random inputs and rejects corrupted outputs and auxiliaries. The
independent native `pow` reference is anchored to two published
[circomlibjs test vectors](https://github.com/iden3/circomlibjs/blob/main/test/mimc7.js).
Tests also check exhaustive small-field factoring, randomized arithmetic DAGs,
large constants, unknown fields, shared roots, dominance, distinct nondeterministic
leaves, preservation of assertion obligations, control-flow fallback, and failure
diagnostics. These checks do not constitute a formal soundness proof or measure
prover runtime.

## MiMC7 with shifted round state

The checked-in circomlib implementation already uses four multiplication rows
per round. The shifted-state variant stores the next round's input by adding
the key and next round constant in the current round's last row. The next
round can then use a single wire each time it needs its input.

After degree lowering, the R1CS pipeline uses Egglog rules to detect repeated
affine uses of private wires. When a supported substitution saves coefficients,
the compiler moves the offset to the defining equality and adjusts the witness
assignment to match. The rule supports an offset made from a scalar input, a
field constant, or both. It requires a unique quadratic defining equality and
accounts for all uses of the original wire.

| Compiler and circuit | Rows | Columns | Nonzeros |
| --- | ---: | ---: | ---: |
| Circom 2.2.2 `--O2`, original circomlib | 364 | 367 | 1,636 |
| Circom 2.2.2 `--O2`, hand-written shifted state | 364 | 367 | 1,276 |
| LLZK baseline, transcription of the original circomlib constraints | 364 | 367 | 1,636 |
| LLZK with Egglog, same transcription | 364 | 367 | 1,276 |

The benchmark checks every emitted row and compares the witnesses with the
independent MiMC7 reference on 13 input pairs in each configuration.

```sh
python3 scripts/benchmark_mimc7_shifted_state.py /path/to/circom --llzk build/llzk_mlir_app
```

The benchmark uses Node.js to run Circom's generated WebAssembly witness code.

## Experimental R1CS row search

The standard R1CS pipeline runs the row search after conversion for a
known odd prime field. It uses four-row groups and pairwise combinations.
The default time limit is five seconds. When that limit is reached the
compiler emits a remark and retains the converted circuit. Use
`--zk-optimize-r1cs='row-search=false'` to measure the earlier pipeline
or adjust the limit with `row-search-timeout=<seconds>`.

With `output-llzk` and `output-layout`, the LLZK snapshot computes the same
values as before the search. The layout CSV drops eliminated variables and
updates the column numbers of surviving variables so an existing witness
computation can supply the compacted assignment.

`scripts/egglog_r1cs_search.py` reads the binary R1CS emitted by stock Circom.
By default it groups up to four rows connected by a private wire. Egglog finds
pairs with terms that can cancel. The search tries invertible row combinations,
factors the resulting quadratic when it fits a single R1CS row, and tries to
remove private wires with unique definitions. It accepts changes that reduce
at least one of rows, columns, or nonzeros without increasing the other two.
The fixed budget covers 256 windows and 2,048 row combinations per round for
up to eight rounds. Rows with more than 64 polynomial terms before collecting
like terms are outside the search.

```sh
circom circuit.circom --O2 --r1cs
.venv/bin/python scripts/egglog_r1cs_search.py circuit.r1cs --output optimized.json
```

`--window-rows` changes the group size. `--combination-size` sets the maximum
number of equations in one move. Sizes three and four try simultaneous
cancellation systems over the field. Each arity has its own cap of 2,048 row
sets and 2,048 term-cancellation systems per round, in addition to the pair
search. The default remains a four-row window with pairwise combinations.

The output contains the optimized sparse matrices, the original wire IDs,
formulas to reconstruct eliminated witness values, and the before and after
rows for each accepted move. The verifier replays those moves over the field
and checks the original and rewritten relations in both directions. The
experiment writes JSON and uses the source compiler's witness through the
reported projection map.

The benchmark runner compiles each source with stock Circom `--O2` before
passing the emitted R1CS to the search:

```sh
.venv/bin/python scripts/benchmark_r1cs_search.py /path/to/circom \
  benchmarks/circom-benchmarks/applications/*/src/main.circom \
  benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/*.circom \
  --output /tmp/egglog-r1cs-results.json
.venv/bin/python -m unittest discover -s tests -p test_r1cs_search.py
```

Circom 2.2.2 `--O2` compiled all 65 inputs in this experiment. The search
improved seven circuits, saving 15 rows, 15 columns, and 103 nonzeros in total.
`PointCompress` went from 692 rows, 686 columns, and 3,340 nonzeros to
686 rows, 680 columns, and 3,280 nonzeros. The accepted moves cancel terms
across modular arithmetic constraints and remove six private wires. Three
witnesses from Circom's generated WebAssembly satisfied every optimized row
and reconstructed exactly to their original values.
[Per-circuit results](reports/r1cs-search/results.json)

### Window and combination sweep

This runner compiles each circuit once and uses the same R1CS for windows of
4, 8, and 16 rows with maximum combination sizes of 2, 3, and 4. It records
wall time, timeouts, and savings over the circuits that finish under every
setting. `--setting 8:3` selects a single setting and may be repeated.

```sh
.venv/bin/python scripts/benchmark_r1cs_grid.py /path/to/circom \
  benchmarks/circom-benchmarks/applications/*/src/main.circom \
  benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/*.circom \
  --jobs 4 --timeout 5 --output /tmp/r1cs-window-grid.json
```

The Circom 2.2.2 sweep ran 585 trials over 65 circuits. The table scores
nonzeros on the 54 circuits that finished under every setting. Each timeout
count covers all 65 circuits for its setting.

| Window | Max equations | Timeouts at 5 s | Nonzeros saved on common cases |
| ---: | ---: | ---: | ---: |
| 4 | 2 / 3 / 4 | 5 / 5 / 5 | 19 |
| 8 | 2 / 3 / 4 | 6 / 7 / 7 | 33 |
| 16 | 2 / 3 / 4 | 10 / 11 / 11 | 33 |

The wider windows found additional pairwise rewrites. Every accepted
combination on this corpus used two equations. The control tests cover
successful three- and four-equation moves.
[Full sweep](reports/r1cs-search/window-grid.json)

A 15-second retry on four representative circuits recovered the EdDSA gains
and the wider-window `mux4_1` result. `PointCompress` finished in 1.7 seconds
with a four-row window and timed out with eight rows. The 448-bit SHA-256
case reached the 15-second limit at every retried setting.
[Retry results](reports/r1cs-search/window-grid-retry.json)

## Full benchmark corpus

The corpus runner records per-case baseline and egglog outcomes, timings,
diagnostics, and actual R1CS matrix counts. For native LLZK inputs:

```sh
.venv/bin/python scripts/benchmark_suite.py build/llzk_mlir_app --jobs 2 --timeout 45
```

Circom and Noir source programs first need their respective LLZK frontends.
The current batch's setup, frontend results, compatibility adaptations, and
reproduction commands are in
[reports/benchmark-suite/PROVENANCE.md](reports/benchmark-suite/PROVENANCE.md).
Generated LLZK artifacts can be supplied with repeatable `--generated-dir`
options. `--resume` reuses completed cases; use a fresh artifact directory when
changing the optimizer binary or worker. Native AIR inputs also receive an
arithmetic-only fallback comparison; these operation counts are not R1CS costs.
