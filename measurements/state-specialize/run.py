"""Static switch specialization. Build all plans before measuring."""
from pathlib import Path
import hashlib
import json
import os
import random
import re
import shlex
import statistics
import subprocess as sp
import sys

here = Path(__file__).resolve().parent
build = here.parents[1] / 'build'
plugins = build / 'llvm23-check'
targets = {'beast':'EE3putE', 'itch':'ProcessMessageE', 'hpack':'nghttp2_hd_inflate_hd_nv',
           'qpack':'nghttp3_qpack_decoder_read_request'}
answers = {v:json.loads((here / (v+'.json')).read_text())['plan'] for v in ['numeric','named']}


def compile_plans():
    if bench == 'beast':
        src = build / 'guarded'
        ir = src/'input.ll'
        cc = shlex.split(json.loads((base/'compile_commands.json').read_text())[0]['command'])[0]
        cc = str(Path(cc).parent / 'clang++')
        link = [cc, str(ld/'CMakeFiles/beast-bench.dir/__/main.cpp.o'), 'OBJECT','-o','OUT']
    else:
        src = build / 'protocol-static' / bench
        units = json.loads((src/'units.json').read_text())
        link = shlex.split((ld/f'CMakeFiles/{bench}-bench.dir/link.txt').read_text())
        for u in units:
            if any(targets[bench] in n for n in u['ids']):
                ir = Path(u['ir'])
                cc = u['compiler']
                link[link.index(u['obj'])] = 'OBJECT'
            else:
                link[link.index(u['obj'])] = str(Path(u['ir']).with_suffix('.empty.o'))
        link[link.index('-o')+1] = 'OUT'
    opt = Path(cc).parent/'opt'
    fn, = [n for n in re.findall(r'^define .*?@([^ (]+)',ir.read_text(),re.M) if targets[bench] in n]
    post = (src/'pipeline').read_text().strip()
    meta = {}
    for name,(choice,percent) in plans.items():
        args = [opt, '-load-pass-plugin='+str(plugins/'StateSpecialize.so')]
        stages = []
        env = {**os.environ,'STATE_FUNCTION':fn,'STATE_CASE':str(choice),'STATE_PERCENT':str(percent)}
        if name.startswith('combined'):
            args += ['-load-pass-plugin='+str(plugins/'LLMHotCold.so'),
                     '-load-pass-plugin='+str(plugins/'GuardedCallback.so')]
            env['LLVM_HOT_COLD_PLAN'] = str(build/'beast-luna-replay/loop-static-entry.json')
            ids = json.loads((here.parent/'guarded/answer.json').read_text())['sites']
            env['GUARDED_CALLBACK_IDS'] = ','.join(map(str,sorted(ids)))
            stages += ['llm-synthetic-profile','guarded-callback']
        tail = ['verify',post]
        if chain and name in ('luna','heuristic','alternative'):
            args.append('-load-pass-plugin='+str(plugins/'StateChain.so'))
            tail += ['state-chain','verify']
        elif choice is not None:
            stages.append('state-specialize')
        result = sp.run([*args,'-passes='+','.join(stages+tail),'-S','-o','-',ir],
                        env=env,capture_output=True)
        if result.returncode:
            raise RuntimeError(result.stderr[:1000])
        if chain and name in ('luna','heuristic','alternative') and b'state-chain case' not in result.stderr:
            raise RuntimeError('transition not applied')
        obj = work/(name+'.o')
        sp.run([cc,'-O3','-Xclang','-disable-llvm-passes','-x','ir','-','-c','-o',obj],
               input=result.stdout,check=True)
        sp.run([{'OBJECT':obj,'OUT':work/name}.get(x,x) for x in link],cwd=ld,check=True)
        text = sp.check_output(['objcopy','-O','binary','--only-section=.text',work/name,'/dev/stdout'])
        meta[name] = [result.stderr.decode().strip(),hashlib.sha256(text).hexdigest(),len(text)]
        print(bench,name,meta[name][0],meta[name][1][:7],len(text),flush=True)
    (work/('matched-meta.json' if matched else 'meta.json')).write_text(json.dumps(meta,indent=2))


def measure():
    bins = {name:work/name for name in plans}
    bins['O3'] = base/'beast-bench' if bench=='beast' else src_base/'O3'
    for label in 'ab':
        def run(v,n):
            ms,c = sp.check_output(['taskset','-c','2',bins[v],str(n),base/'inputs'/label],text=True).split()
            return float(ms),c
        n = max(1,round(550/run('control',10)[0]))
        rows = {v:[] for v in bins}
        rng = random.Random(int(os.environ.get('CHAIN_SEED','72')) if chain else (91 if matched else 72))
        checks = set()
        for _ in range(32):
            for v in rng.sample(list(bins),len(bins)):
                t,c = run(v,n)
                rows[v].append(t)
                checks.add(c)
            if len(checks)!=1:
                raise RuntimeError('output mismatch')
        (work/(('matched-' if matched else '')+label+'.json')).write_text(json.dumps(dict(ms=rows,repeats=n,checksum=checks.pop()),indent=2))
        extra = [('auto-weight','weighted'), ('O3','weighted')] if matched else [('auto','named'),('O3','named')]
        if chain:
            extra = [('heuristic','luna'), ('weighted','luna'), ('O3','luna')]
        for ref,v in [('control',v) for v in bins]+extra:
            gains = [100*(t/y-1) for t,y in zip(rows[ref],rows[v])]
            print(bench,label,ref,v,round(statistics.median(gains),2),sum(x>0 for x in gains),flush=True)


chain = sys.argv[1].startswith('chain-')
matched = sys.argv[1].startswith('matched-')
for bench in sys.argv[2:] or (['hpack','qpack'] if chain else targets):
    src_base = build/'protocol-static'/bench
    base = build/'23.1.6-native'/bench/('O3-none' if bench=='beast' else 'O3-transition-split')
    ld = base/'bench'/bench
    work = build/('chain' if chain else 'state-specialize')/bench
    work.mkdir(parents=True,exist_ok=True)
    pred = answers['named'][bench]
    plans = {'control':(None,0),'auto':('auto',99),'numeric':(answers['numeric'][bench]['case'],99),
             'named':(pred['case'],99),'weighted':(pred['case'],pred['percent'])}
    if bench=='beast':
        plans.update(combined=(None,0),combined_state=(pred['case'],99))
    if matched:
        plans = {'control':(None,0),'auto-weight':('auto',pred['percent']),
                 'weighted':(pred['case'],pred['percent']),'neutral':(pred['case'],50)}
    if chain:
        selection = json.loads((here.parent/'state-chain/answer.json').read_text())['plan'][bench]['case']
        plans = dict(control=(None,0), weighted=plans['weighted'], heuristic=('auto',0), luna=(selection,0))
        if bench == 'qpack':
            plans['alternative'] = (9,0)
        elif os.environ.get('CHAIN_GUARD_CONTROL'):
            plans['alternative'] = (3,0)
    {'build':compile_plans,'measure':measure}[sys.argv[1].removeprefix('matched-').removeprefix('chain-')]()
