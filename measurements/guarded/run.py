"""Rebuild and compare guarded call promotion plans without training data."""
import json
import os
from pathlib import Path
import random
import shlex
import statistics
import subprocess as sp
import sys

here = Path(__file__).resolve().parent
root = here.parents[1]
build = root / 'build'
work = build / 'guarded'
base = build / '23.1.6-native/beast/O3-none'
work.mkdir(exist_ok=True)
item = next(x for x in json.loads((base / 'compile_commands.json').read_text())
            if x['file'].endswith('/bench/beast/benchmark.cpp'))
cmd = shlex.split(item['command'])
opt = Path(cmd[0]).parent / 'opt'
plugin = build / 'llvm23-check/GuardedCallback.so'
args = [opt, '-load-pass-plugin=' + str(plugin)]
if 'prepare' in sys.argv:
    sp.run([*cmd[:cmd.index('-o')], '-Xclang', '-disable-llvm-passes', '-emit-llvm', '-S',
            item['file'], '-o', work / 'early.ll'], cwd=item['directory'], check=True)
    flags = [opt, '-passes=default<O3>', '-pgo-kind=pgo-instr-gen-pipeline',
             '-disable-output', 'early.ll']
    ir = sp.run([*flags, '-print-before=ctx-instr-gen'], cwd=work, stderr=sp.PIPE, check=True).stderr
    (work / 'input.ll').write_bytes(ir)
    pipeline = sp.check_output([*flags, '-print-pipeline-passes'], cwd=work, text=True)
    (work / 'pipeline').write_text(pipeline.strip().split(',instrprof,')[1])
    sites = sp.check_output([*args, '-passes=guarded-callback-inspect', '-disable-output', work/'input.ll'])
    (work/'sites.json').write_bytes(sites)
    sys.exit(0)

sites = json.loads((work/'sites.json').read_text())
rows = [[i, s['caller'], s['method']] for i,s in enumerate(sites)]
assert rows == json.loads(json.loads((here/'request.json').read_text())['messages'][1]['content'])['calls']
chosen = json.loads((here/'answer.json').read_text())['sites']
ranked = sorted([i for i,s in enumerate(sites) if s['available']], key=lambda i:-sites[i]['rate'])
plans = {'control': [], 'top1': ranked[:1], 'static': ranked[:len(chosen)],
         'luna': chosen, 'all': ranked}
unique = []
for i in ranked:
    if all(sites[i]['method'] != sites[j]['method'] for j in unique):
        unique.append(i)
unique = unique[:len(chosen)]
if 'repeat' in sys.argv:
    plans = {'control': [], 'top1': ranked[:1], 'unique': unique, 'luna': chosen,
             'profile': [], 'profile1': ranked[:1], 'profile3': ranked[:len(chosen)],
             'profile-luna': chosen}
if 'counts' in sys.argv:
    # Compare function-entry estimates alone, in the same pipeline.
    import re
    sys.path.insert(0, str(here.parent / 'protocol-static'))
    from hybrid import plans as estimate
    names = re.findall(r'^define .*?@([^ (]+)', (work/'input.ll').read_text(), re.M)
    frozen = json.loads((build/'beast-luna-replay/loop-static-entry.json').read_text())['counts']
    if list(frozen) != names:
        raise ValueError('Function IDs changed')
    unit = dict(compiler=cmd[0], ir=str(work/'input.ll'), ids={n:i for i,n in enumerate(names)})
    models = estimate([unit], build/'llvm23-check/LLMHotCold.so',
                      {str(i):frozen[n] for i,n in enumerate(names)})
    estimates = {k:{names[int(i)]:n for i,n in d.items()} for k,d in models.items()}
    estimates['uniform'] = dict.fromkeys(names, 1000)
    estimates['luna'] = frozen
    plans = {'control': []}
    for model, counts in estimates.items():
        name = 'profile-count-' + model
        (work/(name+'.json')).write_text(json.dumps({'counts':counts, 'true':{}}))
        plans[name] = []
if 'confirm' in sys.argv:
    plans = {'control': [], 'profile': [], 'profile-luna': chosen, 'profile1': ranked[:1],
             'profile-all': ranked, 'profile-unique': unique, 'profile-count-llvm': ranked[:1],
             'profile-count-uniform': ranked[:1]}
if 'build' in sys.argv:
    post = (work / 'pipeline').read_text()
    for name, ids in plans.items():
        extra = []
        prefix = ''
        env = {**os.environ, 'GUARDED_CALLBACK_IDS': ','.join(map(str,sorted(ids)))}
        if name.startswith('profile'):
            extra = ['-load-pass-plugin=' + str(build/'llvm23-check/LLMHotCold.so')]
            prefix = 'llm-synthetic-profile,'
            env['LLVM_HOT_COLD_PLAN'] = str(build/'beast-luna-replay/loop-static-entry.json')
            if name.startswith('profile-count-'):
                env['LLVM_HOT_COLD_PLAN'] = str(work/(name+'.json'))
        ll = sp.check_output([*args, *extra, '-passes=' + prefix + 'guarded-callback,verify,' + post,
                              '-S', '-o', '-', work/'input.ll'], env=env)
        (work / (name+'.ll')).write_bytes(ll)
        sp.run([cmd[0], '-O3', '-Xclang', '-disable-llvm-passes', '-x', 'ir', '-', '-x', 'none',
                base/'bench/beast/CMakeFiles/beast-bench.dir/__/main.cpp.o','-o',work/name],
               input=ll, check=True)
        print(name,ids,flush=True)
if 'measure' in sys.argv:
    bins = {name: work/name for name in plans}
    bins['O3'] = base/'beast-bench'
    seed = int(os.getenv('SEED', '44'))
    for label in 'ab':
        def run(v,n):
            ms,check = sp.check_output(['taskset','-c','2',bins[v],str(n),base/'inputs'/label],text=True).split()
            return float(ms),check
        n = max(1,round(7500/run('control',100)[0]))
        rows = {v:[] for v in bins}
        rng = random.Random(seed)
        checks = set()
        for _ in range(32):
            for v in rng.sample(list(bins),len(bins)):
                t,c = run(v,n)
                rows[v].append(t)
                checks.add(c)
            if len(checks)!=1:
                raise RuntimeError('checksum mismatch')
        (work/f'{seed}-{label}.json').write_text(json.dumps(dict(ms=rows,repeats=n,checksum=checks.pop()),indent=2))
        pairs = [('unique','luna'), ('profile','profile-luna'), ('profile1','profile-luna'),
                 ('profile3','profile-luna'), ('O3','profile-luna')] if 'repeat' in sys.argv else [('static','luna')]
        pairs += [('top1','luna'),('O3','luna')]
        if 'counts' in sys.argv:
            pairs = [('profile-count-'+ref, 'profile-count-luna') for ref in ('llvm','hybrid','uniform')] + [('O3','profile-count-luna')]
        if 'confirm' in sys.argv:
            pairs = [(v, 'profile-luna') for v in bins if v != 'profile-luna']
        for ref,v in [('control',v) for v in bins]+pairs:
            g=[100*(x/y-1) for x,y in zip(rows[ref],rows[v])]
            print(label,ref,v,round(statistics.median(g),2),sum(x>0 for x in g),flush=True)
