# Implementation plan: chains of recurrences for LLZK → R1CS

Implementation status: the application now provides `--zk-cor-condense` and an
optimizer driver. Static additive/subtractive scalar recurrences, triangular
dependencies, invariant scaling, and multiplicative updates by an invariant
factor (using exponentiation by squaring) are implemented in
`src/Transforms/CondenseLoops.cpp`; see `README.md`,
`examples/cor_triangular.llzk`, and `cmake --build build --target check-cor`.
The sections below retain the broader design and later milestones; integer-IV
expressions in field arithmetic and partial recurrence handling remain future
work. The full 91-round MiMC7 benchmark in `examples/cor_mimc7.llzk` now measures
547 → 365 rows, 550 → 368 columns (including one), and 2,908 → 1,638 nonzeros.
Run `python3 scripts/benchmark_mimc7.py build/llzk_mlir_app` to reproduce counts,
compare against a manually optimized chain, and validate all rows. Both versions
include the stale-SSA-cache lifetime fix in LLZK degree lowering. This gain is
from optimizing loop-written seventh powers, not collapsing cipher rounds;
already optimized chains match the CoR cost. See `README.md` for details.

Implement an MLIR analysis and transformation that replaces eligible bounded loops with exact expressions for their final values. Use additive chains of recurrences (CoRs) to represent polynomial evolution over the iteration number, then feed the resulting LLZK arithmetic into the existing degree lowering and R1CS backend.

The first milestone should support **compile-time trip counts, scalar field values, and loops whose observable behavior consists only of their returned values**. Bounded loops with runtime trip counts and loops that emit constraints need additional treatment described below.

This document proposes an implementation; it does not add compiler code.

## 1. Integration with this repository

The application currently registers LLZK dialects and passes in `src/main.cpp`. The vendored LLZK already provides the backend needed here:

- `lib/llzk-lib/lib/Transforms/LLZKTransformationPassPipelines.cpp`: `buildConstraintFlatteningPipeline` specializes templates, exposes child members, and invokes constraint flattening.
- `lib/llzk-lib/lib/Dialect/Polymorphic/Transforms/ConstraintFlatteningPass.cpp`: `forLoop` expands static loops iteration by iteration, including their carried SSA values. It currently requires signed static bounds and a positive step.
- `lib/llzk-lib/backends/r1cs/lib/r1cs/Transforms/TransformationPassPipelines.cpp`: `buildConstraintFlatteningR1CSLoweringPipeline` runs flattening, degree lowering to two, R1CS conversion, and CSE.
- `lib/llzk-lib/doc/doxygen/10_r1cs_backend.md`: documents layout, auxiliary signals, and paired witness assignments.

Use application-owned passes initially, with proposed paths:

```text
include/zkcompiler/Analysis/ChainOfRecurrences.h
src/Analysis/ChainOfRecurrences.cpp
include/zkcompiler/Transforms/Passes.h
src/Transforms/CondenseLoops.cpp
tests/CoR/
```

Extend the application with an MLIR optimizer driver and an opt-in pipeline named, for example, `zk-cor-r1cs`. Add the analysis and transformation sources to the root CMake project. Reuse LLZK's parsing, verification, specialization, flattening, degree lowering, and R1CS conversion infrastructure.

The proposed pipeline is:

```text
parse and verify
  → canonicalize
  → template monomorphization
  → expose child members
  → conservative while-to-for normalization and canonicalization
  → CoR analysis and loop condensation
  → constraint flattening of remaining loops and calls
  → polynomial degree lowering to degree ≤ 2
  → R1CS lowering, including auxiliary witness assignments
  → CSE and binary export
```

Construct this sequence explicitly in the application: calling the existing complete R1CS pipeline first would expand the loops before the new pass sees them. Check prerequisites for the while normalization pass and use it only when its field, cast, and bound conditions hold. Unrecognized `scf.while` loops follow the existing path.

Some static facts become available only inside flattening, through call arguments or storage paths. Initially optimize loops with bounds and invariant operands already visible in SSA. Later add a small hook to the flattener that invokes the same summarization library with resolved scalar bindings before its iteration loop. Avoid implementing a second recurrence engine there.

## 2. Mathematical representation

For loop-local iteration number `t`, represent a polynomial sequence as

