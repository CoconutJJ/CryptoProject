# LLZK MLIR application

This C++ project embeds `lib/llzk-lib`. Its `llzk_mlir_app` target links the
aggregate LLZK dialect library and the complete optimization, analysis,
validation, conversion, and lowering pass registration entry point.

## Clone dependencies

LLZK and the three benchmark repositories are pinned Git submodules. Clone with
SSH access to the `project-llzk` repositories:

```sh
git clone --recurse-submodules git@github.com:CoconutJJ/CryptoProject.git
cd CryptoProject
```

For an existing checkout, initialize the dependencies with:

```sh
git submodule update --init --recursive
```

The parent repository does not include uncommitted changes inside a submodule.
The local LLZK degree-lowering fix required by the MiMC7 benchmark is preserved
in `patches/llzk-poly-lowering-lifetime.patch`. Apply it once, from the project
root, before building a fresh checkout:

```sh
git -C lib/llzk-lib apply --check ../../patches/llzk-poly-lowering-lifetime.patch
git -C lib/llzk-lib apply ../../patches/llzk-poly-lowering-lifetime.patch
```

An existing checkout with this fix already applied should skip those commands.
The LLZK submodule will intentionally appear modified after applying the patch.

Configure and build it from LLZK's Nix development environment:

```sh
cd lib/llzk-lib
nix develop --command bash -c 'cmake -S ../.. -B ../../build && cmake --build ../../build --target llzk_mlir_app'
```

If LLVM/MLIR was installed outside the Nix environment, point CMake at its
package directories with `-DLLVM_DIR=... -DMLIR_DIR=... -DClang_DIR=...`.

The program is an MLIR optimizer driver with LLZK and R1CS dialects/passes,
plus the application-owned `--zk-cor-condense` pass.

## Cryptographic benchmark with smaller R1CS

[examples/cor_mimc7.llzk](examples/cor_mimc7.llzk) implements the full 91-round
MiMC7 block-cipher primitive over the BN254 scalar field, using the numeric
parameters from [circomlib's MiMC7](https://github.com/iden3/circomlib/blob/master/circuits/mimc.circom).
This is a cryptographic primitive used in MiMC hashing, not the complete
multi-input hash construction. Both the message and key remain symbolic inputs;
round states are internal signals, and the output is public.

Its seventh-power S-box is written as a generic repeated-product loop. The
multiplicative CoR `{1, *, base}` gives `base^7`, emitted as a shared
square-and-multiply DAG with four nonlinear multiplications instead of six.
The outer cipher rounds and every round-state equation remain explicit.

Measured with the same LLZK → R1CS pipeline on both versions:

| Metric | Loop baseline | CoR | Hand-written chain reference |
| --- | ---: | ---: | ---: |
| Rows | 547 | 365 | 365 |
| Columns, including constant-one | 550 | 368 | 368 |
| Round-state signals | 91 | 91 | 91 |
| Additional auxiliary variables | 455 | 273 | 273 |
| Nonzeros in A | 727 | 726 | 545 |
| Nonzeros in B | 1,632 | 545 | 726 |
| Nonzeros in C | 549 | 367 | 367 |
| Total nonzeros | 2,908 | 1,638 | 1,638 |

The rows are `91*6 + 1` before and `91*4 + 1` after. This is 33.3% fewer rows,
33.1% fewer columns, and 43.7% fewer total nonzeros. Adding canonicalization/CSE
after flattening and before degree lowering gives the same counts. The manual
reference uses circomlib's four-multiplication addition chain; CoR matches its
total cost, and does not improve an already optimized chain. The A/B counts
differ because the equivalent chains group their products differently.

Reproduce all five configurations, matrix counts, and validation with:

```sh
cmake --build build --target llzk_mlir_app
python3 scripts/benchmark_mimc7.py build/llzk_mlir_app
```

The script canonicalizes coefficients modulo the actual field when counting
nonzeros. It evaluates every generated R1CS row using auxiliary assignments from
the emitted LLZK snapshot and an independent native `pow` implementation for the
MiMC witness trace. It checks boundary and randomized input/key pairs and rejects
corrupted outputs and auxiliaries. The native reference and numeric parameters
are also checked against the two published multi-hash vectors in
[circomlibjs's tests](https://github.com/iden3/circomlibjs/blob/main/test/mimc7.js).
It does not measure prover runtime.

This benchmark exposed a degree-lowering lifetime bug in vendored LLZK:
`lowerExpression` erased multiplication results while SSA-keyed caches still
referred to them. The fix retains those dead pure operations until ordinary
cleanup, preventing address reuse from corrupting later replacements. Both
baseline and CoR measurements above include that fix.

## CoR example

Build with the command above, or use `cmake --build build --target llzk_mlir_app`
in an already configured toolchain environment. Then run:

```sh
build/llzk_mlir_app examples/cor_triangular.llzk --zk-cor-condense --canonicalize
```

The example starts with two carried field values and executes these simultaneous
updates ten times:

```text
a_next = a + b
b_next = b + x
```

The pass derives `b(t) = b0 + t*x` and
`a(t) = a0 + t*b0 + binomial(t, 2)*x`. Both the witness computation and the
constraint computation become straight-line field arithmetic. The final output
is `a0 + 10*b0 + 45*x`; for `(a0, b0, x) = (2, 3, 4)`, it is `212`.

To lower the transformed program to R1CS:

```sh
build/llzk_mlir_app examples/cor_triangular.llzk \
  --zk-cor-condense --llzk-constraint-flattening-r1cs-lowering
```

This emits one row enforcing `a0 + 10*b0 + 45*x - out = 0`. The baseline also
produces one row after unrolling and combining linear expressions; the CoR pass
avoids materializing all those iterations. Run the original baseline by omitting
`--zk-cor-condense`. Put the pass **before** any pipeline that flattens/unrolls
constraints. The pass is opt-in and does not modify the vendored LLZK sources.

The current implementation supports signed static bounds with a positive step,
scalar field accumulators, additive/subtractive updates, triangular dependencies,
and multiplication of a sequence by a loop-invariant field expression. It also
supports multiplicative updates `acc_next = acc*invariant`, summarized as
`acc0*invariant^T` with shared exponentiation by squaring. It uses
exact integer binomial coefficients without field division or iteration sampling.
Loops containing assertions, casts, storage reads/writes, calls, nonlinear state
updates such as `acc_next = acc*acc`, or unsupported cyclic dependencies are
retained. Field-valued uses of the induction variable and additive dependencies
on a changing geometric sequence are not implemented yet.
Fixed-width integer IVs require a representable terminating increment; `index`
bounds and the terminating increment conservatively require the signed-32 range.
Recurrence degree defaults to 16, analysis work to 4096 visits, and carried-value
count to 64; the first two limits are configurable:

```sh
build/llzk_mlir_app examples/cor_triangular.llzk \
  --zk-cor-condense='max-degree=8 max-nodes=2048'
cmake --build build --target check-cor
```

The application test target uses Python's standard library. It checks direct
iteration against transformed arithmetic over small fields, conservative
fallbacks, analysis limits, large trip counts, idempotence, and baseline/optimized
R1CS satisfaction with valid and invalid outputs. It also checks generation of
the witness LLZK snapshot and layout CSV. These tests do not run a cryptographic
prover or generate a binary witness file.
