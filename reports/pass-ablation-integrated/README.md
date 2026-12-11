# Integrated row-search ablation

The ablation ran 26 configurations on each of 11 LLZK inputs. Each input
matched the SHA-256 digest from the earlier pass ablation. The data include
one native LLZK baseline, two full controls, and 23 omission variants for
each input. The optimized compiler and the instrumented full control emitted
byte-identical R1CS on all seven successful inputs. The build used the
existing local LLZK change that keeps the polynomial-lowering cache keys
alive until cleanup. The run metadata records the LLZK revision and local
diff digest alongside the compiler and input digests.

Reproduce from the repository root with the configured CMake build, the
Egglog Python environment, and the cached LLZK inputs listed in
`run_info.json`.

```sh
cmake --build build --target llzk_mlir_app -j 4
.venv/bin/python -B reports/pass-ablation-integrated/build_driver.py
.venv/bin/python -B reports/pass-ablation-integrated/run.py
```

`results.csv` contains per-run timings, matrix counts, and outcomes.
`results.json` also contains the exact compiler arguments and the separate
nonzero count of each matrix. The harness writes individual compiler logs
and IR under `build/pass-ablation-integrated/measurements`. The compilation
and row-search limits were 60 and five seconds, respectively, and up to
six runs shared the machine.

Omissions use the 1-based pass sequence in `run_info.json`. Omission 21
skips conversion and therefore leaves no matrices for search. Omission 23
skips search only, keeping conversion and the final common subexpression
elimination.
