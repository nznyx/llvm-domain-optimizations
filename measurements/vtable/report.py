"""Recompute paired throughput gains from the two rounds of each experiment."""
import json
from pathlib import Path
import random
from statistics import median

here = Path(__file__).parent
print("""# Проверка виртуальных вызовов Beast HTTP с планом Luna

LLVM 23.1.6 без LTO, CPU 2. Использованы один прогноз частот и три вызова
Luna (4, 8, 10). Профили запусков не использовались. Каждая пара серий
включает по 32 раунда на вход в случайном порядке со сверкой результатов.
slot — исходный GuardedCallback, profile — только частоты, O3 — штатный clang.
В каждой строке показана медиана 100 × (время базы / время варианта − 1).
95% интервалы бутстрепа по раундам отражают шум внутри двух серий.
Варианты проверялись последовательно на знакомых входах, это разведочный
эксперимент. Для оценки переносимости нужны другие данные.

| Вариант | Вход | База | Серия 1, % | Серия 2, % | Вместе, % | Интервал 95% |
|---|---|---|---:|---:|---:|---:|""")
for test,seeds in [('vtable',[177,318]),('loop',[529,632]),('cold',[771,883]),
                   ('sparse',[902,953]),('hybrid',[902,953])]:
    for label in 'ab':
        data = [json.loads((here/f'{seed}-{label}.json').read_text()) for seed in seeds]
        assert data[0]['text']==data[1]['text']
        for ref in ('slot','O3','profile'):
            if ref not in data[0]['ms']:
                continue
            samples = []
            for d in data:
                r = d['ms']
                samples.append([100*(t/y-1) for t,y in zip(r[ref],r[test],strict=True)])
            a,b = samples
            rng = random.Random(177)
            boot = sorted(median(rng.choices(a,k=len(a))+rng.choices(b,k=len(b))) for _ in range(5000))
            print(f'| {test} | {label} | {ref} | {median(a):+.2f} | {median(b):+.2f} | '
                  f'{median(a+b):+.2f} | [{boot[125]:+.2f}, {boot[4874]:+.2f}] |')
print("""
Вариант vtable проверяет адрес таблицы у всех трёх вызовов. loop меняет
только обработку поля, для которой LLVM оценивает больше одного вызова
на вход в функцию. cold сохраняет проверку функции и увеличивает вес
прямой ветки со 100 до 2000 при весе запасной ветки 1.

В серии 902 и 953 проверяется формирование профиля с исходной проверкой
адреса функции. sparse сохраняет 52 явные оценки Luna и пропускает 64
отсутствующие. hybrid фиксирует положительные оценки и распространяет
частоты по графу прямых вызовов LLVM. slot заполняет пропуски нулями.
Ни один вариант не показал устойчивого выигрыша на обоих входах.

Для воспроизведения нужны локальные сборки [GuardedCallback](../guarded/README.md).
Из корня запустить следующие команды. run.py перезаписывает JSON замеров.

```bash
cmake --build build/llvm23-check --target GuardedCallback
python3 measurements/guarded/run.py counts
python3 measurements/vtable/run.py
python3 measurements/vtable/report.py
```
""",end="")
