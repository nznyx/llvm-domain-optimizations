"""Static profile experiment on the same compilation units as bench/run."""
import hashlib
import json
from pathlib import Path
import random
import re
import shlex
import statistics
import subprocess as sp
import sys
import os

from hybrid import plans

here = Path(__file__).resolve().parent
root = here.parents[1]
plugin = root / 'build/llvm23-check/LLMHotCold.so'

def graph_for(units):
    rows = []
    branch = 0
    global_ids = {name: i for unit in units for name, i in unit['ids'].items()}
    for unit in units:
        src = Path(unit['ir']).read_text()
        loc = dict(re.findall(r'^!(\d+) = !DILocation\(line: (\d+)', src, re.M))
        ids = {**global_ids, **unit['ids']}
        unit['offset'] = branch
        for f in re.findall(r'^define .*?^}', src, re.M | re.S):
            name = f.split('@')[1].split('(')[0]
            label = sp.check_output(['c++filt', name], text=True).strip().split('(')[0]
            callees = {ids[n] for n in re.findall(r'@([^ (]+)\(', f) if n in ids and n != name}
            row = [ids[name], re.sub('<.*>', '', label).split('::')[-1][-45:], sorted(callees)]
            blocks = re.split(r'\n(?=[^ \n]+:)', f)
            dest = {}
            for block in blocks[1:]:
                calls = [n[:30] for n in re.findall(r'@([^ (]+)\(', block) if not n.startswith('llvm.')]
                dest[block.split(':')[0]] = ','.join(calls[:2]) + (' ret' if '  ret ' in block else '')
            for block in blocks:
                for m in re.finditer(r'^  br i1 (.*?), label %(.*?), label %([^,\n]+)(.*)$', block, re.M):
                    if '!prof' in m[4]:
                        continue
                    cond = next((x.split(' = ')[1][:47] for x in block.splitlines()
                                 if x.startswith('  ' + m[1] + ' = ')), m[1])
                    row.append([branch, loc.get(m[4].split('!dbg !')[-1].split(',')[0]),
                                cond, dest.get(m[2]), dest.get(m[3])])
                    branch += 1
            assert row[0] == len(rows)
            rows.append(row)
        unit['end'] = branch
        assert branch - unit['offset'] == sum(l.startswith('  br i1 ') and '!prof' not in l
                                             for l in src.splitlines())
    return rows


def prepare():
    units = []
    index = 0
    for item in json.loads((base / 'compile_commands.json').read_text()):
        cmd = shlex.split(item['command'])
        if not any(a.startswith('-fpass-plugin=') for a in cmd):
            continue
        cmd = [a for a in cmd if not a.startswith('-fpass-plugin=')]
        obj = cmd[cmd.index('-o') + 1]
        if f'{bench}-bench.dir/' not in obj:
            continue
        path = work / Path(item['file']).name
        cmd[cmd.index('-o') + 1] = str(path) + '.O3.o'
        sp.run(cmd, cwd=item['directory'], check=True)
        cmd[cmd.index('-o') + 1] = str(path) + '.bc'
        sp.run(cmd + ['-Xclang', '-disable-llvm-passes', '-emit-llvm'], cwd=item['directory'], check=True)
        opt = Path(cmd[0]).parent / 'opt'
        args = [opt, '-passes=default<O3>', '-pgo-kind=pgo-instr-gen-pipeline',
                '-disable-output', str(path) + '.bc']
        ir = sp.run([*args, '-print-before=ctx-instr-gen'], stderr=sp.PIPE, check=True, text=True).stderr
        assert 'IR Dump Before' in ir
        Path(str(path) + '.ll').write_text(ir)
        names = re.findall(r'^define .*?@([^ (]+)', ir, re.M)
        units.append(dict(ids={n: i + index for i, n in enumerate(names)}, obj=obj,
                          ir=str(path) + '.ll', compiler=cmd[0]))
        index += len(names)
    assert units
    graph = graph_for(units)
    (work / 'graph.json').write_text(json.dumps(graph))
    (work / 'units.json').write_text(json.dumps(units))
    (work / 'pipeline').write_text(sp.check_output([*args, '-print-pipeline-passes'], text=True).strip().split(',instrprof,')[1])
    print(bench, len(units), index, units[-1]['end'], flush=True)


