# Codebase overview

This overview describes commit `1c0847c`. The checkout was rebuilt and its
compiler and standalone R1CS-search tests were run while preparing this document.
The architecture and limits below describe that revision; saved benchmark reports
may describe other revisions.

The codebase has two optimization paths:

1. An integrated **LLZK → optimized R1CS compiler pipeline**.
2. A standalone **R1CS → optimized R1CS search**, currently evaluated on Circom output.

They operate at different abstraction levels and share the goal of reducing
constraint-system cost.

```mermaid
flowchart LR
    L[LLZK program] --> F[Flatten and simplify]
    F --> E[Egglog arithmetic optimization]
    E --> D[Degree lowering]
    D --> W[Witness-aware wire shifting]
    W --> R[R1CS dialect]

    C[Circom source] --> O[Circom O2]
    O --> B[Binary R1CS]
    B --> S[Standalone row search]
    S --> J[JSON matrices, witness maps, rewrite trace]
```

## Repository map

| File or directory | Responsibility |
| --- | --- |
| [tools/zk-opt.cpp](tools/zk-opt.cpp) | Compiler executable and pass registration |
| [src/ArithmeticOptimization.cpp](src/ArithmeticOptimization.cpp) | Field simplification, Egglog integration, wire shifting, pipeline construction |
| [scripts/egglog_optimizer.py](scripts/egglog_optimizer.py) | Arithmetic equality saturation and affine wire-shift discovery |
| [scripts/egglog_r1cs_search.py](scripts/egglog_r1cs_search.py) | Direct optimization of R1CS rows |
| [lib/llzk-lib/](lib/llzk-lib/) | LLZK dialects, flattening, degree lowering, R1CS conversion, layout handling |
| [scripts/](scripts/) | Measurement and witness-validation experiments |
| [tests/](tests/) | Compiler and standalone-search regression tests |
| [reports/](reports/) | Saved experimental results |

## Compiler executable and build

`tools/zk-opt.cpp` is a small MLIR driver. It registers LLZK's dialects and
passes, the R1CS dialect and passes, and this project's custom passes. It then
delegates parsing, command-line handling, verification, and pass execution to
`MlirOptMain`.

[CMakeLists.txt](CMakeLists.txt) builds the C++20 `llzk_mlir_app` executable from
the driver and `src/ArithmeticOptimization.cpp`, linking the vendored LLZK and
R1CS libraries. The Python worker uses the pinned `egglog==14.0.0` dependency in
[requirements.txt](requirements.txt). CMake embeds the configured Python
interpreter and worker paths into the executable.

The LLZK library and the Circom, Noir, and LLZK benchmark repositories are Git
submodules. Source-language frontends are separate from the root application's
build. See [README.md](README.md) for setup and build commands.

The public optimization interface is:

| Flag | Behavior |
| --- | --- |
| `--zk-field-peephole` | Applies directed field-arithmetic simplifications |
| `--zk-egglog-opt` | Optimizes arithmetic expressions in the existing IR |
| `--zk-optimize-arithmetic` | Flattens constraints, runs cleanup and Egglog, and returns LLZK |
| `--zk-optimize-r1cs` | Runs the complete pipeline, including degree lowering and wire shifting |

The pipeline definitions near the end of `src/ArithmeticOptimization.cpp` are
the best starting point for reading the implementation.

## Integrated LLZK pipeline

### 1. Flatten the constraint program

LLZK monomorphizes templates, exposes child members, and expands the selected
main component's constraint computation. Supported bounded loops and calls are
expanded so later passes can inspect their arithmetic.

The program distinguishes two responsibilities:

- `@compute` calculates witness values.
- `@constrain` states the equations those values must satisfy.

An optimization must preserve their agreement. Changing a witness variable's
meaning requires changing its computation as well as its constraints.

### 2. Run cheap simplification and CSE

`FieldPeephole` handles identities such as:

```text
x + 0   → x
x * 1   → x
x * 0   → 0
x - x   → 0
-(-x)   → x
x + -x  → 0
```

