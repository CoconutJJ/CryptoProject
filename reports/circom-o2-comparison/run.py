import csv
import hashlib
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import struct
import subprocess
import sys
import time

ROOT = Path.cwd()
BUILD = ROOT / 'build/circom-o2-comparison'
REPORT = ROOT / 'reports/circom-o2-comparison'
OLD = ROOT / 'build/benchmark-frontends/circom/concrete'
CIRCOM = ROOT / 'build/frontend-target/debug/circom'
OPT = ROOT / 'build/llzk_mlir_app'
BENCH = ROOT / 'benchmarks/circom-benchmarks'
PRIME = 21888242871839275222246405745257275088548364400416034343698204186575808495617
TIMEOUTS = {'circom_o2': 25, 'frontend': 20, 'ours': 40}
sys.path.insert(0, str(ROOT / 'scripts'))
from benchmark_suite import matrix_metrics, diagnostic_excerpt

inventory = json.loads((OLD / 'run_info.json').read_text())
cached = {x['Benchmark']: x['Result'] for x in csv.DictReader((OLD / 'circom_benchmarks_results_concrete.csv').open())}
assert len(inventory['commands']) == len(cached) == 319
assert subprocess.check_output(['git','-C',str(BENCH),'rev-parse','HEAD'],text=True).strip() == inventory['source']['commit']
assert not subprocess.check_output(['git','-C',str(BENCH),'status','--porcelain'],text=True)

