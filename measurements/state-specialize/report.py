"""Recompute paired median throughput gains and timing intervals."""
import json
from pathlib import Path
import random
from statistics import median

for bench in ['beast','itch','hpack','qpack']:
    folder = Path(__file__).parent / bench
    for prefix in ([''] if bench=='beast' else ['', 'matched-']):
        meta = json.loads((folder/(prefix+'meta.json')).read_text())
        for label in 'ab':
            rows = json.loads((folder/(prefix+label+'.json')).read_text())['ms']
            pairs = [('control','auto'),('control','named'),('control','weighted'),
                     ('auto','named'),('O3','named'),('O3','weighted')]
            if bench == 'beast':
                pairs += [('combined','combined_state'),('O3','combined_state')]
            if prefix:
                pairs = [('auto-weight','weighted'),('control','weighted'),('O3','weighted'),('neutral','weighted')]
            for ref,test in pairs:
                if ref in meta and meta[ref][1] == meta[test][1]:
                    print(prefix+bench,label,test,ref,'identical text')
                    continue
                g = [100*(t/y-1) for t,y in zip(rows[ref], rows[test], strict=True)]
                rng = random.Random(123)
                samples = sorted(median(rng.choices(g,k=len(g))) for _ in range(5000))
                print(prefix+bench,label,test,ref,f'{median(g):+.2f} [{samples[125]:+.2f},{samples[4874]:+.2f}]',
                      sum(v > 0 for v in g))
