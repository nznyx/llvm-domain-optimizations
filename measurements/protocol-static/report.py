"""Median paired throughput gains on the frozen runs."""
import json
from pathlib import Path
from statistics import median

for bench in ('fix', 'itch', 'hpack', 'qpack'):
    for label in 'ab':
        rows = json.loads((Path(__file__).parent / bench / (label + '.json')).read_text())['ms']
        print(bench, label, end=' ')
        for ref, test in [('O3','empty'), ('O3','entry'), ('empty','entry'), ('O3','full')]:
            ratios = [100 * (x / y - 1) for x, y in zip(rows[ref], rows[test], strict=True)]
            print(f'{test}/{ref} {median(ratios):+.2f}% ({sum(r > 0 for r in ratios)}/32)', end=' ')
        print()

for bench in ('fix', 'itch', 'hpack', 'qpack'):
    for label in 'ab':
        rows = json.loads((Path(__file__).parent / bench / f'sparse-{label}.json').read_text())['ms']
        print(bench, label, end=' ')
        for ref in ('empty', 'entry'):
            ratios = [100 * (x / y - 1) for x, y in zip(rows[ref], rows['sparse'], strict=True)]
            print(f'sparse/{ref} {median(ratios):+.2f}% ({sum(r > 0 for r in ratios)}/32)', end=' ')
        print()

for bench in ('fix', 'itch', 'hpack', 'qpack'):
    for label in 'ab':
        rows = json.loads((Path(__file__).parent / bench / f'hybrid-{label}.json').read_text())['ms']
        print(bench, label, end=' ')
        for ref, test in [('empty','entry'), ('empty','llvm'), ('empty','hybrid'),
                          ('O3','hybrid'), ('entry','hybrid'), ('llvm','hybrid')]:
            ratios = [100 * (x / y - 1) for x, y in zip(rows[ref], rows[test], strict=True)]
            print(f'{test}/{ref} {median(ratios):+.2f}% ({sum(r > 0 for r in ratios)}/32)', end=' ')
        print()