def build():
    units = json.loads((work / 'units.json').read_text())
    if hybrid or sys.argv[1] in ('replay', 'build-sparse'):
        digest = hashlib.sha256((work / 'graph.json').read_bytes()).hexdigest()
        if digest != (here / bench / 'graph.sha256').read_text().strip():
            raise ValueError('Graph changed, regenerate predictions')
        source = here / bench
    else:
        source = work / 'agent'
    answer = json.loads((source / 'prediction.json').read_text())
    counts = answer['counts']
    weights = answer.get('true', {})
    assert all(0 <= int(k) < sum(len(u['ids']) for u in units) for k in counts)
    assert all(0 <= int(k) < units[-1]['end'] for k in weights)
    pipeline = (work / 'pipeline').read_text()
    ld = base / 'bench' / bench
    link = shlex.split((ld / f'CMakeFiles/{bench}-bench.dir/link.txt').read_text())
    links = {v: link.copy() for v in (['sparse'] if sparse else variants)}
    if hybrid:
        models = plans(units, plugin, counts)
        links = {v: link.copy() for v in models}
        (work / 'models.json').write_text(json.dumps(models, indent=2))
        print(bench, {k: len(v) for k,v in models.items()}, flush=True)
    for unit in units:
        opt = Path(unit['compiler']).parent / 'opt'
        path = Path(unit['ir']).with_suffix('')
        produced = {}
        for variant in links:
            obj = str(path) + '.' + variant + '.o'
            links[variant][link.index(unit['obj'])] = obj
            if variant == 'O3':
                continue
            plan = {'counts': {}, 'true': {}}
            if variant != 'empty':
                plan['counts'] = {name: counts.get(str(i), 0) for name, i in unit['ids'].items()}
            if variant == 'sparse':
                plan['counts'] = {name: counts[str(i)] for name, i in unit['ids'].items()
                                  if str(i) in counts}
            if hybrid:
                plan['counts'] = {name: models[variant][str(i)] for name, i in unit['ids'].items()
                                  if str(i) in models[variant]}
            if variant == 'full':
                plan['true'] = {str(i - unit['offset']): weights[str(i)]
                                for i in range(unit['offset'], unit['end']) if str(i) in weights}
            data = json.dumps(plan)
            if data in produced:
                links[variant][link.index(unit['obj'])] = produced[data]
                continue
            produced[data] = obj
            planfile = Path(obj + '.json')
            planfile.write_text(data)
            bc = sp.check_output([opt, '-load-pass-plugin=' + str(plugin),
                                  '-passes=llm-synthetic-profile,verify,' + pipeline,
                                  '-o', '-', unit['ir']],
                                 env={**os.environ, 'LLVM_HOT_COLD_PLAN': str(planfile)})
            sp.run([unit['compiler'], '-O3', '-Xclang', '-disable-llvm-passes', '-x', 'ir',
                    '-c', '-', '-o', obj], input=bc, check=True)
    for variant, args in links.items():
        args[args.index('-o') + 1] = str(work / variant)
        sp.run(args, cwd=ld, check=True)
    print(bench, 'predicted functions', len(counts), 'branches', len(weights), flush=True)


def measure():
    for label in 'ab':
        def run(name, repeats):
            t, check = sp.check_output(['taskset', '-c', '2', work / name, str(repeats),
                                        base / 'inputs' / label], text=True).split()
            return float(t), check

        n = max(1, round(800 / run(variants[0], 10)[0]))
        rows = {v: [] for v in variants}
        rng = random.Random(44)
        checks = set()
        for _ in range(32):
            for v in rng.sample(variants, len(variants)):
                t, check = run(v, n)
                checks.add(check)
                rows[v].append(t)
            if len(checks) != 1:
                raise RuntimeError('checksum mismatch')
        data = dict(repeats=n, checksum=checks.pop(), ms=rows)
        (work / (('sparse-' if sparse else 'hybrid-' if hybrid else '') + label + '.json')).write_text(json.dumps(data, indent=2))
        print(bench, label, n, flush=True)
        for v in variants[1:]:
            gains = [100 * (t / y - 1) for t, y in zip(rows[variants[0]], rows[v])]
            print(v, round(statistics.median(gains), 2), sum(x > 0 for x in gains), flush=True)


if __name__ == '__main__':
    actions = {
        'prepare': prepare, 'build': build, 'replay': build, 'measure': measure,
        'build-sparse': build, 'measure-sparse': measure,
        'build-hybrid': build, 'measure-hybrid': measure,
    }
    if len(sys.argv) < 3 or sys.argv[1] not in actions:
        raise SystemExit('Choose a stage (' + ', '.join(actions) + ') and benchmarks')
    stage = sys.argv[1]
    sparse = stage.endswith('-sparse')
    hybrid = stage.endswith('-hybrid')
    variants = ['O3', 'empty', 'entry', 'full']
    if sparse:
        variants = ['empty', 'entry', 'sparse']
    elif hybrid:
        variants = ['empty', 'O3', 'entry', 'llvm', 'hybrid']
    for bench in sys.argv[2:]:
        if bench not in ('fix', 'itch', 'hpack', 'qpack'):
            raise SystemExit('Unknown benchmark: ' + bench)
        base = root / 'build/23.1.6-native' / bench / 'O3-transition-split'
        work = root / 'build/protocol-static' / bench
        work.mkdir(parents=True, exist_ok=True)
        actions[stage]()
