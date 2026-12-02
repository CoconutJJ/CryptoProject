# Benchmark run

Complete: all 492 artifact cases attempted.

## Frontend coverage

| Suite | Source cases | LLZK generated | Error | Timeout |
| --- | ---: | ---: | ---: | ---: |
| circom | 319 | 258 | 0 | 61 |
| noir | 199 | 125 | 41 | 33 |

The native LLZK suite contains 79 files and 109 selected struct entry points.

## R1CS lowering coverage

| Suite | Artifact cases | Baseline succeeds | Egglog succeeds | Both succeed |
| --- | ---: | ---: | ---: | ---: |
| LLZK | 109 | 0 | 0 | 0 |
| Circom | 258 | 180 | 80 | 80 |
| Noir | 125 | 35 | 8 | 8 |

Noir assembly preparation failed within its bound for 2 artifact(s); raw bytecode was still attempted, and its reader failures are included above.

1 additional partial artifact(s) from timed-out frontends were attempted for diagnostics and excluded from comparisons.

## Matrix costs

Comparable successful pairs: **88**.

| Metric | Baseline total | Egglog total | Improved cases | Equal | Regressed cases |
| --- | ---: | ---: | ---: | ---: | ---: |
| rows | 14640 | 14640 | 0 | 88 | 0 |
| columns_including_one | 20939 | 20939 | 0 | 88 | 0 |
| nnz_total | 33146 | 33146 | 0 | 88 | 0 |

Totals cover the same successful inputs on both pipelines. Columns include constant one.
Zero-row pairs: 1. No reduction percentage is attributed to these.

## Changed costs

| Benchmark | Rows before → after | Columns before → after | Nonzeros before → after |
| --- | ---: | ---: | ---: |

## Optimizer coverage regressions

127 cases lower in the baseline and fail or time out with the optimizer.

- 68: Egglog worker timeout
- 29: Egglog input node budget
- 28: Python recursion limit
- 2: outer compiler timeout

## Files and limits

- [Native LLZK results](results.csv)
- [Generated LLZK results](generated/results.csv)
- [All annotated results and commands](all_results.json)
- [Run setup, versions, adaptations, and limits](PROVENANCE.md)

Frontend stages were capped at 20 seconds; lowering invocations at 45 seconds, with the default 30-second egglog worker cap. No unsupported constraints were removed. This batch measures compilation and matrices; it does not validate every witness or run a prover.
