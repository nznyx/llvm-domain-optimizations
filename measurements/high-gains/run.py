"""Re-time existing LLVM 23.1.6 binaries with frozen plans on CPU 2."""
import hashlib
import json
from pathlib import Path
import random
from statistics import median
import subprocess as sp
import sys

here = Path(__file__).resolve().parent
build = here.parents[1]/'build'
native = build/'23.1.6-native'
for bench in sys.argv[1:] or ['beast','fix','cmake','jq','jansson','libconfig','graphviz']:
    base = native/bench
    def exe(folder):
        return base/folder/(bench+'-bench')
    bins = {'O3':exe('O3-none')}
    inputs = base/'O3-none'/'inputs'
    if bench == 'beast':
        bins.update({v:build/'guarded'/v for v in ['control','profile','profile-luna','profile-count-llvm']})
        bins['PGO'] = exe('PGO-none')
        bins['ParserHotInline'] = exe('O3-parser-hot-inline')
    elif bench == 'fix':
        inputs = base/'O3-transition-split'/'inputs'
        bins = {v:build/'protocol-static/fix'/v for v in ['O3','empty','entry','hybrid','llvm']}
        bins['inline'] = build/'select-late/fix/luna'
        assert (build/'select-late/fix/base').read_bytes() == bins['O3'].read_bytes() or sp.check_output(['objcopy','-O','binary','--only-section=.text',build/'select-late/fix/base','/dev/stdout']) == sp.check_output(['objcopy','-O','binary','--only-section=.text',bins['O3'],'/dev/stdout'])
    elif bench == 'jansson':
        bins['ParserHotInline'] = exe('O3-parser-hot-inline')
    else:
        bins['TransitionSplit'] = exe('O3-transition-split')
    digest = {k:hashlib.sha256(v.read_bytes()).hexdigest() for k,v in bins.items()}
    for label in 'ab':
        data = inputs/label
        def run(v,n):
            ms,c = sp.check_output(['taskset','-c','2',bins[v],str(n),data],text=True).split()
            return float(ms),c
        n = max(1,round(10*55/run('O3',10)[0]))
        checks = set()
        rows = {k:[] for k in bins}
        rng = random.Random(831)
        for i in range(32):
            for v in rng.sample(list(bins),len(bins)):
                t,c = run(v,n)
                rows[v].append(t)
                checks.add(c)
            if len(checks)!=1:
                raise RuntimeError('output mismatch')
        (here/f'{bench}-{label}.json').write_text(json.dumps(dict(ms=rows,sha256=digest,
            input_sha256=hashlib.sha256(data.read_bytes()).hexdigest(),repeats=n,checksum=checks.pop()),indent=2))
        print(bench,label,{k:round(median(100*(x/y-1) for x,y in zip(rows['O3'],r)),2) for k,r in rows.items()},flush=True)
