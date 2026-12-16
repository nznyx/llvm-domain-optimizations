"""Compare vtable and slot guards on the frozen Beast Luna plan."""
import hashlib
import json
import os
from pathlib import Path
import random
from statistics import median
import subprocess as sp
import sys

here = Path(__file__).resolve().parent
build = here.parents[1]/'build'
src = build/'guarded'
base = build/'23.1.6-native/beast/O3-none'
work = build/'vtable'
work.mkdir(exist_ok=True)
tools = Path(sp.check_output(['llvm-config-23','--bindir'],text=True).strip())
plugins = build/'llvm23-check'
ids = json.loads((here.parent/'guarded/answer.json').read_text())['sites']
env = {**os.environ,'GUARDED_CALLBACK_IDS':','.join(map(str,sorted(ids))),
       'LLVM_HOT_COLD_PLAN':str(build/'beast-luna-replay/loop-static-entry.json')}
bins = {'O3':base/'beast-bench','profile':src/'profile'}
hashes = {}
prediction = json.loads((here.parent/'beast-luna/loop-static/prediction.json').read_text())['counts']
original = json.loads(Path(env['LLVM_HOT_COLD_PLAN']).read_text())['counts']
assert all(n==prediction.get(str(i),0) for i,n in enumerate(original.values()))
sparse = {key:n for i,(key,n) in enumerate(original.items()) if str(i) in prediction}
(work/'sparse.json').write_text(json.dumps({'counts':sparse,'true':{}}))
for name,stage in [('sparse','guarded-callback'),('hybrid','guarded-callback'),('slot','guarded-callback'),('vtable','guarded-callback-vtable'),
                   ('loop','guarded-callback-loop-vtable'), ('cold','guarded-callback-cold')]:
    plan = {'sparse':work/'sparse.json','hybrid':src/'profile-count-hybrid.json'}.get(name,env['LLVM_HOT_COLD_PLAN'])
    current = {**env,'LLVM_HOT_COLD_PLAN':str(plan)}
    exe = work/name
    args = [tools/'opt',*[f'-load-pass-plugin={plugins}/{p}.so' for p in ('LLMHotCold','GuardedCallback')],
            '-S','-o','-',src/'input.ll']
    prefix = 'llm-synthetic-profile,'+stage+',verify'
    if name in ('vtable','loop'):
        preview = sp.check_output([*args,'-passes='+prefix],env=current,text=True)
        checks = [line for line in preview.splitlines() if 'icmp eq ptr' in line and '@_ZTV' in line]
        assert len(checks)==(1 if name=='loop' else len(ids)) and all('inrange' not in line for line in checks)
    ir = sp.check_output([*args,'-passes='+prefix+','+(src/'pipeline').read_text().strip()+',verify'],env=current)
    (work/(name+'.ll')).write_bytes(ir)
    sp.run([tools/'clang++','-O3','-Xclang','-disable-llvm-passes','-x','ir','-','-x','none',
            base/'bench/beast/CMakeFiles/beast-bench.dir/__/main.cpp.o','-o',exe],input=ir,check=True)
    bins[name] = exe
for name,exe in bins.items():
    text = sp.check_output(['objcopy','-O','binary','--only-section=.text',exe,'/dev/stdout'])
    hashes[name] = hashlib.sha256(text).hexdigest()
    print(name,len(text),hashes[name][:10],flush=True)
assert hashes['slot']==json.loads((here.parent/'astra-medium/beast-a.json').read_text())['text']['luna-calls']
if sys.argv[1:] == ['--verify']:
    for path in here.glob('[0-9]*-?.json'):
        for key,digest in json.loads(path.read_text())['text'].items():
            assert hashes[key]==digest, (path,key)
    sys.exit(0)
for seed in map(int,sys.argv[1:] or ['177','318','529','632','771','883','902','953']):
    target = 'vtable' if seed in (177,318) else 'loop' if seed in (529,632) else 'cold'
    active = ['O3','profile','slot',target]
    if target=='loop':
        active.insert(3,'vtable')
    if seed in (902,953):
        target = 'hybrid'
        active = ['O3','slot','sparse','hybrid']
    for label in 'ab':
        def run(v,n):
            ms,c = sp.check_output(['taskset','-c','2',bins[v],str(n),base/'inputs'/label],text=True).split()
            return float(ms),c
        n = max(1,round(550/run('O3',10)[0]))
        rows = {v:[] for v in active}
        rng = random.Random(seed)
        checks = set()
        for _ in range(32):
            for v in rng.sample(active,len(active)):
                t,c = run(v,n)
                rows[v].append(t)
                checks.add(c)
            if len(checks)!=1:
                raise RuntimeError('output mismatch')
        (here/f'{seed}-{label}.json').write_text(json.dumps(dict(ms=rows,text={k:hashes[k] for k in active},repeats=n,
            checksum=checks.pop()),indent=2))
        print(seed,label,{k:round(median(100*(x/y-1) for x,y in zip(r,rows[target])),2)
                          for k,r in rows.items()},flush=True)
