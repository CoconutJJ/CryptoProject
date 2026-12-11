"""Measure one omitted pass at a time on the circuits named in the slides."""
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
REPORT = Path(__file__).resolve().parent
BUILD = ROOT / 'build/pass-ablation-integrated'
STANDARD = ROOT / 'build/llzk_mlir_app'
ABLATION = BUILD / 'llzk_mlir_app'
MEASUREMENTS = BUILD / 'measurements'
BENCH = ROOT / 'benchmarks/circom-benchmarks'
FRONTEND = ROOT / 'build/benchmark-frontends/circom/concrete/circuits'
JOBS = 6
TIMEOUT = 60
sys.path.insert(0, str(ROOT / 'scripts'))
from benchmark_suite import matrix_metrics, diagnostic_excerpt
from benchmark_mimc7 import R1CS, PRIME, compute_witness, reference
from benchmark_mimc7_shifted_state import circomlib_llzk

CIRCOM_CASES = {
    'point-compress': 'applications/PointCompress/src/main.circom',
    'eddsa': 'libs/zksolid-libs/circomlib/test/circuits/eddsa_test.circom',
    'eddsa-mimc': 'libs/zksolid-libs/circomlib/test/circuits/eddsamimc_test.circom',
    'eddsa-poseidon': 'libs/zksolid-libs/circomlib/test/circuits/eddsaposeidon_test.circom',
    'window4': 'applications/Window4/src/main.circom',
    'window-mul-fix': 'applications/WindowMulFix/src/main.circom',
    'mux2_1': 'libs/zksolid-libs/circomlib/test/circuits/mux2_1.circom',
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(argv, log_path, timeout=TIMEOUT):
    argv = list(map(str, argv))
    start = time.monotonic()
    with log_path.open('w') as log:
        try:
            proc = subprocess.run(argv, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                  timeout=timeout)
            code = proc.returncode
            status = 'success' if code == 0 else 'failure'
        except subprocess.TimeoutExpired:
            code, status = None, 'timeout'
    return dict(command=argv, seconds=round(time.monotonic() - start, 4),
                status=status, exit_code=code, log=str(log_path.relative_to(ROOT)))


def pass_list(log):
    match = re.search(r'Pass Manager with \d+ passes:\n(?:builtin\.)?module\(\n(.*?)\n\)', log, re.S)
    if match is None:
        raise ValueError('Pipeline dump unavailable')
    return [line.strip().rstrip(',') for line in match[1].splitlines()]


def measure(case, source, variant, omit, full_passes):
    folder = MEASUREMENTS / case / variant
    folder.mkdir(exist_ok=True, parents=True)
    output, log = folder / 'result.mlir', folder / 'compiler.log'
    if variant == 'baseline':
        flag = '--llzk-constraint-flattening-r1cs-lowering'
    else:
        flag = '--zk-optimize-r1cs'
    options = []
    binary = ABLATION if omit is not None else STANDARD
    if omit is not None:
        options.append(f'omit-pass={omit}')
    check_witness = case.startswith('mimc7') and omit != 21
    if check_witness:
        options += [f'output-llzk={(folder / "witness.llzk").relative_to(ROOT)}',
                    f'output-layout={(folder / "layout.csv").relative_to(ROOT)}']
    if options:
        flag += '=' + ' '.join(options)
    result = dict(case=case, variant=variant, omitted_pass=omit or None,
                  **run([binary, source, flag, '--dump-pass-pipeline',
                         '--mlir-print-op-on-diagnostic=false', '-o', output], log))
    content = log.read_text(errors='replace')
    # Side output options differ per run. Compare the rest of the expanded pipeline.
    if omit is not None:
        normalize = lambda items: [re.sub(r'^(llzk-r1cs-lowering)\{.*\}$', r'\1', x) for x in items]
        expected = [p for i, p in enumerate(full_passes, 1) if i != omit]
        if omit == 23:
            expected[20] = 'llzk-r1cs-lowering'
        assert normalize(pass_list(content)) == normalize(expected), (case, variant)
    result['row_search_timeout'] = 'R1CS row search timed out' in content
    result['row_search_skipped_field'] = 'R1CS row search requires a known odd prime' in content
    if result['status'] != 'success':
        result['diagnostic'] = diagnostic_excerpt(content) if result['status'] != 'timeout' else 'Outer timeout'
    elif omit == 21:
        if 'r1cs.circuit' in output.read_text():
            raise AssertionError('The result unexpectedly contains R1CS')
        result['status'] = 'no_r1cs'
    else:
        try:
            result['metrics'] = matrix_metrics(output, PRIME)
            if check_witness:
                circuit = R1CS(output.read_text())
                for message, key in ((0, 0), (1, 2), (7, 11), (PRIME - 1, PRIME - 1)):
                    witness = compute_witness((folder / 'witness.llzk').read_text(),
                                              (folder / 'layout.csv').read_text(), message, key)
                    assert witness[1] == reference(message, key) and circuit.satisfied(witness)
                result['validated_vectors'] = 4
        except (ValueError, KeyError, OSError, AssertionError) as error:
            result.update(status='validation_failure', diagnostic=str(error) or 'MiMC7 witness check failed')
    return result


def main():
    inputs = {'common-factor': ROOT / 'examples/arithmetic_factor.llzk',
              'mimc7-repeated-product': ROOT / 'examples/cor_mimc7.llzk',
              'triangular-recurrence': ROOT / 'examples/cor_triangular.llzk'}
    transcription = BUILD / 'mimc7-circomlib.llzk'
    transcription.write_text(circomlib_llzk())
    inputs['mimc7-circomlib'] = transcription
    for case, source in CIRCOM_CASES.items():
        stem = Path(source).stem
        inputs[case] = FRONTEND / source / f'{stem}_llzk' / f'{stem}.llzk'
    previous = json.loads((ROOT / 'reports/pass-ablation/run_info.json').read_text())['inputs']
    assert set(previous) == set(inputs)
    assert all(digest(path) == previous[case]['sha256'] for case, path in inputs.items())

    probe = BUILD / 'pipeline.log'
    run([STANDARD, inputs['common-factor'], '--zk-optimize-r1cs', '--dump-pass-pipeline',
         '-o', '/dev/null'], probe)
    passes = pass_list(probe.read_text())
    assert len(passes) == 22 and 'RowSearchPass' in passes[20]
    variants = [('baseline', None), ('standard', None), ('full', 0)]
    variants.extend((f'omit-{i:02}', i) for i in range(1, len(passes) + 1))
    variants.append(('omit-row-search', 23))
    llzk = ROOT / 'lib/llzk-lib'
    llzk_revision = subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], cwd=llzk, text=True).strip()
    llzk_diff = subprocess.check_output(['git', 'diff', 'HEAD'], cwd=llzk)
    info = dict(row_search_timeout_seconds=5, revision=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                llzk_revision=llzk_revision, llzk_diff_sha256=hashlib.sha256(llzk_diff).hexdigest(),
                timeout_seconds=TIMEOUT, jobs=JOBS, passes=passes,
                inputs={case: dict(path=str(path.relative_to(ROOT)), sha256=digest(path))
                        for case, path in inputs.items()},
                binaries={str(p.relative_to(ROOT)): digest(p)
                          for p in (STANDARD, ABLATION)})
    (REPORT / 'run_info.json').write_text(json.dumps(info, indent=2) + '\n')

    records = []
    with ThreadPoolExecutor(max_workers=JOBS) as pool:
        tasks = [pool.submit(measure, case, path, variant, omit, passes)
                 for variant, omit in variants for case, path in inputs.items()]
        for future in as_completed(tasks):
            result = future.result()
            records.append(result)
            print(len(records), result['case'], result['variant'], result['status'], flush=True)
    records.sort(key=lambda result: (result['case'], result['variant']))
    by_key = {(r['case'], r['variant']): r for r in records}
    for case in inputs:
        standard, full = (by_key[case, v] for v in ('standard', 'full'))
        if standard['status'] == full['status'] == 'success':
            assert standard['metrics'] == full['metrics'], case
            left = MEASUREMENTS / case / 'standard/result.mlir'
            right = MEASUREMENTS / case / 'full/result.mlir'
            assert digest(left) == digest(right), case
    (REPORT / 'results.json').write_text(json.dumps(records, indent=2) + '\n')
    fields = ('case', 'variant', 'omitted_pass', 'status', 'seconds', 'rows',
              'columns_including_one', 'nnz_total', 'validated_vectors', 'row_search_timeout', 'row_search_skipped_field', 'diagnostic')
    with (REPORT / 'results.csv').open('w', newline='') as file:
        writer = csv.DictWriter(file, fields, lineterminator='\n')
        writer.writeheader()
        for result in records:
            values = {**result, **result.get('metrics', {})}
            writer.writerow({key: values.get(key, '') for key in fields})


if __name__ == '__main__':
    main()
