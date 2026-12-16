"""Isolate the FIX iterator inlining decision with and without LLVM pre-inlining."""
import json
from pathlib import Path
import random
import shlex
import statistics
import subprocess as sp

root = Path(__file__).resolve().parents[2]
work = root / 'build/protocol-static/fix'
base = root / 'build/23.1.6-native/fix/O3-transition-split'
ld = base / 'bench/fix'
link = shlex.split((ld / 'CMakeFiles/fix-bench.dir/link.txt').read_text())
opt = Path(link[0]).parent / 'opt'
target = '_ZN5hffix29message_reader_const_iterator9incrementEv'
variants = ['O3', 'empty']
for pre in (False, True):
    for attr in ('default', 'alwaysinline', 'noinline'):
        name = ('pre-' if pre else 'plain-') + attr
        args = [opt, '-passes=default<O3>', '-pass-remarks=inline', '-pass-remarks-missed=inline']
        if attr != 'default':
            args.append('-force-attribute=' + target + ':' + attr)
        if pre:
            # Capture before instrumentation, then resume after it, as in empty.
            result = sp.run([*args, '-pgo-kind=pgo-instr-gen-pipeline', '-print-before=ctx-instr-gen',
                             '-disable-output', 'benchmark.cpp.bc'], cwd=work, capture_output=True, check=True)
            log, ir = result.stderr.split(b'; *** IR Dump Before PGOInstrumentationGen on [module] ***')
            ir = ir.split(b'\nremark:')[0]
            result = sp.run([opt, '-passes=' + (work / 'pipeline').read_text(), '-o', '-', '-'],
                            cwd=work, input=ir, capture_output=True, check=True)
        else:
            result = sp.run([*args, '-o', '-', 'benchmark.cpp.bc'], cwd=work, capture_output=True, check=True)
            log = result.stderr
        (work / (name + '.log')).write_bytes(log)
        obj = work / (name + '.o')
        sp.run([link[0], '-O3', '-Xclang', '-disable-llvm-passes', '-x', 'ir', '-',
                '-c', '-o', obj], input=result.stdout, check=True)
        cmd = link.copy()
        cmd[cmd.index('CMakeFiles/fix-bench.dir/benchmark.cpp.o')] = str(obj)
        cmd[cmd.index('-o') + 1] = str(work / name)
        sp.run(cmd, cwd=ld, check=True)
        print(name, 'out of line:', target in sp.check_output(['nm', work / name], text=True), flush=True)
        variants.append(name)
for label in 'ab':
    repeats = json.loads((work / (label + '.json')).read_text())['repeats']
    rows = {v: [] for v in variants}
    rng = random.Random(44)
    checks = set()
    for _ in range(24):
        for v in rng.sample(variants, len(variants)):
            t, check = sp.check_output(['taskset', '-c', '2', work / v, str(repeats),
                                        base / 'inputs' / label], text=True).split()
            checks.add(check)
            rows[v].append(float(t))
    assert len(checks) == 1
    (work / ('inline-' + label + '.json')).write_text(json.dumps(rows, indent=2))
    for v in variants:
        print(label, v, round(statistics.median(100*(t/y-1) for t,y in zip(rows['O3'], rows[v])),2), flush=True)