\[
v(t)=\{c_0,+,c_1,+,\ldots,+,c_d\}_L
    =\sum_{k=0}^{d}c_k\binom{t}{k}.
\]

Here `L` identifies the loop, each coefficient is invariant with respect to `L`, and `c_k` is the kth forward difference at zero. Coefficients may contain field inputs and invariant expression DAGs; they need not be constants. LLVM's [SCEVAddRecExpr documentation](https://llvm.org/doxygen/classllvm_1_1SCEVAddRecExpr.html) describes the same polynomial recurrence representation and binomial evaluation. Implement this over MLIR values and LLZK field semantics rather than trying to run LLVM IR ScalarEvolution on LLZK.

Examples:

| Sequence at iteration entry | CoR |
| --- | --- |
| Constant `x` | `{x}` |
| Induction variable `LB + t·S` | `{LB,+,S}` |
| `a(t+1) = a(t) + x` | `{a0,+,x}` |
| `a(t+1) = a(t) + LB + t·S` | `{a0,+,LB,+,S}` |

If `a(t+1) = a(t) + q(t)` and `q` has coefficients `[q0,…,qd]`, then `a` has coefficients `[a0,q0,…,qd]`. This discrete integration rule is the central operation.

For positive-step, signed loops, compute the exact trip count in host arbitrary-precision integer arithmetic:

\[
T=\max\left(0,\left\lceil\frac{UB-LB}{S}\right\rceil\right).
\]

