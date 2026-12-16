"""Report frozen paired medians with bootstrap intervals over timing rounds."""
from pathlib import Path
import json
import random
from statistics import median

for seed in (44,83,122,159):
    for label in 'ab':
        rows = json.loads((Path(__file__).parent / f'{seed}-{label}.json').read_text())['ms']
        pairs = [('control','top1'), ('control','luna'), ('O3','luna'), ('top1','luna')]
        if seed == 44:
            pairs.extend([('static','luna'), ('all','luna')])
        elif seed == 83:
            pairs.extend([('unique','luna'), ('O3','profile'), ('O3','profile-luna'),
                          ('profile','profile-luna'), ('profile1','profile-luna'),
                          ('profile3','profile-luna')])
        elif seed == 122:
            pairs = [('control',v) for v in rows if v.startswith('profile')]
            pairs += [(v, 'profile-count-luna') for v in rows if v != 'profile-count-luna']
        else:
            pairs = [(v, 'profile-luna') for v in rows if v != 'profile-luna']
        for ref, test in pairs:
            g = [100*(t/y-1) for t,y in zip(rows[ref], rows[test], strict=True)]
            rng = random.Random(123)
            samples = sorted(median(rng.choices(g, k=len(g))) for _ in range(5000))
            print(seed,label,test,ref, f'{median(g):+.2f} [{samples[125]:+.2f},{samples[4874]:+.2f}]',
                  sum(x>0 for x in g))