def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as file:
        for block in iter(lambda: file.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def run_stage(stage, args, directory, cwd=ROOT):
    start = time.monotonic()
    with (directory / (stage + '.log')).open('w') as out:
        try:
            proc = subprocess.run(args, cwd=cwd, stdout=out, stderr=subprocess.STDOUT, timeout=TIMEOUTS[stage])
            code = proc.returncode
            status = 'success' if code == 0 else 'failure'
        except subprocess.TimeoutExpired:
            code, status = None, 'timeout'
    log_path = directory / (stage + '.log')
    with log_path.open(errors='replace') as log:
        diagnostic = diagnostic_excerpt(log.read(32000)) if status != 'success' else ''
    return dict(status=status, exit_code=code, command=list(map(str,args)), seconds=round(time.monotonic()-start,3), diagnostic=diagnostic, log=str(log_path.relative_to(ROOT)))

def binary_metrics(path):
    with path.open('rb') as f:
        magic, version, nsections = struct.unpack('<4sII', f.read(12))
        if (magic, version) != (b'r1cs',1):
            raise ValueError('Expected R1CS v1')
        sections = {}
        end_of_file = path.stat().st_size
        for _ in range(nsections):
            tag, size = struct.unpack('<IQ',f.read(12))
            if tag in sections or f.tell()+size > end_of_file:
                raise ValueError('Invalid R1CS section')
            sections[tag] = (f.tell(),size)
            f.seek(size,1)
        if f.tell() != end_of_file:
            raise ValueError('Unexpected data after R1CS sections')
        for tag in (4,5):
            if tag in sections:
                offset,size = sections[tag]
                f.seek(offset)
                if size != 4 or f.read(4) != b'\0'*4:
                    raise ValueError('Nonempty custom-gate section')
        f.seek(sections[1][0])
        width, = struct.unpack('<I',f.read(4))
        prime = int.from_bytes(f.read(width),'little')
        wires, outputs, public, private, _, count = struct.unpack('<IIIIQI',f.read(28))
        if prime != PRIME or width != 32 or width + 32 != sections[1][1]:
            raise ValueError('Unexpected R1CS field/header')
        offset,size = sections[2]
        f.seek(offset)
        nnz = [0,0,0]
        for _ in range(count):
            for side in range(3):
                length, = struct.unpack('<I',f.read(4))
                if f.tell() + length * (4+width) > offset+size:
                    raise ValueError('Truncated constraint')
                data = f.read(length*(4+width))
                terms = {}
                for pos in range(0,len(data),width+4):
                    wire, = struct.unpack_from('<I',data,pos)
                    if wire >= wires:
                        raise ValueError('Invalid wire')
                    coeff = int.from_bytes(data[pos+4:pos+4+width],'little')
                    terms[wire] = (terms.get(wire,0)+coeff) % prime
                nnz[side] += sum(bool(v) for v in terms.values())
        if f.tell() != offset+size:
            raise ValueError('Unexpected constraint section length')
    return dict(rows=count,columns_including_one=wires,nnz_total=sum(nnz),nnz_A=nnz[0],nnz_B=nnz[1],nnz_C=nnz[2],coefficient_modulus=prime,public_outputs=outputs,public_inputs=public,private_input_declarations=private)

def measure(entry, func):
    if entry['status'] == 'success':
        try:
            entry['metrics'] = func()
        except (ValueError, OSError, KeyError, struct.error) as exc:
            entry.update(status='measurement_failure', diagnostic=str(exc))

def run(record):
    name = record['benchmark']
    source = BENCH / name
    directory = BUILD / hashlib.sha256(name.encode()).hexdigest()[:16]
    directory.mkdir(exist_ok=True)
    result = dict(benchmark=name, source_sha256=digest(source))
    native = directory / (source.stem + '.r1cs')
    result['circom_o2'] = run_stage('circom_o2',[CIRCOM,source,'--r1cs','--O2','--prime','bn128','-o',directory],directory,BENCH)
    measure(result['circom_o2'],lambda:binary_metrics(native))
    native.unlink(missing_ok=True)

    old_dir = OLD / 'circuits' / name
    llzk = old_dir / (source.stem + '_llzk') / (source.stem + '.llzk')
    if cached.get(name) == 'success' and llzk.is_file():
        result['frontend'] = dict(status='success', reused=True)
    else:
        original = record['args']
        options = original[1:original.index('-o')]
        result['frontend'] = run_stage('frontend',[CIRCOM,*options,'-o',directory,source],directory,BENCH)
        result['frontend']['reused'] = False
        llzk = directory / (source.stem + '_llzk') / (source.stem + '.llzk')
    if result['frontend']['status'] == 'success' and llzk.is_file():
        result['frontend']['artifact'] = str(llzk.relative_to(ROOT))
        result['frontend']['sha256'] = digest(llzk)
        output = directory / 'ours.mlir'
        result['ours'] = run_stage('ours',[OPT,llzk,'--zk-optimize-r1cs','--mlir-print-op-on-diagnostic=false','-o',output],directory)
        measure(result['ours'],lambda:matrix_metrics(output,PRIME))
        output.unlink(missing_ok=True)
    else:
        result['ours'] = dict(status='frontend_unavailable')
    (directory/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    return result

def save(results):
    values = sorted(results,key=lambda x:x['benchmark'])
    temp = REPORT/'results.tmp'
    temp.write_text(json.dumps(values,indent=2)+'\n')
    temp.replace(REPORT/'results.json')

files = [CIRCOM, OPT, ROOT/'scripts/egglog_optimizer.py', ROOT/'scripts/benchmark_suite.py']
hashes = {str(path.relative_to(ROOT)):digest(path) for path in files}
assert hashes[str(CIRCOM.relative_to(ROOT))] == inventory['compiler']['sha256']
info = dict(revision=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(), benchmark_revision=inventory['source']['commit'], circom_version=inventory['compiler']['version'], circom_fork_revision=subprocess.check_output(['git','-C','build/frontends/circom','rev-parse','HEAD'],text=True).strip(), timeouts_seconds=TIMEOUTS, cases=319, jobs=10, hashes=hashes)
(REPORT/'run_info.json').write_text(json.dumps(info,indent=2)+'\n')
results=[]
# Interleave historically slow/missing cases throughout the run.
records=sorted(inventory['commands'],key=lambda x:hashlib.sha256(x['benchmark'].encode()).digest())
with ThreadPoolExecutor(max_workers=info['jobs']) as pool:
    for task in as_completed([pool.submit(run,record) for record in records]):
        result=task.result()
        results.append(result)
        save(results)
        print(len(results),result['benchmark'],*[result[s]['status'] for s in ('circom_o2','frontend','ours')],flush=True)
assert hashes == {str(path.relative_to(ROOT)):digest(path) for path in files}
print('COMPLETE', {s:dict(Counter(r[s]['status'] for r in results)) for s in ('circom_o2','frontend','ours')},flush=True)
