# Benchmark suite results

Attempted 109 LLZK entry-point cases.

Source syntax was adapted only in generated copies. No unsupported constraints were removed.

| Mode | Success | Failure | Timeout |
| --- | ---: | ---: | ---: |
| baseline | 0 | 109 | 0 |
| egglog | 0 | 109 | 0 |
| arithmetic_baseline | 109 | 0 | 0 |
| arithmetic_egglog | 51 | 5 | 53 |

Comparable R1CS pairs: 0.

Arithmetic-only operation counts are not R1CS costs. These runs do not verify witnesses or prove equivalence.

See results.csv for every outcome and results.json for commands, source hashes, adaptations, and log paths.

- llzk-benchmarks: 79 checked-in LLZK files; 0 generated LLZK files; 109 selected entries.
- circom-benchmarks: 319 enabled metadata entries; requires source frontend.
- noir-benchmarks: 127 enabled metadata entries; requires source frontend.

## Failure reasons

baseline:

- 46: llzk-flatten-constraints: live unresolved non-signal scalar storage; algebraic elimination is required
- 34: llzk-flatten-constraints: unknown or unsupported column member
- 26: llzk-flatten-constraints: unsupported operation 'constrain.in': containment constraints require lowering before constraint flattening
- 3: llzk-flatten-constraints: structural operation requires a compile-time value

egglog:

- 46: llzk-flatten-constraints: live unresolved non-signal scalar storage; algebraic elimination is required
- 34: llzk-flatten-constraints: unknown or unsupported column member
- 26: llzk-flatten-constraints: unsupported operation 'constrain.in': containment constraints require lowering before constraint flattening
- 3: llzk-flatten-constraints: structural operation requires a compile-time value

arithmetic_egglog:

- 53: egglog worker failed (status -2); check requirements.txt, worker path, or timeout
- 5: egglog input exceeds max-nodes; partition the circuit or raise the limit

