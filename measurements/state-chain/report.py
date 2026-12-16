"""Paired throughput gains, with bootstrap intervals over shuffled rounds."""
import json
from pathlib import Path
import random
from statistics import median

for bench in ('hpack','qpack','hpack-repeat'):
    folder = Path(__file__).parent / bench
    meta = json.loads((folder/'meta.json').read_text())
    for label in 'ab':
        rows = json.loads((folder/(label+'.json')).read_text())['ms']
        for ref in rows:
            if ref == 'luna':
                continue
            if ref in meta and meta[ref][1] == meta['luna'][1]:
                print(bench,label,ref,'identical text')
                continue
            g = [100*(t/y-1) for t,y in zip(rows[ref], rows['luna'], strict=True)]
            rng = random.Random(123)
            samples = sorted(median(rng.choices(g,k=len(g))) for _ in range(5000))
            print(bench,label,ref,f'{median(g):+.2f} [{samples[125]:+.2f},{samples[4874]:+.2f}]',
                  sum(v > 0 for v in g))