Constant arithmetic uses arbitrary-precision integers and reduces modulo the
declared field when known.

MLIR canonicalization and common subexpression elimination then remove dead
operations and merge identical computations. Running these before Egglog
reduces the graph that Egglog must explore.

### 3. Optimize arithmetic with Egglog

C++ exports arithmetic expression DAGs to Python, Python explores equivalent
expressions, and C++ reconstructs the selected results. The expression
representation and extraction process are described below.

### 4. Clean up the extracted expressions

Peepholes, canonicalization, CSE, and LLZK's redundant-operation cleanup run
again. This removes the original arithmetic left behind during reconstruction
and merges newly identical expressions.

### 5. Lower polynomial degree

LLZK introduces auxiliary witness signals so constraints have polynomial degree
at most two.

Degree two alone does not guarantee that an expression fits one R1CS row. For
example, `x*y + z*w` has degree two but contains two independent products. The
R1CS converter performs additional normalization and materialization when
necessary.

### 6. Shift internal witness coordinates and emit R1CS

The wire-shift optimization runs after degree lowering. LLZK then assigns wire
IDs, constructs the R1CS circuit, and emits the optional witness program and
layout CSV.

## Arithmetic DAGs and Egglog extraction

The C++ interface is organized around `ExpressionGroup`. A group contains
arithmetic of one field type in one straight-line block. Its key concepts are:

- **Nodes:** constants, additions, subtractions, multiplications, and negations.
- **Leaves:** existing SSA values whose producers are outside the supported arithmetic DAG.
- **Roots:** arithmetic values consumed outside that DAG.
- **Root uses:** the exact MLIR operands that reconstruction will replace.

Reads, calls, and nondeterministic values become opaque leaves. Distinct SSA
leaves remain distinct. Constraint assertions are preserved as obligations;
they are not inserted into Egglog as assumptions that two expressions are
interchangeable.

The standalone arithmetic pass skips blocks containing nested regions. The
complete pipelines first use LLZK's flattening to expose supported constraint
arithmetic.

For the R1CS pipeline, `fitsRankOneRows()` also provides a fast-path heuristic:
it skips groups whose expressions already have a suitable degree/product
structure. The arithmetic-only pipeline does not use that shortcut.

### Worker protocol

C++ and Python communicate through JSON files in a temporary directory. The
request contains the field modulus, a topologically ordered node list, root
IDs, and the roots associated with constraints. Keeping Egglog in a subprocess
separates its runtime from MLIR's LLVM libraries.

In Python, `Term` represents arithmetic expressions. Known fields use modular
constant arithmetic; unspecified fields use exact integer coefficients and
unconditional ring identities.

The rules include constant folding and cancellation, together with
transformations such as:

```text
a*b + a*c       → a*(b+c)
a*b - a*c       → a*(b-c)
(a*b)*b         → a*(b*b)
```

The repeated-factor rule can expose shared squares and improve multiplication
chains. General distributive expansion and unrestricted reassociation are
absent because they can make the search grow rapidly.

### Cost and candidate selection

The worker considers three candidates:

1. The original expression DAG.
2. Egglog's tree extraction.
3. Egglog's greedy DAG extraction, which can account for sharing.

Extraction uses a proxy cost: nonlinear multiplication costs 1,000; additions,
negations, and multiplication by a constant cost 1. Final candidate selection
compares:

```text
estimated auxiliary count
→ arithmetic proxy cost
→ DAG node count
```

The auxiliary estimate approximates how many intermediate signals will be
needed to fit one product into each R1CS row. It is not an exact lowering
simulation, and actual nonzeros are not the primary arithmetic-extraction
objective.

C++ checks the returned graph's structure, leaf indices, operand order, root
count, and SSA dominance before rebuilding each group. `ExpressionMaterializer`
shares an emitted expression only where it dominates the new use. Original
operations survive until the later cleanup passes.

## Witness-aware wire shifting

