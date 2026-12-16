"""Re-link the frozen decisions, replacing rejected modules with O3 objects."""
import os
from run import root, here, benches, json, shlex, sp, random, statistics, sys

keep = json.loads((here / 'review.json').read_text())['keep']
for bench in sys.argv[1:] or benches:
    work = root / 'build/select-late' / bench
    base = root / 'build/23.1.6-native' / bench / 'O3-transition-split'
    ld = base / 'bench' / bench
    link = shlex.split((ld / f'CMakeFiles/{bench}-bench.dir/link.txt').read_text())
    choices = json.loads((work / 'build.json').read_text())['choices']
    changed = False
    for name, obj, *_ in json.loads((work / 'units.json').read_text()):
        use = bool(choices[name]['static'])
        changed |= use and name not in keep[bench]
        variant = 'static' if use and name in keep[bench] else 'base'
        link[link.index(obj)] = str(work / (name + '.' + variant + '.o'))
    if not changed:
        continue
    link[link.index('-o') + 1] = str(work / 'review')
    sp.run(link,cwd=ld,check=True)
    for label in 'ab':
        ref = json.loads((work / (label + '.json')).read_text())
        rows = {v: [] for v in ['base','static','review']}
        seed = int(os.getenv('REVIEW_SEED', '29'))
        rng = random.Random(seed)
        for _ in range(32):
            for v in rng.sample(list(rows), len(rows)):
                t,c = sp.check_output(['taskset','-c','2',work/v,str(ref['repeats']),base/'inputs'/label],
                                      text=True).split()
                if c != ref['checksum']:
                    raise ValueError('checksum mismatch')
                rows[v].append(float(t))
        (work / (('review-' if seed == 29 else f'review-{seed}-') + label + '.json')).write_text(json.dumps(rows, indent=2))
        for v in ['base','static']:
            gains = [100*(t/y-1) for t,y in zip(rows[v],rows['review'])]
            print(bench, label, v, round(statistics.median(gains),2),sum(x>0 for x in gains),flush=True)
