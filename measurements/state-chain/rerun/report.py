"""Summarize fresh paired rounds, keeping calibration local to each series."""
import json
from pathlib import Path
import random
from statistics import median

root = Path(__file__).resolve().parent
print("""# Повторный замер StateChain

LLVM 23.1.6, CPU 2, два порядка запуска (317 и 541), по 32 раунда.
Для каждой пары вычисляем 100 × (время базы / время StateChain с Luna − 1).
Показаны медианы в процентах. Интервал 95% получен бутстрэпом пар внутри
каждой серии и отражает разброс на этой машине. Положительные значения
означают ускорение. Контрольные суммы сверяются внутри каждой серии.

| Вход | База | 317 | 541 | Все раунды | Интервал 95% | Побед из 64 |
|---|---|---:|---:|---:|---:|---:|""")
for bench in ('hpack','qpack'):
    dirs = [root/seed/bench for seed in ('317','541')]
    meta = [json.loads((d/'meta.json').read_text()) for d in dirs]
    assert meta[0] == meta[1]
    for label in 'ab':
        name = f'{bench.upper()} {label.upper()}'
        rows = [json.loads((d/(label+'.json')).read_text())['ms'] for d in dirs]
        for ref in ('O3','control','weighted','heuristic'):
            if ref in meta[0] and meta[0][ref][1] == meta[0]['luna'][1]:
                print(f'| {name} | {ref} | — | — | совпадает .text | — | — |')
                continue
            series = [[100*(t/y-1) for t,y in zip(r[ref],r['luna'],strict=True)] for r in rows]
            assert all(len(s)==32 for s in series)
            gains = series[0]+series[1]
            rng = random.Random(72)
            samples = sorted(median(rng.choices(series[0],k=32)+rng.choices(series[1],k=32))
                             for _ in range(5000))
            print(f'| {name} | {ref} | {median(series[0]):+.2f} | {median(series[1]):+.2f} | '
                  f'{median(gains):+.2f} | [{samples[125]:+.2f}, {samples[4874]:+.2f}] | '
                  f'{sum(g>0 for g in gains)} |')
print("""
control использует тот же конвейер opt без StateChain. weighted обозначает
StateSpecialize с весами Luna. heuristic применяет StateChain с выбором по
числу прямых записей состояния. [Методика и команды сборки](../README.md).
Для каждой серии запускали chain-measure с соответствующим CHAIN_SEED.
""",end="")