The wire-shift optimization changes the representation of an internal witness.
Its main C++ components are `collectPrivateWires`, `validateWireShift`,
`addShift`, and `EgglogWireShiftPass`.

Suppose an internal wire is defined by:

```text
w = x*y
```

and several later products use:

```text
w + key + constant
```

The pass can introduce a different meaning for the stored wire:

```text
w' = w + key + constant
```

It changes the defining constraint to:

```text
w' = x*y + key + constant
```

and replaces the repeated affine expressions with `w'`.

The number of rows and wires can remain unchanged while the matrix becomes
sparser: the offset coefficients appear once in the defining row instead of
repeatedly in consuming product factors.

This is the transformation behind the shifted-state MiMC result:

| Configuration | Rows | Columns | Nonzeros |
| --- | ---: | ---: | ---: |
| Original circomlib-style constraints | 364 | 367 | 1,636 |
| After wire shifting | 364 | 367 | 1,276 |

### Discovery and validation

`discover_wire_shifts()` in `scripts/egglog_optimizer.py` uses Egglog relations
to discover candidate patterns involving a private wire plus a scalar input,
a constant, or both.

C++ independently validates each candidate. The checks require supported
private storage, a unique initialization, a suitable quadratic defining
equality, multiple useful consuming occurrences, and accounting for all uses
of the original wire.

The pass supports scalar fields and restricted statically indexed
one-dimensional field arrays. Public outputs retain their meaning.

### Updating the witness

Witness updates are performed at the end of `@compute`, after the original
computation has finished. Arrays are rebuilt as fresh arrays so earlier aliases
continue to observe their original values. Scalar inputs are mapped from the
constraint function's arguments to the corresponding compute arguments, and
constants are cloned into the compute function when needed.

The wire-shift pass is an internal stage of `--zk-optimize-r1cs`, rather than a
separately registered CLI pass. Its worker invocation currently uses fixed
defaults.

## Final R1CS conversion

LLZK owns the final conversion in
[R1CSLoweringPass.cpp](lib/llzk-lib/backends/r1cs/lib/r1cs/Transforms/R1CSLoweringPass.cpp).
It turns constraints into rows of the form:

```text
(A_i · z) * (B_i · z) = C_i · z
```

Here, `z` contains constant one, inputs, outputs, and internal witnesses. Each
of `A_i`, `B_i`, and `C_i` is a sparse linear combination.

The backend:

1. Checks supported polynomial expressions and degree limits.
2. Adds any remaining required auxiliary signals and their witness assignments.
3. Builds the storage layout.
4. Assigns wire IDs in the order: constant one, public outputs, public inputs,
   private inputs, internal signals.
5. Emits linear combinations and `r1cs.constrain` operations.

The integrated command produces **R1CS dialect IR**. Binary `.r1cs`
serialization is a separate LLZK translation step.

With `output-llzk` and `output-layout`, it also saves the witness computation
and a CSV containing:

```text
access_path,llzk_layout_id,r1cs_wire_id
```

These connect component storage to the final witness vector. The compiler does
not itself run a prover or automatically produce a `.wtns` file.

See the vendored [R1CS backend documentation](lib/llzk-lib/doc/doxygen/10_r1cs_backend.md)
for the output formats and layout rules.

## Standalone R1CS row search

`scripts/egglog_r1cs_search.py` operates on equations rather than source
expressions. Its data structures are sparse representations:

```text
Form       = wire ID → field coefficient
Row        = (A, B, C)
Polynomial = monomial → field coefficient
```

Each row is expanded into the polynomial `A*B - C`. The search builds small
windows from rows sharing an internal wire, then looks for transformations
within those windows.

### Cancellation and row combinations

Egglog performs relational joins to find rows containing common monomials.
Python computes cancellation coefficients and tries invertible row
combinations such as:

```text
f_i' = f_i + λ*f_j
```

Because the source equation remains available, this preserves the constraint
relation. Three- and four-equation combinations solve small field-linear
systems to cancel several terms simultaneously.

