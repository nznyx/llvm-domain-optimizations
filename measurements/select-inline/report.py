"""Median paired throughput gains and bootstrap intervals for frozen plans."""
from pathlib import Path
import json
import random
from statistics import median

for bench in ('fix', 'itch', 'hpack', 'qpack', 'beast'):
    folder = Path(__file__).parent / bench
    hashes = json.loads((folder / 'build.json').read_text())['text']
    for label in 'ab':
        rows = json.loads((folder / (label + '.json')).read_text())['ms']
        print(bench, label, end=' ')
        for ref, test in [('base', 'static'), ('base', 'luna'), ('static', 'luna'), ('random', 'luna')]:
            if hashes[ref] == hashes[test]:
                print(f'{test}/{ref}: identical', end=' ')
                continue
            rng = random.Random(44)
            g = [100*(t/y-1) for t,y in zip(rows[ref], rows[test], strict=True)]
            samples = sorted(median(rng.choices(g, k=len(g))) for _ in range(5000))
            print(f'{test}/{ref}: {median(g):+.2f} [{samples[125]:+.2f},{samples[4874]:+.2f}]', end=' ')
        print()