Replace each loop result with `v(T)`. Uses in the body refer to `v(t)`; updates refer to `v(t+1)`. Preserve simultaneous `scf.yield` semantics when several values are carried. These conventions agree with [MLIR's SCF semantics](https://mlir.llvm.org/docs/Dialects/SCFDialect/#scffor-scfforop); validate overflow behavior against the pinned MLIR revision in this repository.

Compute `binomial(T,k)` exactly over integers, then embed that integer as a field constant. Do not emit field division by `k!`: it may be zero in small characteristic. Exact integer binomial coefficients remain usable even when `T ≥ p`.

## 3. Eligibility and semantic checks

For the MVP, accept a loop only when:

1. Bounds and positive step are statically known and their index/integer behavior is established. Start with the signed loop subset already accepted by flattening.
2. Carried results are scalar `!felt.type` values in a consistent field; control arithmetic remains separate from field arithmetic.
3. Body arithmetic uses explicitly supported operations: constants, `felt.add`, `felt.sub`, and multiplication by a loop-invariant expression. Fold constant branches first.
4. Every live result has a derived recurrence within configured resource limits.
5. The loop has no observable effects beyond its SSA results: no emitted equality, assertion, storage write, allocation with escaping identity, or unknown call.

Allow invariant values defined before the loop, including previously established field signal reads. Initially reject reads inside the loop; later hoist them only after proving stable storage, alias behavior, and infallible access. Never infer an invariant from an unconstrained private storage value by assigning it witness semantics.

An operation with no memory writes can still fail or impose a constraint. Use an explicit supported-operation policy and LLZK semantics alongside MLIR interfaces. Preserve potentially failing casts and assertions even when their SSA results are unused.

Do not replace field arithmetic with integer arithmetic or assume that field comparisons behave like integer comparisons. Model index-to-field conversions only when their precise cast semantics and representability preconditions are established; otherwise skip the loop.

The soundness obligation for this first transformation is exact equality of all returned values for every allowed input, with all effects and failure conditions preserved. Witness generation alone is not evidence that a constraint transformation is sound.

## 4. Analysis implementation

Define an immutable recurrence object with loop identity, field/type, invariant coefficient DAGs, recurrence degree, and failure reason. Memoize expressions by SSA value and loop identity. Track recurrence degree in `t` separately from algebraic degree in witness variables.

Implement these operations first:

- `invariant(v)`: produce `[v]` only after checking dominance and invariance.
- `add/sub`: combine coefficient vectors, padding with zero.
- `scale`: multiply each coefficient by an invariant expression.
- `integrate(initial, delta)`: prepend the initial value to the delta coefficients.
- `evaluate(T)`: build the weighted coefficient sum with exact integer binomials.

For carried values, derive an explicit transition expression for each yield. Canonicalize it to `next = current + delta` where possible, including `next = current - q`. Verify that `delta` no longer depends on that same carried value. Build dependencies on the other carried values and solve acyclic dependencies in topological order. This admits triangular systems such as `b' = b + x; a' = a + b`, using the old `b` in the second update. Reject remaining cycles, such as Fibonacci transitions, in the MVP.

Treat unsupported expressions as `Unknown`; propagate that result conservatively. Do not infer a polynomial by sampling several iterations: a sequence may match initially and diverge later. Every accepted recurrence must follow from supported algebraic rules applied to the actual transition.

Add limits for recurrence degree, invariant DAG size, coefficient bit size, and analysis work. Cache results within one pass run, invalidate them after rewrites, and report a useful skip reason in optimization remarks.

## 5. Rewrite and R1CS lowering

Analyze a complete candidate and build a rewrite recipe before mutating IR. Emit shared coefficient expressions and the evaluated results at the original loop location, replace uses, and erase the loop only after its effects and all live results pass eligibility checks. Handle `T=0` by returning initial values without evaluating body-only expressions.

Emit ordinary LLZK arithmetic rather than introducing a new dialect in the MVP. Canonicalize and CSE the result, then use existing degree lowering. A summary can have low recurrence degree and high witness degree, so both analyses matter.

For example, this LLZK fragment:

```mlir
%r = scf.for %i = %zero to %bound step %one
    iter_args(%a = %a0) -> (!felt.type) {
  %next = felt.add %a, %x : !felt.type, !felt.type
  scf.yield %next : !felt.type
}
constrain.eq %out, %r : !felt.type, !felt.type
```

with static trip count `T` becomes `out = a0 + T*x`. It can be represented as one R1CS row `(a0 + T*x - out) * 1 = 0`, with no intermediate accumulator wires introduced by this expression.

For `a' = a + x*y`, the result is `a0 + T*x*y`; preserve the multiplication relation when lowering. If degree lowering introduces auxiliaries, use LLZK's mechanism that adds both their equations and their assignments in `@compute`. Generate the witness LLZK snapshot and layout mapping after those additions.

Existing compute loops may remain as long as they populate retained signals correctly; optimizing their execution is a separate application of the same proven summary. The `@constrain` function defines the relation to preserve. Optimizing only `@compute` cannot reduce or justify dropping constraints.

## 6. Loops that emit constraints or expose intermediate states

An endpoint summary does not generally replace all constraints emitted inside a loop. For example, if each step constrains a stored signal `s[i+1] = s[i] + x`, deleting those equations and constraining only the endpoint leaves the stored intermediate signals free. Likewise, replacing many equalities with their sum permits cancellation.

In the MVP, leave such loops to existing flattening. Do not remove intermediate signal members or renumber their public interface as part of condensation.

A later extension can substitute a proven CoR into retained per-iteration checks while preserving every observable assertion. This may reduce arithmetic work but still emits a number of rows proportional to the independent checks. Removing existential intermediate signals requires a separate relation-preserving elimination analysis covering every use, visibility, layout, and witness assignment; mark this as a separate feature.

General hash rounds, arbitrary array reductions, and nonlinear state transitions such as `a' = a*a + x` should fall back. Standard explicit R1CS cannot express an arbitrary loop merely by storing a compact recurrence description.

## 7. Profitability and measurements

Compare the summary against the optimized baseline pipeline, not the raw unrolled operation count. LLZK can already combine linear arithmetic into linear combinations, so an additive loop may save substantial compilation work while producing the same final R1CS row count.

Estimate or measure rows, auxiliary wires, nonlinear multiplications, and total nonzero matrix coefficients. Also record compile time, peak memory, and witness generation time. Apply condensation when it improves compilation or circuit cost without unacceptable growth in another dimension. Keep a flag to disable it for comparison.

Start with static additive and triangular recurrences. Later candidates include polynomial products with a proven CoR multiplication rule, nested loops summarized from the inside out, and `a' = c*a + b` for compile-time constant `c`. For the latter, compute the static affine transition power by composition, avoiding a geometric-series division that fails at `c=1`.

## 8. Runtime trip counts: later milestone

A runtime bound, including a public input, is a circuit variable rather than a compile-time constant. The same R1CS shape must cover every permitted value. Do not specialize it using witness data.

After static loops work, support a narrowly defined range-constrained runtime count `0 ≤ n ≤ Nmax`, initially with a small polynomial degree `d < p`. Relate its integer encoding to the field value, enforce the range and exact trip-count semantics, and lower the binomial polynomials with valid constant inverses. Include these checks and multiplications in the cost model. Guarded general loops still need a fixed-size bounded encoding; this is additional backend work beyond the MVP.

## 9. Validation and completion criteria

Use three layers of tests:

1. Algebra unit tests for integration, addition, scaling, binomial evaluation, zero iterations, and triangular updates. Compare derived results against direct execution for randomized small cases and several primes, including characteristic two and counts at or above the characteristic.
2. MLIR transformation tests for accepted loops, nonzero lower bounds, nonunit steps, multi-result yields, invariant witness expressions, nested scopes, and resource limits. Negative tests must retain loops containing constraints, assertions, problematic casts, storage effects, unknown calls, unsupported cycles, and varying array reads. Use LLZK's existing FileCheck generation guidance when adding tests under its tree.
3. End-to-end tests through both baseline and optimized R1CS pipelines. Generate witnesses and evaluate every R1CS row. For small circuits, enumerate inputs and small-field assignments or use a solver to compare the accepted projected relations, including both directions. Perturb outputs and auxiliary witnesses to catch lost equations. Test cases with observable intermediate signals must retain their checks.

Benchmark increasing trip counts with fixed recurrence degree. For eligible loops, verify that emitted summary size is independent of trip count except for constant bit size, and that the condensation pass does not enumerate iterations. Report total pipeline behavior too: earlier specialization may itself inspect loops, so a small output does not prove the entire compiler avoids iteration costs.

The root CMake project currently forces `BUILD_TESTING=OFF` for the dependency. Add application-owned test targets or deliberately adjust that configuration; do not assume LLZK's `check-lit` and `check-unit` targets are available in the current root build.

Implement in this order:

| Milestone | Deliverable and acceptance condition |
| --- | --- |
| 1 | Optimizer driver and baseline LLZK → R1CS example, including witness/layout outputs. |
| 2 | CoR algebra and analysis remarks; exact agreement with direct execution tests. |
| 3 | Static effect-free loop rewrite; end-to-end relation tests and conservative fallbacks pass. |
| 4 | Pipeline integration and cost reporting; benchmark against optimized baseline. |
| 5 | Optional flattener hook, nested summaries, and extended recurrence rules, each with focused tests. |

The first useful deliverable is milestone 3: a loop computing `a0 + T*x` or a triangular polynomial recurrence reaches the existing R1CS backend without materializing `T` copies of its body, while all loops outside the proven subset retain existing behavior. Use these small examples as correctness tests; use the application workloads below to evaluate practical value.

## 10. Realistic benchmark suite

Make cryptographic applications the main evaluation. Polynomial evaluation examples remain algebra unit tests. The table below gives proposed experiments and hypotheses, not measured speedups or claims that these applications already compile through this repository.

### SHA-256 and the scope of CoR

SHA-256 should be a major benchmark for the complete compiler. Its compression function has a fixed round schedule, message-word indexing, rotations, Boolean functions, and arithmetic modulo `2^32`. The [circomlib compression circuit](https://github.com/iden3/circomlib/blob/master/circuits/sha256/sha256compression.circom) exposes the nested loops and dependencies; use [NIST FIPS 180-4](https://csrc.nist.gov/pubs/fips/180-4/upd1/final) to define the algorithm and padding.

Our expected CoR opportunity is in counters, static indices, and packing helpers. We do not expect a bounded-degree additive CoR to summarize the evolving SHA state or message schedule. Writing a recurrence for a hash round does not establish an efficient expression for its endpoint. Expanding it symbolically could be much more expensive than retaining its arithmetic circuit. Measure the actual coverage and cost of the pass, including cases where it correctly declines a transformation.

Implement both a compression-only test with symbolic chaining state and block, and full fixed-length hashing with padding and the standard IV. Use full 64-round compression for headline results. Vary compression-chain length over 1, 2, 4, and 8 blocks; separately test full-hash messages of 0, 1, 55, 56, 63, 64, 65, and 1024 bytes to expose padding boundaries. Keep message contents symbolic/private during compilation and bind the digest to public output. Constant test messages belong in correctness runs and must not accidentally make the measured circuit constant-fold away.

### Recommended workloads

| Workload | Proposed sizes | What it tests in R1CS lowering | Expected CoR contribution |
| --- | --- | --- | --- |
| SHA-256 compression and full hash | Sizes above; also independent batches of 1, 4, 16 hashes | Bit constraints, XOR/AND sharing, carries, packing, nested loops, and scaling | Mostly static indexing/helper arithmetic; nonlinear round state remains explicit. |
| Poseidon hash | Reference-supported input arities 1, 2, 4, 8; independent batches 1, 4, 16 | Degree lowering, repeated-square sharing, constant matrix products, and linear-combination density | Index/control simplification; do not assume the nonlinear round loop condenses. |
| MiMC sponge | Full reference round count; 1, 2, 4, 8 absorbed field elements | A simpler round-based field hash that isolates exponentiation lowering and auxiliary-wire cost | Useful fallback/control case: nonlinear state remains, despite simple source loops. |
| Merkle membership | Binary trees of depth 8, 16, 32, first with Poseidon; SHA variant later | Composition, repeated components, path-bit selectors, storage/layout, and witness ordering | Static level/index recurrences; the evolving authentication hash remains. |
| Bit decomposition, packing, range checks, comparisons | Widths 8, 16, 32, 64, 128; batches 1, 16, 256 | Booleanity, long linear combinations, canonical encodings, and preservation of every check | Strong practical test for partial recurrence handling of weights; needs geometric recurrence support beyond the additive MVP. |
| Baby Jubjub scalar multiplication, then EdDSA-Poseidon verification | Full scalar width/reference verifier; independent batches 1, 2, 4 | Bit selection, curve arithmetic, fixed/variable-base behavior, subgroup/range checks, and composition | Primarily counters, packing, and static tables; no assumed scalar CoR summary of curve state. |
| Optional field dot products and matrix-vector products | Dot lengths 16, 64, 256; matrix sizes 8×8 and 32×32 | Sum-of-products lowering, sharing, matrix sparsity, and nested reductions | Index/control only for arbitrary input arrays; varying data is not an invariant increment. |

Poseidon is specifically designed for proof-system arithmetic; the [original paper](https://www.usenix.org/conference/usenixsecurity21/presentation/grassi) motivates this application family. Pin one exact parameter set, field, constants, and implementation. The [circomlib implementation](https://github.com/iden3/circomlib/blob/master/circuits/poseidon.circom) supplies full/partial rounds, matrix mixing, and a fifth-power S-box implemented with three multiplications. Use that exponentiation chain as a local diagnostic for redundant auxiliary multiplications. Compare identical hash parameters and linear-layer implementations across compiler configurations; changing to a different hash or manually changing its matrix algorithm is a separate experiment.

The [MiMC sponge reference](https://github.com/iden3/circomlib/blob/master/circuits/mimcsponge.circom) offers a smaller implementation to port before a full Poseidon circuit. Use its exact variant and full 220-round reference setting for application results; reduced rounds are debugging/scaling cases only. Increasing message length and batch count provides meaningful scaling without changing the primitive.

Start Merkle membership with a simple complete binary tree. At each level constrain a private direction bit and use field selectors to order the current node and sibling before hashing. Keep the leaf and siblings private and root public, and ensure every level affects that root. The [circomlib sparse Merkle verifier](https://github.com/iden3/circomlib/blob/master/circuits/smt/smtverifier.circom) is a later composition target; sparse-tree semantics and padding differ from this initial binary-path benchmark.

The [circomlib bit conversion gadgets](https://github.com/iden3/circomlib/blob/master/circuits/bitify.circom) provide a realistic loop with changing witness bits and doubling weights. Use [its comparison gadgets](https://github.com/iden3/circomlib/blob/master/circuits/comparators.circom) as a separate reference for bounded integer comparison. For a width `n` with `2^n < p`, require Boolean bits and their weighted sum; full-field-width encodings need an additional canonical-value check. State input range preconditions for comparisons and constrain them in self-contained benchmark circuits.

The [EdDSA-Poseidon verifier](https://github.com/iden3/circomlib/blob/master/circuits/eddsaposeidon.circom) combines scalar range checks, hashing, fixed-base and variable-base multiplication. Keep its enabled input fixed to one in verification benchmarks so the verifier cannot be disabled. Use the reference's exact curve and verification semantics. This is a later integration benchmark after standalone curve gadgets work; it is not the SHA-512 Ed25519 algorithm. Dot/matrix products are optional arithmetic kernels relevant to larger applications; field-only measurements must not be presented as complete integer or quantized ML inference.

### Application prerequisites and realistic recurrence support

The existing R1CS converter accepts polynomial field expressions and equalities; it does not directly lower arbitrary live bitwise operations, comparisons, or potentially failing casts. Start with field-native hashes and small gadgets. Before SHA runs, add or supply verified field/bit gadgets. For Boolean inputs, AND can use `a*b`, XOR can use `a+b-2*a*b`, and fixed rotations can rewire bits. Modular 32-bit addition must constrain carry/range behavior: prime-field addition alone does not implement reduction modulo `2^32`.

Generate or port a canonical LLZK circuit for each workload and retain loops in that input. A Circom source reference does not by itself provide a Circom-to-LLZK importer in this application. Record how each fixture was produced. The local `test/FrontendLang/Circom/poseidon_m_concrete.llzk` tests matrix/template construction, not a complete Poseidon hash, and should not be counted as one. Existing LLZK comparator tests can seed gadget coverage but also need full semantic and witness checks.

Add a milestone after the additive MVP for **partial recurrence analysis and structured expansion**:

1. Analyze individual carried values even if other carried values are unknown. Add a separate, precisely typed analysis for static integer/index induction expressions; retain the overflow/cast checks described earlier.
2. Support geometric static coefficients such as `w(0)=1; w(t+1)=2*w(t)`, deriving `w(t)=2^t` with host arithmetic and embedding the result in the correct field. This is an extension to the additive polynomial representation, not a polynomial CoR of fixed degree.
3. When a loop consumes changing witnesses, preserve its iteration-specific data dependencies, equations, and assertions. Use the known recurrence to resolve coefficient/index expressions during expansion. For packing, build the weighted linear combination without treating the accumulator as a fixed-degree recurrence independent of the bit array.
4. Measure whether the recurrence-aware expansion actually improves on existing constant folding and flattening. Bit Booleanity remains proportional to the number of bits, and an explicit linear combination still has a term for each independent input. Do not claim constant-size lowering merely because the weight sequence has a compact description.

This extension makes the analysis useful inside realistic loops while retaining unsupported cryptographic state transitions. The additive whole-loop MVP alone may transform few or no loops in this suite; record that result explicitly rather than designing the workload around the optimizer.

### Experimental protocol

Use the same LLZK input, field, public/private interface, and algorithm parameters for these configurations:

- **Baseline:** existing specialization, flattening, degree lowering, and R1CS pipeline with normal cleanup and no new recurrence pass.
- **Additive CoR:** baseline plus the whole-loop pass from the MVP.
- **Partial/geometric extension:** enable the later extension separately so its effect is attributable.
- **Reference:** where practical, a manually structured LLZK version of the same gadget and a pinned Circom/circomlib R1CS build. Record external optimization settings and frontend/encoding differences; external row counts are context, not an isolated measurement of this pass.

Report compile time per phase and end to end, peak memory, expanded IR operations, R1CS rows, nonzero entries in `A/B/C`, total and auxiliary wires, serialized R1CS bytes, witness time, and counts/reasons for transformed and skipped loops. Include matrix density: combining expressions can trade fewer rows for denser rows. Run repeated measurements on one machine with recorded toolchain and dependency commits; separate build time and startup from compilation. Report medians and variability, timeouts, and failures rather than dropping difficult cases.

For every application, verify against an independent native/reference implementation on known vectors and randomized inputs, then check all emitted R1CS rows. Test invalid digests, Merkle paths/direction bits, non-Boolean bits, out-of-range values, and invalid signatures. Also use the small relation-equivalence tests from section 9: accepted honest witnesses and matching row counts do not establish absence of underconstraints. Keep field/type/export-prime selection identical throughout.

Suggested order: **bit/range gadgets → MiMC → Poseidon → Poseidon Merkle membership → SHA-256 → scalar multiplication/signature verification**. Use bit/range gadgets to develop the partial extension, MiMC/Poseidon to exercise degree lowering early, Merkle paths to test realistic composition, and SHA/signatures as broader integration workloads. A successful evaluation may show compiler-time improvements with unchanged constraints, or limited CoR benefit on hash-heavy applications; report those outcomes separately from improvements in general R1CS lowering.
