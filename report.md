# R1CS optimization results and reproduction

This report inventories the measurements preserved in the CryptoProject checkout, including the compiler experiments, the standalone Circom experiments, and the application pilots. The latest code and saved benchmark artifacts come from different revisions. I audited the existing artifacts for this report. No new benchmark measurements were taken.

## Summary for a workshop paper

The clearest result is the 91-round MiMC7 case study. First, the LLZK pipeline recovers a shared four-multiplication seventh-power chain from a repeated-product implementation, taking the circuit from **547 to 365 rows**. Second, a wire shift reduces matrix density even when the chain is already present. On the circomlib-style MiMC7 circuit, the shift saves **360 nonzeros, or 22.0%**, at the same **364 rows and 367 columns**. The automatic LLZK transformation and handwritten Circom shift reach the same counts. A separate row search after Circom `--O2` improves **7 of 65 circuits**, including a six-row reduction in PointCompress, but saves about **0.008%** in aggregate rows and nonzeros. The historical broad LLZK run shows the scaling and coverage cost of the earlier pipeline.

| Experiment | Observed result | What the comparison supports |
| --- | --- | --- |
| LLZK common-factor example | 2 → 1 rows, 6 → 5 columns, 7 → 4 nonzeros | Algebraic factoring before lowering can avoid a product witness and its row. |
| 91-round MiMC7, repeated-product input | 547 → 365 rows, 550 → 368 columns, 2,908 → 1,278 nonzeros | Full optimized pipeline versus LLZK baseline on the same source. |
| 91-round MiMC7, already chained | 364 → 364 rows, 367 → 367 columns, 1,636 → 1,276 nonzeros | An affine change of private witness coordinates can reduce density after multiplication count has already been optimized. |
| Historical broad LLZK benchmark | 88 successful pairs all tied, 127 baseline successes lost | Coverage and cost for the saved pre-wire-shift pipeline under bounded execution. |
| Standalone post-`--O2` search | 7 improvements across 65 inputs | Optimized Circom output can still contain removable internal wires and sparse row rewrites. |
| Post-`--O2` sweep and pilots | Wider windows exposed more pairwise opportunities on some circuits and increased timeout counts | Evidence for a bounded search policy and targeted follow-up. |

## Measurement and provenance

For a witness vector $z=(1,z_1,\ldots,z_{n-1})$, R1CS row $i$ imposes

$$
(A_i\cdot z)(B_i\cdot z)=C_i\cdot z.
$$

One row is one equation. Columns count witness coordinates including the constant one. NNZ is the sum of nonzero coefficients across $A,B,C$, counting a coefficient in two different forms twice. The broad LLZK counter combines like coefficients and reduces them modulo the field when it can recover an unambiguous modulus. A null modulus in the broad report means it counted over the integers. The native arithmetic-only fallback counts field operations in IR, including witness code.

**Command provenance.** Commands labeled **recorded** come from saved argument arrays or an explicit run record. Commands labeled **reproduce** use the saved scripts and settings, with local tool paths, temporary destinations, or a reconstructed wrapper where appropriate. The original shell invocations and temporary build files are absent for several experiments. The broad run has per-case command arrays and binary hashes, while the standalone runs preserve circuit lists, metrics, and, for the grid and pilots, trial settings. Witness checks and certificate checks are recorded below. The repo has no prover timings or proof-size measurements.

## 1. Compiler-side arithmetic optimization

### Pipeline and rules

