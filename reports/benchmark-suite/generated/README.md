# Benchmark suite results

Attempted 384 LLZK entry-point cases.

Source syntax was adapted only in generated copies. No unsupported constraints were removed.

| Mode | Success | Failure | Timeout |
| --- | ---: | ---: | ---: |
| baseline | 215 | 167 | 2 |
| egglog | 88 | 219 | 77 |
| arithmetic_baseline | 0 | 0 | 0 |
| arithmetic_egglog | 0 | 0 | 0 |

Comparable R1CS pairs: 88.

Arithmetic-only operation counts are not R1CS costs. These runs do not verify witnesses or prove equivalence.

See results.csv for every outcome and results.json for commands, source hashes, adaptations, and log paths.

- llzk-benchmarks: 0 checked-in LLZK files; 384 generated LLZK files; 384 selected entries.
- circom-benchmarks: 319 enabled metadata entries; requires source frontend.
- noir-benchmarks: 127 enabled metadata entries; requires source frontend.

## Failure reasons

baseline:

- 45: llzk-flatten-constraints: structural operation requires a compile-time value
- 32: llzk-flatten-constraints: unsupported operation 'llzk.nondet': expected a supported field expression or pure integer computation
- 30: 'r1cs.circuit' op at least one signal must be marked public
- 28: specialization discovery cannot execute an always-true while loop
- 22: llzk-flatten-constraints: lower non-native operations before constraint flattening
- 4: llzk-flatten-constraints: assert cast requires a statically valid index conversion
- 2: llzk-flatten-constraints: cannot write to function input or original storage
- 2: outer compiler timeout

egglog:

- 73: egglog worker failed (status -2); check requirements.txt, worker path, or timeout
- 49: egglog input exceeds max-nodes; partition the circuit or raise the limit
- 45: llzk-flatten-constraints: structural operation requires a compile-time value
- 32: llzk-flatten-constraints: unsupported operation 'llzk.nondet': expected a supported field expression or pure integer computation
- 31: egglog worker failed (status 1); check requirements.txt, worker path, or timeout
- 28: specialization discovery cannot execute an always-true while loop
- 22: llzk-flatten-constraints: lower non-native operations before constraint flattening
- 4: llzk-flatten-constraints: assert cast requires a statically valid index conversion

arithmetic_egglog:


