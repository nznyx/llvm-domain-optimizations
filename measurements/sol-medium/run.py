"""Rebuild the models from fixed predictions before measuring paired rounds."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess as sp
from statistics import median

here = Path(__file__).resolve().parent
build = here.parents[1]/'build'
parser = argparse.ArgumentParser()
parser.add_argument('--astra',action='store_true',help='Include Astra and write a separate three-model series')
astra = parser.parse_args().astra
models = ('luna','sol','astra') if astra else ('luna','sol')
output = here.parent/'astra-medium' if astra else here
work = build/output.name
work.mkdir(exist_ok=True)
plugins = build/'llvm23-check'
tools = Path(sp.check_output(['llvm-config-23','--bindir'],text=True).strip())


def read(path):
    return json.loads(path.read_text())


def digest(path):
    code = sp.check_output(['objcopy','-O','binary','--only-section=.text',path,'/dev/stdout'])
    return hashlib.sha256(code).hexdigest()


def compile_plans(bench):
    beast = bench == 'beast'
    src = build/('guarded' if beast else 'protocol-static/fix')
    base = build/'23.1.6-native'/bench/('O3-none' if beast else 'O3-transition-split')
    ir = src/('input.ll' if beast else 'benchmark.cpp.ll')
    names = re.findall(r'^define .*?@([^ (]+)',ir.read_text(),re.M)
    luna = here.parent/('beast-luna/loop-static' if beast else 'protocol-static/fix')
    bins = {'O3':base/'beast-bench' if beast else src/'O3','control':src/('control' if beast else 'empty')}
    if beast:
        assert names == list(read(here.parent/'beast-luna/code-only/static.json')['counts'])
        sites = read(src/'sites.json')
        assert [[i,s['caller'],s['method']] for i,s in enumerate(sites)] == json.loads(
            read(here.parent/'guarded/request.json')['messages'][1]['content'])['calls']
    else:
        assert hashlib.sha256((src/'graph.json').read_bytes()).hexdigest()==(luna/'graph.sha256').read_text().strip()
        assert {n:i for i,n in enumerate(names)} == read(src/'units.json')[0]['ids']
    for model in models:
        answers = here.parent/(model+'-medium')
        pred = (read(luna/'prediction.json') if model=='luna' else read(answers/f'{bench}-prediction.json')['answer'])
        counts = pred['counts']
        assert all(k in set(map(str,range(len(names)))) and type(v)==int and 0<=v<2**32 for k,v in counts.items())
        plan = work/f'{bench}-{model}-plan.json'
        plan.write_text(json.dumps({'counts':{n:counts.get(str(i),0) for i,n in enumerate(names)},'true':{}}))
        variants = {model:[]}
        if beast:
            variants[model+'-calls'] = (read(here.parent/'guarded/answer.json') if model=='luna'
                                        else read(answers/'beast-sites.json')['answer'])['sites']
        for variant,ids in variants.items():
            assert len(set(ids))==len(ids)<=3 and all(type(i)==int and 0<=i<len(sites) and sites[i]['available'] for i in ids)
            exe = work/f'{bench}-{variant}'
            args = [tools/'opt','-load-pass-plugin='+str(plugins/'LLMHotCold.so')]
            passes = ['llm-synthetic-profile']
            if beast:
                args.extend(['-load-pass-plugin='+str(plugins/'GuardedCallback.so'),'-S'])
                passes.append('guarded-callback')
            passes.extend(['verify',(src/'pipeline').read_text().strip()])
            buf = sp.check_output([*args,'-passes='+','.join(passes),'-o','-',ir],
                env={**os.environ,'LLVM_HOT_COLD_PLAN':str(plan),'GUARDED_CALLBACK_IDS':','.join(map(str,sorted(ids)))})
            main = base/f'bench/{bench}/CMakeFiles/{bench}-bench.dir/__/main.cpp.o'
            cc = [tools/'clang++','-O3','-Xclang','-disable-llvm-passes','-x','ir']
            if beast:
                sp.run([*cc,'-','-x','none',main,'-o',exe],input=buf,check=True)
            else:
                obj = exe.with_suffix('.o')
                sp.run([*cc,'-c','-','-o',obj],input=buf,check=True)
                sp.run([tools/'clang++',main,obj,'-o',exe],check=True)
            bins[variant] = exe
            if model=='luna':
                old = src/(('profile-luna' if ids else 'profile') if beast else 'entry')
                assert digest(exe)==digest(old), 'Luna replay changed'
            if astra and model!='astra':
                assert digest(exe)==read(here/f'{bench}-a.json')['text'][variant], 'replay changed'
            print(bench,variant,ids,digest(exe)[:10],flush=True)
    return bins,base/'inputs'


def measure(bench,bins,inputs):
    hashes = {v:digest(p) for v,p in bins.items()}
    for label in 'ab':
        def run(v,n):
            ms,c = sp.check_output(['taskset','-c','2',bins[v],str(n),inputs/label],text=True).split()
            return float(ms),c
        n = max(1,round(550/run('O3',10)[0]))
        rows = {v:[] for v in bins}
        rng = random.Random(622)
        checks = set()
        for _ in range(48):
            for v in rng.sample(list(bins),len(bins)):
                t,c = run(v,n)
                rows[v].append(t)
                checks.add(c)
            if len(checks)!=1:
                raise RuntimeError('output mismatch')
        (output/f'{bench}-{label}.json').write_text(json.dumps(dict(ms=rows,text=hashes,repeats=n,
            checksum=checks.pop()),indent=2))
        print(bench,label,{k:round(median(100*(x/y-1) for x,y in zip(rows['O3'],r)),2)
                           for k,r in rows.items()},flush=True)


plans = {b:compile_plans(b) for b in ('beast','fix')}
for b,args in plans.items():
    measure(b,*args)