A resulting quadratic must be factored back into a single valid R1CS row. If
that fails, the candidate is rejected. Successful cancellations can also expose
an internal variable with a unique definition, allowing its column and defining
row to be removed.

The default limits are:

| Limit | Default |
| --- | ---: |
| Rows per window | Up to 4 |
| Equations per combination | 2 |
| Windows per round | 256 |
| Pairwise combinations per round | 2,048 |
| Rounds | 8 |
| Conservative polynomial expansion size per row | 64 terms |

Three- and four-equation searches have additional bounded row-set and
cancellation-system enumeration. CLI options `--window-rows` and
`--combination-size` select larger windows and combinations.

### Cost and accepted moves

This path evaluates **actual matrix costs**. Accepted moves improve at least
one of rows, columns, or nonzeros without worsening the other two. Competing
moves are ordered by rows saved, then columns saved, then nonzeros saved.
Overlapping windows are not rewritten together.

### Witness mappings and verification

Every accepted change records a trace and, when necessary, a formula for
reconstructing an eliminated witness value. `verify_trace()` replays the
changes using exact field polynomials and checks the witness elimination.

`witness_forward()` projects the old witness onto surviving coordinates.
`witness_reverse()` reconstructs removed coordinates in reverse elimination
order.

The output is currently **JSON containing matrices, mappings, and a checked
rewrite trace**. This experiment is not wired into the C++ compiler pipeline or
a binary R1CS writer.

## Benchmark and validation tooling

| Script | Purpose |
| --- | --- |
| [benchmark_mimc7.py](scripts/benchmark_mimc7.py) | Full MiMC7 reference computation, witness evaluation, and matrix counts |
| [benchmark_mimc7_shifted_state.py](scripts/benchmark_mimc7_shifted_state.py) | Compares original and shifted Circom circuits with the LLZK transformation |
| [benchmark_suite.py](scripts/benchmark_suite.py) | Runs the wider LLZK corpus and records successes, failures, timeouts, and matrix sizes |
| [benchmark_r1cs_search.py](scripts/benchmark_r1cs_search.py) | Compiles sources with Circom O2 and measures subsequent row search |
| [benchmark_r1cs_grid.py](scripts/benchmark_r1cs_grid.py) | Sweeps window sizes and combination sizes on shared compiled artifacts |
| [summarize_benchmarks.py](scripts/summarize_benchmarks.py) | Combines saved benchmark results |

The MiMC witness interpreter is specialized to the operations used by those
examples. It is not a general LLZK execution engine. The broader benchmark
runner keeps arithmetic-operation comparisons separate from actual R1CS
measurements when lowering is unsupported.

The grid runner compiles each circuit once and measures multiple search
settings against the same R1CS. Its common-case cohort avoids comparing savings
over different sets of circuits when some settings time out.

## Current implementation boundaries

- The checkout has no active CoR pass.
- The earlier separate C++ sparse-elimination pass is absent; direct row
  optimization currently lives in the Python experiment.
- Arithmetic groups are formed per block and field, without the bounded
  partitioning discussed earlier.
- Oversized inputs and worker timeouts still fail the arithmetic pass in this
  revision.
- There is no shared backend-specific cost model across arithmetic extraction,
  wire shifting, and row search.
- Root CMake testing runs the compiler integration suite; the standalone search
  tests require their separate command.

## Verified tests

Both suites passed against the described checkout:

```sh
cmake --build build --target check-optimizer -j 4
# 16 tests passed

.venv/bin/python -B -m unittest discover -s tests -p test_r1cs_search.py
# 6 tests passed
```

The compiler suite covers field identities, randomized expression DAGs,
dominance, distinct nondeterministic leaves, preservation of assertions,
worker failures, actual R1CS satisfaction, full MiMC7, wire-shift witnesses, and
public-state preservation. The standalone suite covers projected solutions,
witness reconstruction, wider windows, three- and four-equation moves, and
quadratic factoring.