The current integrated pipeline flattens supported constraint control flow, cleans up field expressions, runs the arithmetic Egglog worker, cleans up again, lowers degree, applies the wire shift, and emits R1CS. The earlier CoR prototype summarized certain static recurrences before unrolling. For a fixed field multiplier $t$, $a_{i+1}=a_it$ gives $a_N=a_0t^N$. The slides also mention additive recurrences such as triangular sums. The current compiler uses LLZK unrolling and arithmetic rewrites, and the CoR figures survive in the slides. No saved timing or matrix measurement was found for the triangular-sum example or the tensor-analysis exploration. [Current pipeline](src/ArithmeticOptimization.cpp#L1092) · [Historical slides](optimization-slides.typ#L403)

The arithmetic worker takes a typed DAG with field constants, opaque leaves, addition, multiplication, and negation. Subtraction is translated to addition of a negation. Each group has independent roots and may declare a field modulus. For example, `examples/egglog_factoring_input.json` gives the two roots $xy+xz$ and $xy-xz$. An `args` index refers to the node's array position, and `leaf` identifies a symbolic input. A graph node acquires an R1CS witness coordinate only if lowering materializes it. [Input JSON](examples/egglog_factoring_input.json) · [Arithmetic rules and extraction](scripts/egglog_optimizer.py#L83)

The worker uses these directed rules, where $a,b,c$ are expressions and $n,m$ are known constants.

| Purpose | Egglog rewrites |
| --- | --- |
| Neutral and absorbing elements | $a+0\to a,\ 0+a\to a,\ a\cdot1\to a,\ a\cdot0\to0$ |
| Additive inverses | $a+(-a)\to0,\ (-a)+a\to0,\ -(-a)\to a$ |
| Constant folding | $n+m,\ nm,\ -n$ fold to constants reduced modulo the known modulus, or to exact integers for an unspecified modulus |
| Multiply in either order | $ab\to ba$ |
| Factor common products | $ab+ac\to a(b+c),\ ab+(-ac)\to a(b-c),\ (-ab)+ac\to a(-b+c)$ |
| Expose shared squares | $(ab)b\to a(bb)$ |
| Normalize a negative factor | $a(-b)\to -(ab)$ |

Known constants are also recorded in the e-graph so multiplication by a constant can receive a linear cost. Field peepholes in C++ fold constants and simplify identities around the worker, including identical-value subtraction. Assertions remain separate obligations. The optimizer treats unsupported values as distinct leaves and preserves dominance when it rebuilds expressions. The default saturation budget is four iterations with a 30,000-node input and soft growth limit. The arithmetic worker subprocess has a 30-second default timeout. [C++ implementation](src/ArithmeticOptimization.cpp) · [Worker rules](scripts/egglog_optimizer.py#L83)

Extraction considers the original DAG and Egglog's tree and greedy-DAG candidates. The final choice minimizes estimated auxiliary wires, then weighted arithmetic cost, then node count. The default weights are 1,000 for nonlinear multiplication and 1 for linear arithmetic. The worker checks that each extracted root belongs to the original e-class. The auxiliary count is a heuristic for fitting expressions into R1CS rows. Matrix counts below come from the lowered output. [Extraction](scripts/egglog_optimizer.py#L135)

### Factoring controls

| Control | Input | Output | Evidence |
| --- | --- | --- | --- |
| LLZK matrix example | $o=xy+xz$ | $o=x(y+z)$ | Rows **2 → 1**, columns **6 → 5**, NNZ **7 → 4**. Both enforce $o=16$ at $(x,y,z)=(2,3,5)$. |
| Checked-in worker JSON | Roots $xy+xz,\ xy-xz$ | Roots $x(y+z),\ x(y-z)$ | Estimated auxiliaries **1 → 0**. Weighted score **2,003 → 2,003**. The saved output records 3 iterations and no node-limit hit. |

In the first control, a possible lowering of the unfactored form is $xy=t$ and $xz=o-t$, with three and four nonzeros respectively. The factored form is one product of two linear forms. It uses four nonzeros across $x$, $y+z$, and $o$. The standalone row-search control in Section 3 starts from those two equations and reaches the same one-row form at a different compiler stage. [LLZK example](examples/arithmetic_factor.llzk) · [Saved worker response](examples/egglog_factoring_output.json)

**Reproduction commands.**
```sh
build/llzk_mlir_app examples/arithmetic_factor.llzk \
  --llzk-constraint-flattening-r1cs-lowering
build/llzk_mlir_app examples/arithmetic_factor.llzk --zk-optimize-arithmetic
build/llzk_mlir_app examples/arithmetic_factor.llzk \
  --zk-optimize-r1cs='output-llzk=/tmp/factor-witness.llzk output-layout=/tmp/factor-layout.csv'
.venv/bin/python scripts/egglog_optimizer.py \
  examples/egglog_factoring_input.json /tmp/crypto-factoring-output.json
```

### 91-round MiMC7 with a repeated-product input

The benchmark uses the MiMC7 primitive over BN254 with a symbolic message and key. Let $s_0=x$, $b_i=s_i+k+c_i$, $s_{i+1}=b_i^7$, and $o=s_{91}+k$ for rounds $0\le i<91$. The first constant is $c_0=0$. The repeated-product source exposes a multiplication chain after LLZK unrolling. The targeted reassociation and product commutation expose reusable powers. A four-multiplication chain used by the benchmark's manual control is

$$
u_2=b_i b_i,\qquad u_4=u_2u_2,\qquad u_6=u_4u_2,\qquad s_{i+1}=u_6b_i.
$$

At the level of counts, four product rows per round account for 364 rows, and this LLZK formulation has one additional row. The 182-row gap is $2\cdot91$, consistent with saving two rows per round. [MiMC7 source](examples/cor_mimc7.llzk) · [Benchmark harness](scripts/benchmark_mimc7.py)

| Configuration | Rows | Columns | Additional auxiliary variables | NNZ |
| --- | ---: | ---: | ---: | ---: |
| LLZK baseline | 547 | 550 | 455 | 2,908 |
| Baseline + canonicalization/CSE | 547 | 550 | 455 | 2,908 |
| Historical CoR pass, recorded in slides | 365 | 368 | — | 1,638 |
| Handwritten chain + cleanup | 365 | 368 | 273 | 1,638 |
| Full Egglog pipeline | 365 | 368 | 273 | 1,278 |

The full pipeline saves **33.3% of rows** and **56.1% of nonzeros** versus the repeated-product baseline. Relative to the handwritten chain it ties on rows and columns and saves 360 NNZ. The historical CoR and handwritten-chain measurements have the same matrix counts. The full command includes both arithmetic extraction and wire shifting. There is no saved same-input run of the current arithmetic stage with wire shifting disabled. The benchmark checks all rows and corruption of public outputs and auxiliary witnesses. Its default harness uses 10 input pairs per case, including five deterministic edge or reference cases and five seeded random cases. The independent modular-power reference is anchored to two circomlibjs hash test vectors. [Benchmark definition and validation](scripts/benchmark_mimc7.py#L163) · [Saved numbers](README.md#L150) · [Historical CoR result](optimization-slides.typ#L493)

**Reproduction commands.**
```sh
.venv/bin/python scripts/benchmark_mimc7.py build/llzk_mlir_app --samples 5
```

The runner passes LLZK on standard input. It uses `--llzk-constraint-flattening-r1cs-lowering=<outputs>` for the baseline, `--zk-optimize-r1cs=<outputs>` for the full pipeline, and the following argv sequence for the baseline + cleanup and the manual chain. `<outputs>` denotes a single option value with the temporary `output-llzk` and `output-layout` destinations.
```text
--llzk-constraint-flattening
--canonicalize
--cse
--llzk-poly-lowering-pass=main-only=true max-degree=2
--llzk-r1cs-lowering=<outputs>
--cse
```
The slides preserve the historical option name `--zk-cor-condense` and its counts. The full historical command is unavailable in the saved result artifacts. [Argument construction](scripts/benchmark_mimc7.py#L40)

## 2. Wire shifting on already-chained MiMC7

For a private wire $w=ab$ used through $w+k+c$, let $w'=w+k+c$. Replace its defining equality with $ab=w'-k-c$ and use $w'$ at the repeated affine uses. The inverse is $w=w'-k-c$. With the same public boundary and a unique private definition, this is an affine change of witness coordinates. The C++ pass updates the witness computation to assign the shifted value and checks all uses before applying the change.

Egglog discovers the shapes $w+k$, $w+c$, $(w+k)+c$, $(w+c)+k$, and $w+(k+c)$. It registers addition in both operand orders. C++ checks that the offset comprises the claimed private wire, scalar input and/or field constant, that the wire has a unique suitable quadratic definition, and that its affine expression is used in multiple nonlinear product factors. It also requires supported witness storage and preserves the public boundary. [Egglog wire-shift rules](scripts/egglog_optimizer.py#L226) · [C++ validation](src/ArithmeticOptimization.cpp#L835)

For MiMC7, the shift stores the next round's base $b_{i+1}=u_6 b_i+k+c_{i+1}$ instead of storing $s_{i+1}=u_6 b_i$. The next round uses its base twice in the squaring row and once in the seventh-power row. For each of the 90 transitions, two offset coefficients previously appear in three factor positions and are moved to one defining row. The observed savings are $90(3-1)2=360$ coefficients. The first round still starts with $x+k$, and the final output still adds $k$. [Shifted Circom implementation](scripts/benchmark_mimc7_shifted_state.py#L18)

| Compiler and formulation | Rows | Columns | NNZ |
| --- | ---: | ---: | ---: |
| Circom 2.2.2 `--O2`, stock circomlib | 364 | 367 | 1,636 |
| Circom 2.2.2 `--O2`, handwritten shifted circuit | 364 | 367 | 1,276 |
| LLZK baseline, transcription of stock circomlib | 364 | 367 | 1,636 |
| LLZK Egglog pipeline, same transcription | 364 | 367 | 1,276 |

The transcribed circomlib circuit and the repeated-product LLZK circuit have different explicit source-level wiring. Keep the 364-row and 365-row comparisons within their own circuit formulations. The shifted-state harness checks every row against independently computed MiMC7 results on **13 input pairs per configuration**. The Circom cases use Node.js to run the compiler-generated Wasm witness calculator. The LLZK cases also test corrupted output rejection. [Harness and saved results](README.md#L185)

**Reproduction commands.**
```sh
.venv/bin/python scripts/benchmark_mimc7_shifted_state.py /path/to/circom \
  --llzk build/llzk_mlir_app
```
The harness records the recipe `circom mimc.circom --O2 --r1cs --json --wasm` with its generated original or shifted input, runs the generated calculator through `node -e`, and uses the same LLZK baseline and optimized lowering modes for the transcription. [Harness source](scripts/benchmark_mimc7_shifted_state.py)

## 3. Standalone row search after Circom `--O2`

### What Egglog does

For each input row, Python expands $f_i=(A_i\cdot z)(B_i\cdot z)-C_i\cdot z$ over the declared field. It builds windows around internal wires and uses the following Egglog rule to find pairs with a common nonconstant monomial. Monomials and coefficients are interned as integer IDs, then coefficients are decoded for the actual field calculations.
```text
nearby(a,b), monomial_coefficient(a,t,ac), monomial_coefficient(b,t,bc)
  => cancellation(a,b,ac,bc)
```
Python replaces $f_a$ with $f_a+\lambda f_b$, using $\lambda=-ac/bc$. Keeping $f_b$ makes the row operation invertible. Three- and four-row candidates are enumerated in Python and use field Gaussian elimination to solve for several multipliers at once. [Egglog rule](scripts/egglog_r1cs_search.py#L205) · [Multi-row solver](scripts/egglog_r1cs_search.py#L26)

A candidate must fit back into one R1CS row. Write its homogeneous quadratic part as $Q=A L$, a product of linear forms, and put the remaining linear and constant terms on the other side. The implementation tries a pivot variable $u$. If $Q=uL+R$ has no $u^2$ term, the factor independent of $u$ must be proportional to $L$. If $Q=a u^2+uL+R$ with $a\ne0$, it seeks a linear $S$ satisfying $S^2=L^2-4aR$, which gives

$$
Q=\left(a u+\frac{L+S}{2}\right)\left(u+\frac{L-S}{2a}\right).
$$

It expands the proposed row and checks equality to the combined polynomial. Failed factorizations are discarded. [Factorization and exact check](scripts/egglog_r1cs_search.py#L143)

For the two-row test $xy=t$ and $xz=o-t$, Egglog matches the coefficients of $t$. Adding the rows gives $xy+xz=o$, which factors to **$x(y+z)=o$**. The remaining definition $t=xy$ uniquely reconstructs the removed witness coordinate. The test checks all triples in $\mathbb F_7$, checks that changing the output is rejected, and checks that a protected wire cannot be eliminated. The verified rewrite gives **2 → 1 rows, 6 → 5 columns, 7 → 4 NNZ**. [Exact test](tests/test_r1cs_search.py#L21)

Every accepted change is replayed over exact field polynomials. Elimination requires a unique definition and accounting for all uses. Surviving columns become the witness projection, and formulas reconstruct removed values in reverse order. A move must improve at least one matrix metric and worsen none. Competing moves are ordered by rows saved, then columns, then NNZ. The default is four rows per window and two equations per combination, with at most 256 windows and 2,048 distinct pair combinations per round for up to eight rounds. Rows beyond the conservative 64-term expansion bound are excluded from windows. The standalone script protects public and private I/O and writes optimized matrices, the witness map, and the trace as JSON. [Search and verification](scripts/egglog_r1cs_search.py#L321) · [Circom reader](scripts/egglog_r1cs_search.py#L465)

### Default 65-circuit experiment

Circom 2.2.2 `--O2` compiled all 65 inputs. The default search completed and verified all 65 outputs. Seven improved and 58 tied. The full suite sums were **197,332 → 197,317 rows**, **198,771 → 198,756 columns**, and **1,335,588 → 1,335,485 NNZ**. Total savings were 15 rows, 15 columns, and 103 nonzeros, from 24 accepted trace steps. Rows and NNZ fell by about **0.0076%** and **0.0077%**, respectively. [All 65 records](reports/r1cs-search/results.json)

| Changed circuit | Rows | Columns | NNZ | Trace steps |
| --- | ---: | ---: | ---: | ---: |
| PointCompress | 692 → 686 | 686 → 680 | 3,340 → 3,280 | 6 |
| EdDSA | 7,554 → 7,551 | 8,381 → 8,378 | 47,462 → 47,450 | 5 |
| EdDSA–MiMC | 5,712 → 5,709 | 5,714 → 5,711 | 29,308 → 29,296 | 5 |
| EdDSA–Poseidon | 4,217 → 4,214 | 4,217 → 4,214 | 29,497 → 29,485 | 5 |
| Window4 | 38 → 38 | 45 → 45 | 215 → 212 | 1 |
| WindowMulFix | 37 → 37 | 43 → 43 | 211 → 208 | 1 |
| `mux2_1` | 3 → 3 | 4 → 4 | 15 → 14 | 1 |

PointCompress saved six rows and columns, and 60 NNZ. The README records cancellation across modular arithmetic constraints, elimination of six private wires, and exact reconstruction of three Circom-generated witnesses that satisfied all optimized rows. The saved per-circuit aggregate has step counts but omits the individual PointCompress equations. The two-row control above comes from the optimizer test. [PointCompress witness check](README.md#L257)

**Reproduction commands.** The documented 65-circuit invocation uses the following globs. The runner invokes `circom SOURCE --O2 --r1cs -o TEMP_DIR` with a 25-second compile timeout per source, then calls the search and verifier in-process. Its recorded row-search times therefore belong to a different execution setup from the separate five-second grid.
```sh
.venv/bin/python scripts/benchmark_r1cs_search.py /path/to/circom \
  benchmarks/circom-benchmarks/applications/*/src/main.circom \
  benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/*.circom \
  --output /tmp/crypto-r1cs-results.json

# Reproduce an individual case and save the complete checked trace
circom benchmarks/circom-benchmarks/applications/PointCompress/src/main.circom \
  --O2 --r1cs -o /tmp
.venv/bin/python scripts/egglog_r1cs_search.py /tmp/main.r1cs \
  --window-rows 4 --combination-size 2 --output /tmp/crypto-pointcompress.json
```

### Window sweep and retry

The grid used the same 65 circuits, nine settings, four jobs, and five seconds per search trial, for **585 trials**. All 65 compiled. The **54 common cases** finished at every setting. Savings in this table are on those common cases. Improvements and timeouts count each setting's full cohort. [All grid trials](reports/r1cs-search/window-grid.json)

| Window | Max equations | Completed | Timeouts | Improved among completed | Common rows / columns / NNZ saved |
| ---: | ---: | ---: | ---: | ---: | --- |
| 4 | 2 | 60 | 5 | 5 | 3 / 3 / 19 |
| 4 | 3 | 60 | 5 | 5 | 3 / 3 / 19 |
| 4 | 4 | 60 | 5 | 5 | 3 / 3 / 19 |
| 8 | 2 | 59 | 6 | 6 | 3 / 3 / 33 |
| 8 | 3 | 58 | 7 | 5 | 3 / 3 / 33 |
| 8 | 4 | 58 | 7 | 5 | 3 / 3 / 33 |
| 16 | 2 | 55 | 10 | 5 | 3 / 3 / 33 |
| 16 | 3 | 54 | 11 | 4 | 3 / 3 / 33 |
| 16 | 4 | 54 | 11 | 4 | 3 / 3 / 33 |

Wider windows reduced Window4 from 215 to 205 NNZ and WindowMulFix from 211 to 201 NNZ. They also found `escalarmulany_test` at **2,554 → 2,553 rows, 2,557 → 2,556 columns, 12,989 → 12,989 NNZ** and `mux4_1` at **9 → 9 rows, 10 → 10 columns, 51 → 50 NNZ**. All accepted combinations used two equations. Control tests separately exercise successful three- and four-equation moves. [Sweep](reports/r1cs-search/window-grid.json) · [Controls](tests/test_r1cs_search.py#L73)

The retry covered four circuits at three settings, 15 seconds per trial, and three jobs. It recovered the EdDSA and wider `mux4_1` gains. PointCompress finished in 1.694 s at `4:2` and timed out at both eight-row settings. SHA-256/448 timed out at all settings. [All retry trials](reports/r1cs-search/window-grid-retry.json)

| Window:max equations | Completed | Timeouts | Improved | Rows / columns / NNZ saved on the two common cases |
| --- | ---: | ---: | ---: | --- |
| `4:2` | 3 | 1 | 2 | 3 / 3 / 12 |
| `8:2` | 2 | 2 | 2 | 3 / 3 / 13 |
| `8:3` | 2 | 2 | 2 | 3 / 3 / 13 |

**Reproduction commands.**
```sh
.venv/bin/python scripts/benchmark_r1cs_grid.py /path/to/circom \
  benchmarks/circom-benchmarks/applications/*/src/main.circom \
  benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/*.circom \
  --jobs 4 --timeout 5 --output /tmp/crypto-window-grid.json

circomlib_tests=benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits
.venv/bin/python scripts/benchmark_r1cs_grid.py /path/to/circom \
  benchmarks/circom-benchmarks/applications/PointCompress/src/main.circom \
  "$circomlib_tests/eddsa_test.circom" "$circomlib_tests/mux4_1.circom" \
  "$circomlib_tests/sha256_test448.circom" \
  --setting 4:2 --setting 8:2 --setting 8:3 \
  --jobs 3 --timeout 15 --output /tmp/crypto-window-retry.json
```
Each grid subprocess uses Python with `-B`, `egglog_r1cs_search.py`, the compiled artifact, `--summary-only`, and the two search-setting flags. The grid saves summary metrics and timings, and the single-circuit `--output` run above saves the trace. [Grid runner](scripts/benchmark_r1cs_grid.py#L30)

## 4. Application pilots

The pilot used Circom compiler 2.2.2 from the `circom2` npm package 0.2.22. Trial wall time includes process startup and overhead. These results share the search implementation with Section 3. [Full pilot results and exact wrappers](reports/r1cs-search/application-pilot.json)

### In-repo applications

Seven circuits compiled, and MACI `quadVoteTally_small` hit a compile timeout. With a 15-second search cap and four jobs, `4:2` completed five trials with two improvements, and `8:2` completed three trials with one improvement. Three completed under both settings.

| Source | `4:2` | `8:2` |
| --- | --- | --- |
| Webb Poseidon VAnchor | Tied | Tied |
| Webb VAnchor forest | Tied | Tied |
| iden3 credential query MTP | Timeout | Timeout |
| iden3 credential query signature | Timeout | Timeout |
| MACI `updateStateTree_test` | Improved | Timeout |
| MACI `verifySignature_test` | Tied | Timeout |
| Semaphore | Improved | Improved |

| Improvement | Rows | Columns | NNZ |
| --- | ---: | ---: | ---: |
| MACI state tree, `4:2` | 20,083 → 20,081 | 20,067 → 20,065 | 202,519 → 202,515 |
| Semaphore, `4:2` | 5,554 → 5,553 | 5,579 → 5,578 | 69,717 → 69,715 |
| Semaphore, `8:2` | 5,554 → 5,552 | 5,579 → 5,577 | 69,717 → 69,715 |

**Reproduce** from the saved source list and settings. The original shell argv is unavailable.
```sh
apps=benchmarks/circom-benchmarks/applications
.venv/bin/python scripts/benchmark_r1cs_grid.py /path/to/circom2 \
  "$apps/Webb-tools/test/poseidon_vanchor_2_2.circom" \
  "$apps/Webb-tools/test/vanchor_forest_2_2.circom" \
  "$apps/iden3-core/src/credentialAtomicQueryMTPTest.circom" \
  "$apps/iden3-core/src/credentialAtomicQuerySigTest.circom" \
  "$apps/maci/src/updateStateTree_test.circom" \
  "$apps/maci/src/verifySignature_test.circom" \
  "$apps/maci/src/quadVoteTally_small.circom" \
  "$apps/semaphore/src/semaphore.circom" \
  --setting 4:2 --setting 8:2 --jobs 4 --timeout 15 \
  --output /tmp/crypto-application-pilot.json
```

### Privacy Pools v1.3.0

The pilot records commit `c312dcd58f6ad085204be61923c49f8065e4e9ae` and circomlib 2.0.5 for the fresh wrappers. The released binaries and freshly compiled `--O2` wrappers are distinct artifact sets. Hashes for the released artifacts and fresh withdrawal are in the pilot JSON. In particular, the released commitment reduction and the fresh commitment reduction use different starting matrices.

| Artifact | Baseline rows / columns / NNZ | `4:2` | `8:2` |
| --- | --- | --- | --- |
| Released commitment | 1,537 / 1,542 / 4,857 | **1,446 / 1,451 / 4,683** | Timeout |
| Released Merkle tree | 16,748 / 16,781 / 52,965 | Timeout | Timeout |
| Released withdrawal | 36,832 / 36,901 / 116,682 | Timeout | Timeout |
| Fresh `--O2` commitment wrapper | 714 / 719 / 9,012 | Tied | **713 / 718 / 9,012** |
| Fresh `--O2` withdrawal wrapper | 17,442 / 17,513 / 215,714 | **17,412 / 17,483 / 215,684** | Timeout |

Released commitment saved **91 rows and columns and 174 NNZ**. Its trial reports a maximum accepted row-combination size of zero, so this result should be attributed to the elimination path rather than to an accepted Egglog pair combination. The fresh withdrawal saved **30 rows, 30 columns, and 30 NNZ** with pairwise combinations. The saved repeat reports 60 trace steps, 8.906 s for search and verification, and 30 eliminated private wires `main.ASPRootChecker.nodes[1]` through `nodes[30]`. Its 30-row gain is about **0.17%** of the freshly compiled withdrawal circuit. [Pilot artifact hashes, wrappers, and repeat](reports/r1cs-search/application-pilot.json)

**Reproduction commands.** Use a local checkout of the recorded revision with dependencies installed. Save the two wrappers from `privacy_pools.fresh_o2_wrappers` in the checkout root so their relative includes resolve. The commands below reconstruct individual trials from the preserved settings. The grid's original shell invocation and its temporary index were not saved.
```sh
# From the pinned Privacy Pools checkout root
/path/to/circom2 commitment-benchmark.circom --O2 --r1cs -o /tmp
/path/to/circom2 withdraw-benchmark.circom --O2 --r1cs -o /tmp
/path/to/CryptoProject/.venv/bin/python /path/to/CryptoProject/scripts/egglog_r1cs_search.py \
  /tmp/withdraw-benchmark.r1cs --window-rows 4 --combination-size 2 \
  --output /tmp/crypto-withdraw-trace.json
/path/to/CryptoProject/.venv/bin/python /path/to/CryptoProject/scripts/egglog_r1cs_search.py \
  packages/circuits/build/commitment/commitment.r1cs \
  --window-rows 4 --combination-size 2 --summary-only
```
To reproduce the timeout comparisons, put `source` and `r1cs` entries for the released or freshly built binaries in a JSON array and use `benchmark_r1cs_grid.py /path/to/circom2 --compiled-index INDEX --setting 4:2 --setting 8:2 --timeout 15 --jobs 3 --output REPORT` for the released cases, or `--jobs 2` for the fresh cases. [Grid input contract](scripts/benchmark_r1cs_grid.py#L100)


## 5. Historical broad LLZK benchmark

This batch compared the whole baseline and Egglog lowering pipelines on native LLZK and LLZK generated by two frontends. The saved compiler binary and files predate the wire-shift implementation in commit `235e5cf`. The stock Circom `--O2` row-search cohort above is a separate experiment.

| Input | Source attempts | LLZK artifacts eligible | Frontend errors | Frontend timeouts | Baseline R1CS success | Egglog R1CS success |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Native LLZK, 79 files | 109 entries | 109 | — | — | 0 | 0 |
| Circom frontend | 319 | 258 | 0 | 61 | 180 | 80 |
| Noir ACIR frontend | 199 packages from 147 groups | 125 | 41 | 33 | 35 | 8 |
| Total eligible artifacts | — | **492** | — | — | **215** | **88** |

A partial Circom artifact from a timed-out frontend was attempted for diagnosis, giving 493 records in the combined JSON. Two Noir artifacts exceeded or failed their assembly preparation bound and were attempted as raw bytecode. The frontend stage cap was 20 seconds, each lowering invocation was capped at 45 seconds, and the default Egglog worker cap was 30 seconds. Dependency setup and lock waits can contribute to frontend timing. The generated run used concurrent jobs, so wall times are diagnostic. [Coverage summary](reports/benchmark-suite/SUMMARY.md) · [Toolchain, normalization, and limits](reports/benchmark-suite/PROVENANCE.md)

All **88 paired successes** tied individually for rows, columns, and NNZ. The pair totals on both sides were **14,640 rows, 20,939 columns, and 33,146 NNZ**. One had zero rows. **127 cases** that succeeded at baseline failed or timed out with Egglog. The categorized causes were **68 worker timeouts, 29 input node-budget failures, 28 Python recursion-limit failures, and 2 outer compiler timeouts**. Thus the saved result at this budget is a coverage reduction with no measured matrix gains in the common cohort. A timeout records an outcome within this run's budget. Native failures in both modes were 46 unresolved scalar-storage cases, 34 unsupported column-member cases, 26 unsupported containment cases, and three structural operations requiring a compile-time value. [Coverage summary](reports/benchmark-suite/SUMMARY.md) · [Native report](reports/benchmark-suite/README.md)

### Arithmetic-only fallback on native LLZK

This fallback compiled 109 baseline cases and 51 Egglog cases. The remaining Egglog cases hit 53 worker timeouts and five input node-budget failures. Totals below are computed from the 51 common results in the CSV, with empty counts interpreted as zero. Whole-module counts include unchanged witness code. Selecting multiple entry points from one source can repeat module-wide counts.

| Field operation | Baseline total | Egglog total | Lower / equal / higher per pair |
| --- | ---: | ---: | --- |
| Multiplication | 5,137 | 5,290 | 21 / 13 / 17 |
| Addition | 5,039 | 8,108 | 1 / 0 / 50 |
| Subtraction | 3,829 | 818 | 51 / 0 / 0 |
| Negation | 703 | 1,857 | 6 / 14 / 31 |

The operation mix changes substantially, including the lowering of subtraction to addition and negation. The paired multiplication count rises overall. The native fallback offers no paired matrix measurement, because both R1CS pipelines failed on all native inputs. [Arithmetic CSV](reports/benchmark-suite/results.csv)

### Commands, frontends, and per-case provenance

**Recorded arguments.** The following driver arguments are saved in [native run metadata](reports/benchmark-suite/run_info.json) and [generated run metadata](reports/benchmark-suite/generated/run_info.json). The Python executable is made explicit below. The generated command is the recorded resumed run. Use fresh report and artifact destinations for a new optimizer revision or to keep the archived reports intact.
```sh
.venv/bin/python scripts/benchmark_suite.py build/llzk_mlir_app \
  --resume --jobs 2 --timeout 45

.venv/bin/python scripts/benchmark_suite.py build/llzk_mlir_app \
  --skip-checked-in \
  --generated-dir build/benchmark-frontends/circom \
  --generated-dir build/frontends/noir-benchmarks-all/build/benchmark-frontends/noir \
  --no-arithmetic-fallback \
  --acir2llzk build/frontend-target/debug/acir2llzk \
  --retry-preparation-failures \
  --artifacts build/benchmark-suite-generated \
  --report reports/benchmark-suite/generated \
  --timeout 45 --jobs 8 --resume
```

The per-case `command` arrays have full original executable, normalized input, and output paths. The local path prefix and artifact directory are placeholders in these examples. The arithmetic-only Egglog invocation consumes the baseline arithmetic IR.
```sh
build/llzk_mlir_app INPUT.llzk --mlir-print-op-on-diagnostic=false \
  --llzk-constraint-flattening-r1cs-lowering -o BASELINE.mlir
build/llzk_mlir_app INPUT.llzk --mlir-print-op-on-diagnostic=false \
  --zk-optimize-r1cs -o EGGLOG.mlir
build/llzk_mlir_app INPUT.llzk --mlir-print-op-on-diagnostic=false \
  --llzk-remove-unnecessary-ops --zk-field-peephole --canonicalize --cse \
  -o ARITHMETIC_BASELINE.mlir
build/llzk_mlir_app ARITHMETIC_BASELINE.mlir --mlir-print-op-on-diagnostic=false \
  --zk-egglog-opt --zk-field-peephole --canonicalize --cse -o ARITHMETIC_EGGLOG.mlir
```

**Frontend reproduction commands.** The original driver argv is missing from the saved frontend metadata. These commands use the checked-in driver interfaces, the saved executable locations, and the recorded 20-second cap and four jobs. The Noir group staging must use the generated copy of the benchmark tree with all 147 groups enabled. The saved Noir build required its compatibility patch and Nargo `1.0.0-beta.19`. [Frontend metadata](reports/benchmark-suite/frontends/run_info.json) · [Frontend build notes and pinned revisions](reports/benchmark-suite/PROVENANCE.md)
```sh
.venv/bin/python benchmarks/circom-benchmarks/scripts/circom_to_llzk_eval.py \
  --concrete --circom-bin build/frontend-target/debug/circom \
  --output-dir build/benchmark-frontends/circom --timeout 20 --nthreads 4

.venv/bin/python benchmarks/noir-benchmarks/scripts/noir_to_llzk_eval.py \
  --benchmark_dir build/frontends/noir-benchmarks-all \
  --output-dir build/frontends/noir-benchmarks-all/build/benchmark-frontends/noir \
  --nargo-bin build/frontends/nargo --a2l-bin build/frontend-target/debug/acir2llzk \
  --timeout 20 --nthreads 4
```
The summarizer command is `.venv/bin/python scripts/summarize_benchmarks.py REPORT_ROOT`. It regenerates files in the specified report root, so use a copied or newly generated report directory for reproduction. [Summarizer](scripts/summarize_benchmarks.py)

## 6. Verification, build, and useful follow-up runs

The [codebase overview](CODEBASE_OVERVIEW.md#L421) records **16 passing compiler integration tests** and **six passing standalone row-search tests** for the checkout it describes (`1c0847c`). The compiler tests cover field identities, factoring, opaque leaves, dominance, assertion preservation, costs and budgets, compiler lowering, auxiliary witnesses, and private-state shifts. The standalone tests check reversible projection, public boundary preservation, wider windows, three- and four-row combinations, and exact quadratic factorization. These checks and the MiMC7 reference comparisons are evidence for the exercised transformations. Application-wide witness validation and prover performance remain unmeasured. [Compiler tests](tests/test_optimizer.py) · [Standalone tests](tests/test_r1cs_search.py)

**Reproduce the build and the recorded test commands.** The LLZK degree-lowering lifetime patch is needed for the documented MiMC7 runs. On a fresh submodule checkout, check and apply it once. Use the Nix environment or an appropriately configured external LLVM/MLIR toolchain. The pinned Python dependency is `egglog==14.0.0`.
```sh
git submodule update --init --recursive
git -C lib/llzk-lib apply --check ../../patches/llzk-poly-lowering-lifetime.patch
git -C lib/llzk-lib apply ../../patches/llzk-poly-lowering-lifetime.patch
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
(
  cd lib/llzk-lib
  nix develop --command bash -c \
    'cmake -S ../.. -B ../../build && cmake --build ../../build --target llzk_mlir_app'
)
cmake --build build --target check-optimizer -j 4
.venv/bin/python -B -m unittest discover -s tests -p test_r1cs_search.py
```

1. **Run a same-revision MiMC7 ablation first.** Use one source, one build, and four configurations: baseline + cleanup, arithmetic extraction only, wire shift only, and both. Retain the manual chain and circomlib comparison. The current compiler exposes the arithmetic pass through `--zk-egglog-opt` and calls the wire shift internally in `--zk-optimize-r1cs`. An explicit arithmetic pipeline without the wire shift is documented in the README. A wire-shift-only full lowering requires a pipeline variant that omits the arithmetic stage. Verify the same witnesses and report counts and compile time for each configuration. [Pipeline entry points](src/ArithmeticOptimization.cpp#L1080) · [Explicit arithmetic pipeline](README.md#L90)
2. **Make one post-`--O2` application example end to end.** Rerun the fresh Privacy Pools withdrawal with a four-row window. Save the binary hash, complete trace, and projected and reconstructed valid witnesses. To claim a proving effect, run one fixed prover on both circuit-and-witness pairs with repeated measurements. The saved experiment shows matrix savings and a verified trace. [Withdrawal pilot](reports/r1cs-search/application-pilot.json)
3. **Rerun a fixed broad subset if the paper makes a current coverage claim.** Preserve successful and failed cohorts and log their bounds, revision, and coverage denominator. The existing broad run is sufficient as historical evidence. [Historical benchmark provenance](reports/benchmark-suite/PROVENANCE.md)

## Appendix A. Raw result inventory

| Artifact | Contents |
| --- | --- |
| [LLZK native results](reports/benchmark-suite/results.csv) and [native JSON](reports/benchmark-suite/results.json) | Four mode outcomes per native case, timings, field-operation counts, diagnostics, and compiler commands |
| [Generated LLZK CSV](reports/benchmark-suite/generated/results.csv) and [generated JSON](reports/benchmark-suite/generated/results.json) | Baseline and optimized records, including the partial frontend artifact |
| [Combined matrix and status CSV](reports/benchmark-suite/constraint-counts.csv) | All 492 comparison-eligible artifacts, with before/after constraint counts and statuses |
| [Complete benchmark JSON](reports/benchmark-suite/all_results.json) | All 493 records including command arrays, source hashes, timings, field information, and available matrix measurements |
| [Circom frontend CSV](reports/benchmark-suite/frontends/circom.csv) and [Noir frontend CSV](reports/benchmark-suite/frontends/noir.csv) | All 319 and 199 respective source cases with statuses and timings |
| [Default row search](reports/r1cs-search/results.json) | All 65 results with before/after costs and search and verification times |
| [Search window sweep](reports/r1cs-search/window-grid.json) | All 585 trials with per-setting summaries |
| [Window retry](reports/r1cs-search/window-grid-retry.json) | All 12 retry trials |
| [Application pilot](reports/r1cs-search/application-pilot.json) | In-repo application and Privacy Pools trials, wrapper text, hashes, repeat, and eliminated wire names |
| [Arithmetic JSON input](examples/egglog_factoring_input.json) and [output](examples/egglog_factoring_output.json) | Concrete example of the LLZK arithmetic worker's format and extraction |
| [Compiler README](README.md) and [slides](optimization-slides.typ) | Factoring and MiMC7 measurements, plus the historical CoR result in the slides |

## Appendix B. All 65 default post-`--O2` circuit outcomes

Counts are shown as `rows / columns / NNZ`. All 65 completed. A dash indicates identical recorded counts.

| Circuit | Circom `--O2` | After search |
| --- | --- | --- |
| [BinSum/src/main.circom](benchmarks/circom-benchmarks/applications/BinSum/src/main.circom) | 4 / 8 / 14 | — |
| [BitElementMulAny/src/main.circom](benchmarks/circom-benchmarks/applications/BitElementMulAny/src/main.circom) | 9 / 15 / 44 | — |
| [Decoder/src/main.circom](benchmarks/circom-benchmarks/applications/Decoder/src/main.circom) | 10 / 11 / 35 | — |
| [Edwards2Montgomery/src/main.circom](benchmarks/circom-benchmarks/applications/Edwards2Montgomery/src/main.circom) | 2 / 5 / 8 | — |
| [EmulatedAesencSubstituteBytes/src/main.circom](benchmarks/circom-benchmarks/applications/EmulatedAesencSubstituteBytes/src/main.circom) | 0 / 33 / 0 | — |
| [FpMultiply/src/main.circom](benchmarks/circom-benchmarks/applications/FpMultiply/src/main.circom) | 1,684 / 1,689 / 8,876 | — |
| [LessThanBounded/src/main.circom](benchmarks/circom-benchmarks/applications/LessThanBounded/src/main.circom) | 3 / 6 / 9 | — |
| [Montgomery2Edwards/src/main.circom](benchmarks/circom-benchmarks/applications/Montgomery2Edwards/src/main.circom) | 2 / 5 / 8 | — |
| [MontgomeryAdd/src/main.circom](benchmarks/circom-benchmarks/applications/MontgomeryAdd/src/main.circom) | 3 / 8 / 16 | — |
| [MontgomeryDouble/src/main.circom](benchmarks/circom-benchmarks/applications/MontgomeryDouble/src/main.circom) | 4 / 7 / 18 | — |
| [Num2Bits/src/main.circom](benchmarks/circom-benchmarks/applications/Num2Bits/src/main.circom) | 256 / 257 / 1,021 | — |
| [Num2BitsCheck/src/main.circom](benchmarks/circom-benchmarks/applications/Num2BitsCheck/src/main.circom) | 64 / 66 / 318 | — |
| [PointCompress/src/main.circom](benchmarks/circom-benchmarks/applications/PointCompress/src/main.circom) | 692 / 686 / 3,340 | 686 / 680 / 3,280 |
| [SignedFpCarryModP/src/main.circom](benchmarks/circom-benchmarks/applications/SignedFpCarryModP/src/main.circom) | 519 / 519 / 2,758 | — |
| [Window4/src/main.circom](benchmarks/circom-benchmarks/applications/Window4/src/main.circom) | 38 / 45 / 215 | 38 / 45 / 212 |
| [WindowMulFix/src/main.circom](benchmarks/circom-benchmarks/applications/WindowMulFix/src/main.circom) | 37 / 43 / 211 | 37 / 43 / 208 |
| [fulladder/src/main.circom](benchmarks/circom-benchmarks/applications/fulladder/src/main.circom) | 2 / 4 / 6 | — |
| [onlycarry/src/main.circom](benchmarks/circom-benchmarks/applications/onlycarry/src/main.circom) | 2 / 5 / 6 | — |
| [aliascheck_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/aliascheck_test.circom) | 261 / 515 / 1,566 | — |
| [babyadd_tester.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/babyadd_tester.circom) | 6 / 11 / 25 | — |
| [babycheck_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/babycheck_test.circom) | 3 / 5 / 11 | — |
| [babypbk_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/babypbk_test.circom) | 776 / 777 / 5,378 | — |
| [binsub_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/binsub_test.circom) | 49 / 49 / 241 | — |
| [constants_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/constants_test.circom) | 1 / 2 / 2 | — |
| [eddsa_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/eddsa_test.circom) | 7,554 / 8,381 / 47,462 | 7,551 / 8,378 / 47,450 |
| [eddsamimc_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/eddsamimc_test.circom) | 5,712 / 5,714 / 29,308 | 5,709 / 5,711 / 29,296 |
| [eddsaposeidon_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/eddsaposeidon_test.circom) | 4,217 / 4,217 / 29,497 | 4,214 / 4,214 / 29,485 |
| [edwards2montgomery.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/edwards2montgomery.circom) | 2 / 5 / 8 | — |
| [escalarmul_min_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/escalarmul_min_test.circom) | 762 / 1,019 / 4,583 | — |
| [escalarmul_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/escalarmul_test.circom) | 1,009 / 1,010 / 6,556 | — |
| [escalarmul_test_min.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/escalarmul_test_min.circom) | 762 / 1,019 / 4,583 | — |
| [escalarmulany_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/escalarmulany_test.circom) | 2,554 / 2,557 / 12,989 | — |
| [escalarmulfix_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/escalarmulfix_test.circom) | 776 / 777 / 5,378 | — |
| [escalarmulw4table.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/escalarmulw4table.circom) | 32 / 33 / 63 | — |
| [escalarmulw4table_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/escalarmulw4table_test.circom) | 31 / 33 / 61 | — |
| [escalarmulw4table_test3.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/escalarmulw4table_test3.circom) | 31 / 33 / 61 | — |
| [greatereqthan.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/greatereqthan.circom) | 33 / 35 / 166 | — |
| [greaterthan.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/greaterthan.circom) | 33 / 35 / 165 | — |
| [isequal.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/isequal.circom) | 2 / 5 / 8 | — |
| [iszero.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/iszero.circom) | 2 / 4 / 6 | — |
| [lesseqthan.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/lesseqthan.circom) | 33 / 35 / 166 | — |
| [lessthan.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/lessthan.circom) | 33 / 35 / 165 | — |
| [mimc_sponge_hash_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/mimc_sponge_hash_test.circom) | 2,640 / 2,644 / 14,059 | — |
| [mimc_sponge_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/mimc_sponge_test.circom) | 660 / 664 / 3,514 | — |
| [mimc_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/mimc_test.circom) | 364 / 367 / 1,636 | — |
| [montgomery2edwards.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/montgomery2edwards.circom) | 2 / 5 / 8 | — |
| [montgomeryadd.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/montgomeryadd.circom) | 3 / 8 / 16 | — |
| [montgomerydouble.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/montgomerydouble.circom) | 4 / 7 / 18 | — |
| [mux1_1.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/mux1_1.circom) | 1 / 2 / 4 | — |
| [mux2_1.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/mux2_1.circom) | 3 / 4 / 15 | 3 / 4 / 14 |
| [mux3_1.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/mux3_1.circom) | 5 / 6 / 28 | — |
| [mux4_1.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/mux4_1.circom) | 9 / 10 / 51 | — |
| [pedersen2_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/pedersen2_test.circom) | 701 / 702 / 4,755 | — |
| [pedersen_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/pedersen_test.circom) | 1,996 / 1,997 / 13,455 | — |
| [pointbits_loopback.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/pointbits_loopback.circom) | 2,333 / 2,325 / 15,211 | — |
| [poseidon3_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/poseidon3_test.circom) | 240 / 243 / 3,040 | — |
| [poseidon6_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/poseidon6_test.circom) | 321 / 327 / 8,088 | — |
| [poseidonex_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/poseidonex_test.circom) | 612 / 630 / 18,707 | — |
| [sha256_2_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/sha256_2_test.circom) | 30,134 / 29,823 / 220,291 | — |
| [sha256_test448.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/sha256_test448.circom) | 59,051 / 58,876 / 372,448 | — |
| [sha256_test512.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/sha256_test512.circom) | 59,281 / 59,170 / 373,895 | — |
| [sign_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/sign_test.circom) | 262 / 516 / 1,555 | — |
| [smtprocessor10_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/smtprocessor10_test.circom) | 6,545 / 6,556 / 74,956 | — |
| [smtverifier10_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/smtverifier10_test.circom) | 4,063 / 4,074 / 44,006 | — |
| [sum_test.circom](benchmarks/circom-benchmarks/libs/zksolid-libs/circomlib/test/circuits/sum_test.circom) | 97 / 97 / 481 | — |

## Appendix C. All historical LLZK matrix attempts

Successful cells show `rows / columns / NNZ`. The tables include failed and timed-out lowerings. The timing, diagnostic, and arithmetic-fallback fields are in the linked raw files in Appendix A.

<details>
<summary>LLZK (109 attempted artifacts)</summary>

| Circuit or entry point | Baseline | Egglog |
| --- | --- | --- |
| `airbender/add_op.llzk::add_op` | failure | failure |
| `airbender/add_sub_lui_auipc_mop.llzk::add_sub_lui_auipc_mop` | failure | failure |
| `airbender/addmod_op.llzk::addmod_op` | failure | failure |
| `airbender/and_op.llzk::and_op` | failure | failure |
| `airbender/auipc_op.llzk::auipc_op` | failure | failure |
| `airbender/bigint_with_control_delegation.llzk::bigint_with_control_delegation` | failure | failure |
| `airbender/blake2_with_extended_control_delegation.llzk::blake2_with_extended_control_delegation` | failure | failure |
| `airbender/conditional_op.llzk::conditional_op` | failure | failure |
| `airbender/csrrw_op.llzk::csrrw_op` | failure | failure |
| `airbender/divrem_op_signed.llzk::divrem_op_signed` | failure | failure |
| `airbender/divrem_op_unsigned_only.llzk::divrem_op_unsigned_only` | failure | failure |
| `airbender/jump_branch_slt.llzk::jump_branch_slt` | failure | failure |
| `airbender/jump_op_trusted.llzk::jump_op_trusted` | failure | failure |
| `airbender/jump_op_untrusted.llzk::jump_op_untrusted` | failure | failure |
| `airbender/keccak_special5_delegation.llzk::keccak_special5_delegation` | failure | failure |
| `airbender/load_op.llzk::load_op` | failure | failure |
| `airbender/load_store_subword_only.llzk::load_store_subword_only` | failure | failure |
| `airbender/load_store_word_only.llzk::load_store_word_only` | failure | failure |
| `airbender/lui_op.llzk::lui_op` | failure | failure |
| `airbender/mul_div.llzk::mul_div` | failure | failure |
| `airbender/mul_op_signed.llzk::mul_op_signed` | failure | failure |
| `airbender/mul_op_unsigned_only.llzk::mul_op_unsigned_only` | failure | failure |
| `airbender/mulmod_op.llzk::mulmod_op` | failure | failure |
| `airbender/optimized_decoder.llzk::optimized_decoder` | failure | failure |
| `airbender/or_op.llzk::or_op` | failure | failure |
| `airbender/shift_binary_csr.llzk::shift_binary_csr` | failure | failure |
| `airbender/sll_op.llzk::sll_op` | failure | failure |
| `airbender/sra_op.llzk::sra_op` | failure | failure |
| `airbender/srl_op.llzk::srl_op` | failure | failure |
| `airbender/store_op.llzk::store_op` | failure | failure |
| `airbender/sub_op.llzk::sub_op` | failure | failure |
| `airbender/submod_op.llzk::submod_op` | failure | failure |
| `airbender/unified_reduced_machine.llzk::unified_reduced_machine` | failure | failure |
| `airbender/xor_op.llzk::xor_op` | failure | failure |
| `plonky3/sp1-hypercube/Add.llzk::Add` | failure | failure |
| `plonky3/sp1-hypercube/Addi.llzk::Addi` | failure | failure |
| `plonky3/sp1-hypercube/Addw.llzk::Addw` | failure | failure |
| `plonky3/sp1-hypercube/Bitwise.llzk::AND` | failure | failure |
| `plonky3/sp1-hypercube/Bitwise.llzk::OR` | failure | failure |
| `plonky3/sp1-hypercube/Bitwise.llzk::XOR` | failure | failure |
| `plonky3/sp1-hypercube/Bls12381AddAssign.llzk::Bls12381AddAssign` | failure | failure |
| `plonky3/sp1-hypercube/Bls12381Fp2AddSubAssign.llzk::Bls12381Fp2AddSubAssign` | failure | failure |
| `plonky3/sp1-hypercube/Bls12381Fp2MulAssign.llzk::Bls12381Fp2MulAssign` | failure | failure |
| `plonky3/sp1-hypercube/Bls12381FpOpAssign.llzk::Bls12381FpOpAssign` | failure | failure |
| `plonky3/sp1-hypercube/Bn254AddAssign.llzk::Bn254AddAssign` | failure | failure |
| `plonky3/sp1-hypercube/Bn254Fp2AddSubAssign.llzk::Bn254Fp2AddSubAssign` | failure | failure |
| `plonky3/sp1-hypercube/Bn254Fp2MulAssign.llzk::Bn254Fp2MulAssign` | failure | failure |
| `plonky3/sp1-hypercube/Bn254FpOpAssign.llzk::Bn254FpOpAssign` | failure | failure |
| `plonky3/sp1-hypercube/Branch.llzk::BEQ` | failure | failure |
| `plonky3/sp1-hypercube/Branch.llzk::BGE` | failure | failure |
| `plonky3/sp1-hypercube/Branch.llzk::BGEU` | failure | failure |
| `plonky3/sp1-hypercube/Branch.llzk::BLT` | failure | failure |
| `plonky3/sp1-hypercube/Branch.llzk::BLTU` | failure | failure |
| `plonky3/sp1-hypercube/Branch.llzk::BNE` | failure | failure |
| `plonky3/sp1-hypercube/DivRem.llzk::DIV` | failure | failure |
| `plonky3/sp1-hypercube/DivRem.llzk::DIVU` | failure | failure |
| `plonky3/sp1-hypercube/DivRem.llzk::DIVUW` | failure | failure |
| `plonky3/sp1-hypercube/DivRem.llzk::DIVW` | failure | failure |
| `plonky3/sp1-hypercube/DivRem.llzk::REM` | failure | failure |
| `plonky3/sp1-hypercube/DivRem.llzk::REMU` | failure | failure |
| `plonky3/sp1-hypercube/DivRem.llzk::REMUW` | failure | failure |
| `plonky3/sp1-hypercube/DivRem.llzk::REMW` | failure | failure |
| `plonky3/sp1-hypercube/EdAddAssign.llzk::EdAddAssign` | failure | failure |
| `plonky3/sp1-hypercube/EdDecompress.llzk::EdDecompress` | failure | failure |
| `plonky3/sp1-hypercube/Jal.llzk::Jal` | failure | failure |
| `plonky3/sp1-hypercube/Jalr.llzk::Jalr` | failure | failure |
| `plonky3/sp1-hypercube/KeccakPermute.llzk::KeccakPermute` | failure | failure |
| `plonky3/sp1-hypercube/KeccakPermuteControl.llzk::KeccakPermuteControl` | failure | failure |
| `plonky3/sp1-hypercube/LoadByte.llzk::LB` | failure | failure |
| `plonky3/sp1-hypercube/LoadByte.llzk::LBU` | failure | failure |
| `plonky3/sp1-hypercube/LoadDouble.llzk::LoadDouble` | failure | failure |
| `plonky3/sp1-hypercube/LoadHalf.llzk::LH` | failure | failure |
| `plonky3/sp1-hypercube/LoadHalf.llzk::LHU` | failure | failure |
| `plonky3/sp1-hypercube/LoadWord.llzk::LW` | failure | failure |
| `plonky3/sp1-hypercube/LoadWord.llzk::LWU` | failure | failure |
| `plonky3/sp1-hypercube/LoadX0.llzk::LB` | failure | failure |
| `plonky3/sp1-hypercube/LoadX0.llzk::LBU` | failure | failure |
| `plonky3/sp1-hypercube/LoadX0.llzk::LD` | failure | failure |
| `plonky3/sp1-hypercube/LoadX0.llzk::LH` | failure | failure |
| `plonky3/sp1-hypercube/LoadX0.llzk::LHU` | failure | failure |
| `plonky3/sp1-hypercube/LoadX0.llzk::LW` | failure | failure |
| `plonky3/sp1-hypercube/LoadX0.llzk::LWU` | failure | failure |
| `plonky3/sp1-hypercube/Lt.llzk::SLT` | failure | failure |
| `plonky3/sp1-hypercube/Lt.llzk::SLTU` | failure | failure |
| `plonky3/sp1-hypercube/Mul.llzk::MUL` | failure | failure |
| `plonky3/sp1-hypercube/Mul.llzk::MULH` | failure | failure |
| `plonky3/sp1-hypercube/Mul.llzk::MULHSU` | failure | failure |
| `plonky3/sp1-hypercube/Mul.llzk::MULHU` | failure | failure |
| `plonky3/sp1-hypercube/Mul.llzk::MULW` | failure | failure |
| `plonky3/sp1-hypercube/Poseidon2.llzk::Poseidon2` | failure | failure |
| `plonky3/sp1-hypercube/Secp256k1AddAssign.llzk::Secp256k1AddAssign` | failure | failure |
| `plonky3/sp1-hypercube/Secp256r1AddAssign.llzk::Secp256r1AddAssign` | failure | failure |
| `plonky3/sp1-hypercube/ShaCompress.llzk::COMPRESS` | failure | failure |
| `plonky3/sp1-hypercube/ShaCompress.llzk::FINALIZE` | failure | failure |
| `plonky3/sp1-hypercube/ShaCompress.llzk::INIT` | failure | failure |
| `plonky3/sp1-hypercube/ShaCompressControl.llzk::ShaCompressControl` | failure | failure |
| `plonky3/sp1-hypercube/ShaExtend.llzk::ShaExtend` | failure | failure |
| `plonky3/sp1-hypercube/ShaExtendControl.llzk::ShaExtendControl` | failure | failure |
| `plonky3/sp1-hypercube/StoreByte.llzk::StoreByte` | failure | failure |
| `plonky3/sp1-hypercube/StoreDouble.llzk::StoreDouble` | failure | failure |
| `plonky3/sp1-hypercube/StoreHalf.llzk::StoreHalf` | failure | failure |
| `plonky3/sp1-hypercube/StoreWord.llzk::StoreWord` | failure | failure |
| `plonky3/sp1-hypercube/Sub.llzk::Sub` | failure | failure |
| `plonky3/sp1-hypercube/Subw.llzk::Subw` | failure | failure |
| `plonky3/sp1-hypercube/SyscallInstrs.llzk::SyscallInstrs` | failure | failure |
| `plonky3/sp1-hypercube/U256XU2048Mul.llzk::U256XU2048Mul` | failure | failure |
| `plonky3/sp1-hypercube/UType.llzk::UType` | failure | failure |
| `plonky3/sp1-hypercube/Uint256MulMod.llzk::Uint256MulMod` | failure | failure |
| `plonky3/sp1-hypercube/Uint256Ops.llzk::Uint256Ops` | failure | failure |

</details>

<details>
<summary>Circom (259 attempted artifacts)</summary>

| Circuit or entry point | Baseline | Egglog |
| --- | --- | --- |
| `applications/BinSum/src/main.circom` | 4 / 11 / 14 | 4 / 11 / 14 |
| `applications/BitElementMulAny/src/main.circom` | 24 / 30 / 74 | 24 / 30 / 74 |
| `applications/Decoder/src/main.circom` | 10 / 11 / 35 | 10 / 11 / 35 |
| `applications/Edwards2Montgomery/src/main.circom` | 2 / 8 / 8 | 2 / 8 / 8 |
| `applications/EmulatedAesencSubstituteBytes/src/main.circom` | 0 / 33 / 0 | 0 / 33 / 0 |
| `applications/FpMultiply/src/main.circom` | failure | failure |
| `applications/LessThanBounded/src/main.circom` | 5 / 11 / 13 | 5 / 11 / 13 |
| `applications/Montgomery2Edwards/src/main.circom` | 2 / 8 / 8 | 2 / 8 / 8 |
| `applications/MontgomeryAdd/src/main.circom` | 3 / 8 / 16 | 3 / 8 / 16 |
| `applications/MontgomeryDouble/src/main.circom` | 4 / 7 / 18 | 4 / 7 / 18 |
| `applications/Num2Bits/src/main.circom` | 256 / 260 / 1,021 | failure |
| `applications/Num2BitsCheck/src/main.circom` | 66 / 68 / 259 | timeout |
| `applications/PointCompress/src/main.circom` | failure | failure |
| `applications/SignedFpCarryModP/src/main.circom` | failure | failure |
| `applications/Webb-tools/test/poseidon_vanchor_2_2.circom` | failure | failure |
| `applications/Webb-tools/test/poseidon_vanchor_2_8.circom` | failure | failure |
| `applications/Webb-tools/test/vanchor_forest_2_2.circom` | failure | failure |
| `applications/Webb-tools/test/vanchor_forest_2_8.circom` | failure | failure |
| `applications/Window4/src/main.circom` | 90 / 97 / 319 | timeout |
| `applications/WindowMulFix/src/main.circom` | 90 / 96 / 317 | timeout |
| `applications/aes-circom/src/aes_256_ctr_test.circom` | failure | failure |
| `applications/aes-circom/src/aes_256_encrypt_test.circom` | failure | failure |
| `applications/aes-circom/src/aes_256_key_expansion_test.circom` | failure | failure |
| `applications/aes-circom/src/gfmul_int_test.circom` | 153,860 / 154,115 / 456,460 | failure |
| `applications/aes-circom/src/mul_test.circom` | 24,704 / 24,833 / 73,793 | failure |
| `applications/fulladder/src/main.circom` | 2 / 6 / 6 | 2 / 6 / 6 |
| `applications/hydra/src/hydra-s1.circom` | failure | failure |
| `applications/hydra/src/verify-hydra-commitment.circom` | failure | failure |
| `applications/hydra/src/verify-merkle-path.circom` | failure | timeout |
| `applications/iden3-core/src/auth.circom` | failure | failure |
| `applications/iden3-core/src/authTest.circom` | failure | failure |
| `applications/iden3-core/src/authWithRelayTest.circom` | failure | failure |
| `applications/iden3-core/src/credentialAtomicQueryMTP.circom` | failure | failure |
| `applications/iden3-core/src/credentialAtomicQueryMTPTest.circom` | failure | failure |
| `applications/iden3-core/src/credentialAtomicQueryMTPWithRelay.circom` | failure | failure |
| `applications/iden3-core/src/credentialAtomicQueryMTPWithRelayTest.circom` | failure | failure |
| `applications/iden3-core/src/credentialAtomicQuerySig.circom` | 211,357 / 211,546 / 608,072 | failure |
| `applications/iden3-core/src/credentialAtomicQuerySigTest.circom` | 211,357 / 211,546 / 608,072 | failure |
| `applications/iden3-core/src/idOwnershipBySignatureTest.circom` | failure | failure |
| `applications/iden3-core/src/idOwnershipBySignatureWithRelayTest.circom` | failure | failure |
| `applications/iden3-core/src/inTest.circom` | 280 / 284 / 1,078 | failure |
| `applications/iden3-core/src/poseidon.circom` | 935 / 939 / 2,644 | timeout |
| `applications/iden3-core/src/poseidon14.circom` | 3,018 / 3,033 / 9,919 | timeout |
| `applications/iden3-core/src/poseidon16.circom` | 3,692 / 3,709 / 12,295 | timeout |
| `applications/iden3-core/src/queryTest.circom` | 848 / 850 / 3,271 | failure |
| `applications/iden3-core/src/stateTransition.circom` | failure | failure |
| `applications/iden3-core/src/stateTransitionTest.circom` | failure | failure |
| `applications/iden3-core/src/utils_GetValueByIndex.circom` | 44 / 53 / 137 | 44 / 53 / 137 |
| `applications/iden3-core/src/utils_checkIdenStateMatchesRoots.circom` | failure | timeout |
| `applications/iden3-core/src/utils_getClaimExpiration.circom` | 324 / 332 / 1,222 | failure |
| `applications/iden3-core/src/utils_getClaimSubjectOtherIden.circom` | 489 / 496 / 1,631 | failure |
| `applications/iden3-core/src/utils_getSubjectLocation.circom` | 5 / 38 / 12 | 5 / 38 / 12 |
| `applications/iden3-core/src/utils_isExpirable.circom` | 1 / 34 / 2 | 1 / 34 / 2 |
| `applications/iden3-core/src/utils_isUpdatable.circom` | 1 / 34 / 2 | 1 / 34 / 2 |
| `applications/iden3-core/src/utils_verifyClaimSignature.circom` | failure | failure |
| `applications/iden3-core/src/utils_verifyCredentialSubject.circom` | failure | failure |
| `applications/iden3-core/src/utils_verifyExpirationTime.circom` | failure | failure |
| `applications/keccak256-circom/src/chi_test.circom` | 35,200 / 36,801 / 81,600 | timeout |
| `applications/keccak256-circom/src/iota10_test.circom` | 2,048 / 3,649 / 4,228 | 2,048 / 3,649 / 4,228 |
| `applications/keccak256-circom/src/iota3_test.circom` | 2,048 / 3,649 / 4,227 | 2,048 / 3,649 / 4,227 |
| `applications/keccak256-circom/src/keccakfRound0_test.circom` | 89,920 / 91,521 / 205,121 | failure |
| `applications/keccak256-circom/src/keccakfRound20_test.circom` | 89,920 / 91,521 / 205,125 | failure |
| `applications/keccak256-circom/src/pad_test.circom` | 3,000 / 2,433 / 4,339 | 3,000 / 2,433 / 4,339 |
| `applications/keccak256-circom/src/rhopi_test.circom` | 20,032 / 21,633 / 43,136 | timeout |
| `applications/keccak256-circom/src/squeeze_test.circom` | 256 / 1,857 / 512 | 256 / 1,857 / 512 |
| `applications/keccak256-circom/src/theta_test.circom` | 24,640 / 26,241 / 60,160 | timeout |
| `applications/maci/src/batchUpdateStateTree_test.circom` | 294,232 / 294,028 / 910,666 | failure |
| `applications/maci/src/calculateTotal_test.circom` | 7 / 14 / 19 | 7 / 14 / 19 |
| `applications/maci/src/decrypt_test.circom` | 1,835 / 1,843 / 8,219 | timeout |
| `applications/maci/src/ecdh_test.circom` | 8,130 / 8,133 / 23,385 | failure |
| `applications/maci/src/hasher11_test.circom` | 4,257 / 4,269 / 12,196 | timeout |
| `applications/maci/src/hasher5_test.circom` | 1,359 / 1,365 / 3,964 | timeout |
| `applications/maci/src/hashleftright_test.circom` | 771 / 774 / 2,137 | timeout |
| `applications/maci/src/merkleTreeCheckRoot_test.circom` | 11,596 / 11,613 / 32,117 | timeout |
| `applications/maci/src/merkleTreeInclusionProof_test.circom` | 3,130 / 3,136 / 8,668 | timeout |
| `applications/maci/src/merkleTreeLeafExists_test.circom` | failure | timeout |
| `applications/maci/src/performChecksBeforeUpdate_test.circom` | 66,738 / 66,708 / 207,108 | failure |
| `applications/maci/src/publicKey_test.circom` | 10,114 / 10,115 / 34,163 | failure |
| `applications/maci/src/quadVoteTally_large.circom` (partial frontend artifact) | failure | failure |
| `applications/maci/src/quadVoteTally_medium.circom` | timeout | timeout |
| `applications/maci/src/quadVoteTally_small.circom` | timeout | timeout |
| `applications/maci/src/quadVoteTally_test.circom` | 80,763 / 80,939 / 233,460 | failure |
| `applications/maci/src/quinGeneratePathIndices_test.circom` | 54 / 52 / 155 | 54 / 52 / 155 |
| `applications/maci/src/quinSelector_test.circom` | 52 / 57 / 137 | 52 / 57 / 137 |
| `applications/maci/src/quinTreeCheckRoot_test.circom` | 42,285 / 42,411 / 123,196 | failure |
| `applications/maci/src/quinTreeInclusionProof_test.circom` | 5,386 / 5,358 / 15,236 | timeout |
| `applications/maci/src/quinTreeLeafExists_test.circom` | failure | timeout |
| `applications/maci/src/resultCommitmentVerifier_test.circom` | 17,968 / 18,021 / 52,078 | failure |
| `applications/maci/src/splicer_test.circom` | 425 / 417 / 1,092 | 425 / 417 / 1,092 |
| `applications/maci/src/updateStateTree_test.circom` | 72,654 / 72,615 / 225,159 | failure |
| `applications/maci/src/verifySignature_test.circom` | 25,545 / 25,553 / 78,729 | failure |
| `applications/onlycarry/src/main.circom` | 2 / 5 / 6 | 2 / 5 / 6 |
| `applications/semaphore/src/semaphore.circom` | 17,689 / 17,714 / 49,023 | failure |
| `applications/zk-SQL/src/delete.circom` | 6,518 / 6,604 / 16,352 | timeout |
| `applications/zk-SQL/src/insert.circom` | 2,158 / 2,219 / 5,675 | timeout |
| `applications/zk-SQL/src/select.circom` | failure | failure |
| `applications/zk-SQL/src/update.circom` | 7,206 / 7,302 / 18,055 | timeout |
| `libs/circomlib-matrix/test/circuits/matAdd_test.circom` | 6 / 19 / 18 | 6 / 19 / 18 |
| `libs/circomlib-matrix/test/circuits/matElemMul_test.circom` | 6 / 19 / 18 | 6 / 19 / 18 |
| `libs/circomlib-matrix/test/circuits/matElemPow_test.circom` | 48 / 55 / 120 | 48 / 55 / 120 |
| `libs/circomlib-matrix/test/circuits/matMul_test.circom` | 68 / 81 / 156 | 68 / 81 / 156 |
| `libs/circomlib-matrix/test/circuits/matPow_test.circom` | 522 / 532 / 1,173 | 522 / 532 / 1,173 |
| `libs/circomlib-matrix/test/circuits/matScalarAdd_test.circom` | 6 / 14 / 18 | 6 / 14 / 18 |
| `libs/circomlib-matrix/test/circuits/matScalarMul_test.circom` | 6 / 14 / 18 | 6 / 14 / 18 |
| `libs/circomlib-matrix/test/circuits/matScalarSub_test.circom` | 6 / 14 / 18 | 6 / 14 / 18 |
| `libs/circomlib-matrix/test/circuits/matSub_test.circom` | 6 / 19 / 18 | 6 / 19 / 18 |
| `libs/circomlib-matrix/test/circuits/outer_test.circom` | 6 / 12 / 18 | 6 / 12 / 18 |
| `libs/circomlib-matrix/test/circuits/trace_test.circom` | 8 / 18 / 18 | 8 / 18 / 18 |
| `libs/circomlib-matrix/test/circuits/tranpose_test.circom` | 6 / 13 / 12 | 6 / 13 / 12 |
| `libs/circomlib-ml/test/circuits/AveragePooling2D_stride_test.circom` | 1,308 / 1,609 / 3,000 | timeout |
| `libs/circomlib-ml/test/circuits/AveragePooling2D_test.circom` | 207 / 283 / 450 | 207 / 283 / 450 |
| `libs/circomlib-ml/test/circuits/BatchNormalization_test.circom` | 75 / 157 / 300 | 75 / 157 / 300 |
| `libs/circomlib-ml/test/circuits/Conv1D_test.circom` | 852 / 939 / 1,992 | 852 / 939 / 1,992 |
| `libs/circomlib-ml/test/circuits/Conv2D_stride_test.circom` | 4,518 / 4,917 / 10,764 | timeout |
| `libs/circomlib-ml/test/circuits/Conv2D_test.circom` | 2,628 / 2,760 / 6,228 | timeout |
| `libs/circomlib-ml/test/circuits/Dense_test.circom` | 48 / 60 / 108 | 48 / 60 / 108 |
| `libs/circomlib-ml/test/circuits/Flatten2D_test.circom` | 75 / 151 / 150 | 75 / 151 / 150 |
| `libs/circomlib-ml/test/circuits/GlobalAveragePooling2D_test.circom` | 234 / 310 / 540 | 234 / 310 / 540 |
| `libs/circomlib-ml/test/circuits/GlobalMaxPooling2D_test.circom` | 20,193 / 20,203 / 78,798 | failure |
| `libs/circomlib-ml/test/circuits/IsNegative_test.circom` | 1,032 / 1,032 / 3,342 | failure |
| `libs/circomlib-ml/test/circuits/IsPositive_test.circom` | 1,032 / 1,032 / 3,343 | failure |
| `libs/circomlib-ml/test/circuits/MaxPooling2D_stride_test.circom` | 29,214 / 29,488 / 113,832 | failure |
| `libs/circomlib-ml/test/circuits/MaxPooling2D_test.circom` | 12,984 / 13,048 / 50,592 | failure |
| `libs/circomlib-ml/test/circuits/Max_test.circom` | 1,077 / 1,081 / 4,206 | failure |
| `libs/circomlib-ml/test/circuits/ReLU_test.circom` | 3,108 / 3,106 / 10,056 | failure |
| `libs/circomlib-ml/test/circuits/SumPooling2D_stride_test.circom` | 270 / 571 / 621 | 270 / 571 / 621 |
| `libs/circomlib-ml/test/circuits/SumPooling2D_test.circom` | 120 / 196 / 276 | 120 / 196 / 276 |
| `libs/circomlib-ml/test/circuits/decryptMultiple_test.circom` | 367,000 / 368,003 / 1,643,999 | failure |
| `libs/circomlib-ml/test/circuits/decrypt_test.circom` | 367 / 371 / 1,643 | 367 / 371 / 1,643 |
| `libs/circomlib-ml/test/circuits/ecdh_test.circom` | 8,130 / 8,133 / 23,385 | failure |
| `libs/circomlib-ml/test/circuits/encryptDecrypt_test.circom` | 9,247 / 9,250 / 28,346 | failure |
| `libs/circomlib-ml/test/circuits/encrypt_test.circom` | 739 / 742 / 3,296 | timeout |
| `libs/circomlib-ml/test/circuits/model1_test.circom` | 2,152 / 2,160 / 6,877 | failure |
| `libs/circomlib-ml/test/circuits/publicKey_test.circom` | 10,114 / 10,115 / 34,163 | failure |
| `libs/circomlib/circuits/sha256/main.circom` | failure | failure |
| `libs/zksolid-libs/aes-circom-0784f74/test/circuits/aes_256_ctr_test.circom` | failure | failure |
| `libs/zksolid-libs/aes-circom-0784f74/test/circuits/aes_256_encrypt_test.circom` | failure | failure |
| `libs/zksolid-libs/aes-circom-0784f74/test/circuits/aes_256_key_expansion_test.circom` | failure | failure |
| `libs/zksolid-libs/aes-circom-0784f74/test/circuits/gfmul_int_test.circom` | 153,860 / 154,115 / 456,460 | failure |
| `libs/zksolid-libs/aes-circom-0784f74/test/circuits/mul_test.circom` | 24,704 / 24,833 / 73,793 | failure |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigadd_15.circom` | 54 / 60 / 158 | 54 / 60 / 158 |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigadd_23.circom` | 35 / 39 / 104 | 35 / 39 / 104 |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_biglessthan_23.circom` | failure | failure |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigmod_22.circom` | failure | failure |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigmod_32.circom` | failure | failure |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigmult_21.circom` | failure | failure |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigmult_22.circom` | failure | failure |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigmult_23.circom` | failure | failure |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigsub_15.circom` | 73 / 79 / 198 | 73 / 79 / 198 |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigsub_23.circom` | 46 / 50 / 128 | 46 / 50 / 128 |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_bigsubmodp_32.circom` | 70 / 73 / 200 | 70 / 73 / 200 |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_secp256k1_add.circom` | failure | failure |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_secp256k1_double.circom` | failure | failure |
| `libs/zksolid-libs/circom-ecdsa/test/circuits/test_secp256k1_poc.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/scripts/addfp2/addfp2.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/scripts/fp12multiply/fp12multiply.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/scripts/linefunctionequal/linefunctionequal.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/scripts/linefunctionequal/linefunctionequal_35_11.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_bls12-381_add.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_bls12-381_double.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_fp12_add_22.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_fp12_compression_32.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_fp12_cyclotomicExp_32.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_fp12_cyclotomicSquare_32.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_fp12_invert_42.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_fp12_multiply_32.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_fp2_add_22.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_fp2_invert_42.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_fp2_multiply_42.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_linefunc_equal_32.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_linefunc_unequal_32.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_multiply_linefunc_unequal_32.circom` | failure | failure |
| `libs/zksolid-libs/circom-pairing/test/circuits/test_secp256k1_add.circom` | failure | failure |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/matAdd_test.circom` | 6 / 19 / 18 | 6 / 19 / 18 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/matElemMul_test.circom` | 6 / 19 / 18 | 6 / 19 / 18 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/matElemPow_test.circom` | 48 / 55 / 120 | 48 / 55 / 120 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/matMul_test.circom` | 68 / 81 / 156 | 68 / 81 / 156 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/matPow_test.circom` | 522 / 532 / 1,173 | 522 / 532 / 1,173 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/matScalarAdd_test.circom` | 6 / 14 / 18 | 6 / 14 / 18 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/matScalarMul_test.circom` | 6 / 14 / 18 | 6 / 14 / 18 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/matScalarSub_test.circom` | 6 / 14 / 18 | 6 / 14 / 18 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/matSub_test.circom` | 6 / 19 / 18 | 6 / 19 / 18 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/outer_test.circom` | 6 / 12 / 18 | 6 / 12 / 18 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/trace_test.circom` | 8 / 18 / 18 | 8 / 18 / 18 |
| `libs/zksolid-libs/circomlib-matrix/test/circuits/tranpose_test.circom` | 6 / 13 / 12 | 6 / 13 / 12 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/AveragePooling2D_stride_test.circom` | 1,308 / 1,609 / 3,000 | timeout |
| `libs/zksolid-libs/circomlib-ml/test/circuits/AveragePooling2D_test.circom` | 207 / 283 / 450 | 207 / 283 / 450 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/BatchNormalization_test.circom` | 75 / 157 / 300 | 75 / 157 / 300 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/Conv1D_test.circom` | 852 / 939 / 1,992 | 852 / 939 / 1,992 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/Conv2D_stride_test.circom` | 4,518 / 4,917 / 10,764 | timeout |
| `libs/zksolid-libs/circomlib-ml/test/circuits/Conv2D_test.circom` | 2,628 / 2,760 / 6,228 | timeout |
| `libs/zksolid-libs/circomlib-ml/test/circuits/Dense_test.circom` | 48 / 60 / 108 | 48 / 60 / 108 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/Flatten2D_test.circom` | 75 / 151 / 150 | 75 / 151 / 150 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/GlobalAveragePooling2D_test.circom` | 234 / 310 / 540 | 234 / 310 / 540 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/GlobalMaxPooling2D_test.circom` | 20,193 / 20,203 / 78,798 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/IsNegative_test.circom` | 1,032 / 1,032 / 3,342 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/IsPositive_test.circom` | 1,032 / 1,032 / 3,343 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/MaxPooling2D_stride_test.circom` | 29,214 / 29,488 / 113,832 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/MaxPooling2D_test.circom` | 12,984 / 13,048 / 50,592 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/Max_test.circom` | 1,077 / 1,081 / 4,206 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/ReLU_test.circom` | 3,108 / 3,106 / 10,056 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/SumPooling2D_stride_test.circom` | 270 / 571 / 621 | 270 / 571 / 621 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/SumPooling2D_test.circom` | 120 / 196 / 276 | 120 / 196 / 276 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/decryptMultiple_test.circom` | 367,000 / 368,003 / 1,643,999 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/decrypt_test.circom` | 367 / 371 / 1,643 | 367 / 371 / 1,643 |
| `libs/zksolid-libs/circomlib-ml/test/circuits/ecdh_test.circom` | 8,130 / 8,133 / 23,385 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/encryptDecrypt_test.circom` | 9,247 / 9,250 / 28,346 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/encrypt_test.circom` | 739 / 742 / 3,296 | timeout |
| `libs/zksolid-libs/circomlib-ml/test/circuits/model1_test.circom` | 2,152 / 2,160 / 6,877 | failure |
| `libs/zksolid-libs/circomlib-ml/test/circuits/publicKey_test.circom` | 10,114 / 10,115 / 34,163 | failure |
| `libs/zksolid-libs/circomlib/circuits/sha256/main.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/aliascheck_test.circom` | failure | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/babyadd_tester.circom` | 6 / 11 / 25 | 6 / 11 / 25 |
| `libs/zksolid-libs/circomlib/test/circuits/babycheck_test.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/babypbk_test.circom` | 10,114 / 10,115 / 34,163 | failure |
| `libs/zksolid-libs/circomlib/test/circuits/binsub_test.circom` | 104 / 104 / 350 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/constants_test.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/eddsa_test.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/eddsamimc_test.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/eddsaposeidon_test.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/edwards2montgomery.circom` | 2 / 5 / 8 | 2 / 5 / 8 |
| `libs/zksolid-libs/circomlib/test/circuits/escalarmul_min_test.circom` | 6,150 / 6,407 / 25,483 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/escalarmul_test.circom` | 6,402 / 6,403 / 26,489 | failure |
| `libs/zksolid-libs/circomlib/test/circuits/escalarmul_test_min.circom` | 6,150 / 6,407 / 25,483 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/escalarmulany_test.circom` | 8,131 / 8,134 / 23,387 | failure |
| `libs/zksolid-libs/circomlib/test/circuits/escalarmulfix_test.circom` | 10,114 / 10,115 / 34,163 | failure |
| `libs/zksolid-libs/circomlib/test/circuits/escalarmulw4table.circom` | 32 / 33 / 63 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/escalarmulw4table_test.circom` | 32 / 34 / 63 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/escalarmulw4table_test3.circom` | 32 / 34 / 63 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/greatereqthan.circom` | 39 / 41 / 147 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/greaterthan.circom` | 39 / 41 / 146 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/isequal.circom` | 4 / 7 / 11 | 4 / 7 / 11 |
| `libs/zksolid-libs/circomlib/test/circuits/iszero.circom` | 2 / 4 / 6 | 2 / 4 / 6 |
| `libs/zksolid-libs/circomlib/test/circuits/lesseqthan.circom` | 39 / 41 / 147 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/lessthan.circom` | 36 / 38 / 140 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/mimc_sponge_hash_test.circom` | 3,535 / 3,539 / 15,846 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/mimc_sponge_test.circom` | 880 / 884 / 3,954 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/mimc_test.circom` | 364 / 367 / 1,636 | 364 / 367 / 1,636 |
| `libs/zksolid-libs/circomlib/test/circuits/montgomery2edwards.circom` | 2 / 5 / 8 | 2 / 5 / 8 |
| `libs/zksolid-libs/circomlib/test/circuits/montgomeryadd.circom` | 3 / 8 / 16 | 3 / 8 / 16 |
| `libs/zksolid-libs/circomlib/test/circuits/montgomerydouble.circom` | 4 / 7 / 18 | 4 / 7 / 18 |
| `libs/zksolid-libs/circomlib/test/circuits/mux1_1.circom` | 14 / 15 / 32 | 14 / 15 / 32 |
| `libs/zksolid-libs/circomlib/test/circuits/mux2_1.circom` | 28 / 29 / 71 | 28 / 29 / 71 |
| `libs/zksolid-libs/circomlib/test/circuits/mux3_1.circom` | 47 / 48 / 133 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/mux4_1.circom` | 85 / 86 / 276 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/pedersen2_test.circom` | 8,127 / 8,128 / 27,541 | failure |
| `libs/zksolid-libs/circomlib/test/circuits/pedersen_test.circom` | 13,108 / 13,109 / 53,165 | failure |
| `libs/zksolid-libs/circomlib/test/circuits/pointbits_loopback.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/poseidon3_test.circom` | 765 / 768 / 2,125 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/poseidon6_test.circom` | 1,347 / 1,353 / 3,940 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/poseidonex_test.circom` | 3,961 / 3,979 / 13,090 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/sha256_2_test.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/sha256_test448.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/sha256_test512.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/sign_test.circom` | 521 / 775 / 1,813 | timeout |
| `libs/zksolid-libs/circomlib/test/circuits/smtprocessor10_test.circom` | 20,465 / 20,474 / 57,478 | failure |
| `libs/zksolid-libs/circomlib/test/circuits/smtverifier10_test.circom` | failure | failure |
| `libs/zksolid-libs/circomlib/test/circuits/sum_test.circom` | 200 / 200 / 685 | timeout |
| `libs/zksolid-libs/telepathy/circuits/circuits/sha256/main.circom` | failure | failure |

</details>

<details>
<summary>Noir (125 attempted artifacts)</summary>

| Circuit or entry point | Baseline | Egglog |
| --- | --- | --- |
| `aztec-packages/parity-base` | failure | failure |
| `mastermind` | failure | failure |
| `noir_base64_decode_610` | failure | failure |
| `noir_base64_decode_610_no_pad` | failure | failure |
| `noir_base64_decode_610_var_no_pad` | failure | failure |
| `noir_base64_encode_610` | failure | failure |
| `noir_base64_encode_610_no_pad` | failure | failure |
| `noir_base64_encode_610_url_safe` | failure | failure |
| `noir_base64_encode_610_url_safe_var` | failure | failure |
| `noir_base64_encode_610_var` | failure | failure |
| `noir_base64_encode_610_var_no_pad` | failure | failure |
| `noir_bigcurve_bn254_add` | failure | failure |
| `noir_bigcurve_bn254_eq` | failure | failure |
| `noir_bigcurve_bn254_evaluate_linear_expression` | failure | failure |
| `noir_bigcurve_bn254_hash_to_curve` | failure | failure |
| `noir_bigcurve_bn254_mul` | failure | failure |
| `noir_bigcurve_bn254_neg` | failure | failure |
| `noir_bigcurve_bn254_sub` | failure | failure |
| `noir_bigcurve_bn254_validate_on_curve` | failure | failure |
| `noir_bignum_bn254_fq_add` | failure | failure |
| `noir_bignum_bn254_fq_batch_invert_10` | failure | failure |
| `noir_bignum_bn254_fq_derive_from_seed` | failure | failure |
| `noir_bignum_bn254_fq_div` | failure | failure |
| `noir_bignum_bn254_fq_eq` | failure | failure |
| `noir_bignum_bn254_fq_from_be_bytes` | failure | failure |
| `noir_bignum_bn254_fq_from_field` | failure | failure |
| `noir_bignum_bn254_fq_mul` | failure | failure |
| `noir_bignum_bn254_fq_sub` | failure | failure |
| `noir_bignum_bn254_fq_to_be_bytes` | failure | failure |
| `noir_bignum_u2048_mul` | failure | failure |
| `noir_bignum_u256_cmp` | failure | failure |
| `noir_bignum_u256_evaluate_quadratic_expression_3` | failure | failure |
| `noir_bignum_u256_udiv` | failure | failure |
| `noir_bignum_u256_udiv_mod` | failure | failure |
| `noir_bignum_u256_validate_in_range` | failure | failure |
| `noir_eddsa_poseidon` | failure | failure |
| `noir_json_parser_get_array_length` | 2 / 3 / 3 | 2 / 3 / 3 |
| `noir_json_parser_get_nested_object_number` | 2 / 3 / 3 | 2 / 3 / 3 |
| `noir_json_parser_get_number` | 2 / 3 / 3 | 2 / 3 / 3 |
| `noir_json_parser_get_string` | 6 / 7 / 11 | 6 / 7 / 11 |
| `noir_keccak256_1` | failure | failure |
| `noir_keccak256_100` | failure | failure |
| `noir_keccak256_135` | failure | failure |
| `noir_keccak256_256` | failure | failure |
| `noir_mimc_bn254_1` | 364 / 366 / 1,183 | timeout |
| `noir_mimc_bn254_10` | 3,671 / 3,682 / 13,601 | timeout |
| `noir_mimc_bn254_100` | 37,056 / 37,157 / 139,927 | failure |
| `noir_poseidon2_hash_1` | 771 / 773 / 22,310 | timeout |
| `noir_poseidon2_hash_10` | 3,081 / 3,092 / 89,349 | timeout |
| `noir_poseidon2_hash_2` | 771 / 774 / 22,336 | timeout |
| `noir_poseidon2_hash_20` | 5,395 / 5,416 / 156,372 | timeout |
| `noir_poseidon2_hash_4` | 1,539 / 1,544 / 44,669 | timeout |
| `noir_poseidon2_hash_8` | 2,311 / 2,320 / 67,012 | timeout |
| `noir_poseidon_hash_1` | 336 / 338 / 1,378 | timeout |
| `noir_poseidon_hash_2` | 320 / 323 / 2,943 | timeout |
| `noir_poseidon_hash_4` | 396 / 401 / 3,705 | timeout |
| `noir_poseidon_hash_8` | 536 / 545 / 5,214 | timeout |
| `noir_poseidon_sponge_1` | 383 / 385 / 3,650 | timeout |
| `noir_poseidon_sponge_16` | 1,596 / 1,613 / 14,907 | timeout |
| `noir_poseidon_sponge_32` | 3,196 / 3,229 / 29,843 | failure |
| `noir_poseidon_sponge_4` | 396 / 401 / 3,705 | timeout |
| `noir_poseidon_sponge_8` | 796 / 805 / 7,439 | timeout |
| `noir_sha256_1` | failure | failure |
| `noir_sha256_200` | failure | failure |
| `noir_sha256_511` | failure | failure |
| `noir_sha256_512` | failure | failure |
| `noir_string_search_match_1024_128` | failure | failure |
| `noir_string_search_match_128_32` | failure | failure |
| `noir_string_search_match_32_32` | failure | failure |
| `noir_string_search_match_512_64` | failure | failure |
| `payy/burn` | failure | failure |
| `payy/migrate` | 1,087 / 1,089 / 25,180 | timeout |
| `payy/mint` | failure | failure |
| `payy/points` | 31,595 / 31,628 / 915,652 | failure |
| `payy/signature` | 1,541 / 1,544 / 44,644 | timeout |
| `payy/transfer_claim` | failure | failure |
| `payy/transfer_send` | failure | failure |
| `payy/utxo` | failure | failure |
| `sparq_IEEE754_f128_div` | failure | failure |
| `sparq_IEEE754_f128_from_u128` | failure | failure |
| `sparq_IEEE754_f128_mul` | failure | failure |
| `sparq_IEEE754_f16_add` | failure | failure |
| `sparq_IEEE754_f16_compare` | failure | failure |
| `sparq_IEEE754_f16_mul` | failure | failure |
| `sparq_IEEE754_f32_div` | failure | failure |
| `sparq_IEEE754_f32_round_ties_even` | failure | failure |
| `sparq_IEEE754_f64_sqrt` | failure | failure |
| `sparq_IEEE754_f64_to_i64` | failure | failure |
| `sparq_XPath_date_add_duration` | failure | failure |
| `sparq_XPath_hash_sha256_64` | failure | failure |
| `sparq_XPath_numeric_int_ops` | failure | failure |
| `sparq_XPath_regex_replace_literal` | 32 / 33 / 62 | 32 / 33 / 62 |
| `sparq_XPath_sequence_sort_32` | failure | failure |
| `sparq_XPath_string_contains_64_8` | 1 / 2 / 2 | 1 / 2 / 2 |
| `sparq_XPath_string_tokenize_64` | 1 / 2 / 2 | 1 / 2 / 2 |
| `stellar_confidential_token/circuit_register` | failure | failure |
| `stellar_confidential_token/circuit_revoke_spender` | failure | failure |
| `stellar_confidential_token/circuit_set_spender` | failure | failure |
| `stellar_confidential_token/circuit_spender_transfer` | failure | failure |
| `stellar_confidential_token/circuit_transfer` | failure | failure |
| `stellar_confidential_token/circuit_withdraw` | failure | failure |
| `stellar_confidential_token/gadget_assert_on_curve` | 4 / 6 / 11 | 4 / 6 / 11 |
| `stellar_confidential_token/gadget_commit` | failure | failure |
| `stellar_confidential_token/gadget_ecdh` | failure | failure |
| `stellar_confidential_token/gadget_encrypt_amount` | 772 / 776 / 22,339 | timeout |
| `stellar_confidential_token/gadget_poseidon_with_domain` | 771 / 775 / 22,336 | timeout |
| `stellar_confidential_token/gadget_sponge_squeeze_2` | 772 / 776 / 22,338 | timeout |
| `stellar_confidential_token/gadget_vk_from_sk` | 772 / 775 / 22,338 | timeout |
| `zerosats_ciphera/escrow` | failure | failure |
| `zerosats_ciphera/migrate` | 1,087 / 1,089 / 25,180 | timeout |
| `zerosats_ciphera/signature` | 1,541 / 1,544 / 44,644 | timeout |
| `zerosats_ciphera/signature32` | failure | failure |
| `zerosats_ciphera/signature32sha` | failure | failure |
| `zerosats_ciphera/timelock` | failure | failure |
| `zerosats_ciphera/utxo` | failure | failure |
| `zkpassport_date_add_days` | failure | failure |
| `zkpassport_date_add_months` | failure | failure |
| `zkpassport_date_duration_in_days` | failure | failure |
| `zkpassport_date_from_bytes_long_year` | failure | failure |
| `zkpassport_date_from_bytes_short_year` | failure | failure |
| `zkpassport_date_from_timestamp` | failure | failure |
| `zkpassport_date_gt` | failure | failure |
| `zkpassport_date_sub_days` | failure | failure |
| `zkpassport_date_to_bytes` | failure | failure |
| `zkpassport_date_to_timestamp` | failure | failure |

</details>
