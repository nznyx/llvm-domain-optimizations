"""Summarize paired rounds with bootstrap intervals."""
import json
from pathlib import Path
import random
from statistics import median

here = Path(__file__).resolve().parent
print("""# Повторные замеры на задачах с прежним ускорением выше 10%

LLVM 23.1.6 без LTO. По 32 раунда на CPU 2, случайный порядок с seed 831.
В ячейках медиана 100 × (время базы / время варианта − 1) и 95% интервал
бутстрепа по раундам в процентах. База O3 собрана clang. Проверены контрольные
суммы. Использованы сохранённые бинарники и решения моделей. В JSON есть
SHA-256 бинарников и входов. Выборка специально включает прошлые удачные
результаты и не характеризует среднее ускорение на всех парсерах.

| Бенчмарк | Вариант | База | A | B |
|---|---|---|---:|---:|""")
for path in sorted(here.glob('*-a.json')):
    bench = path.stem[:-2]
    data = [json.loads((here/f'{bench}-{label}.json').read_text()) for label in 'ab']
    assert data[0]['sha256']==data[1]['sha256']
    pairs = [(v,'O3') for v in data[0]['ms'] if v!='O3']
    if bench=='beast':
        pairs += [('profile-luna',v) for v in ('control','profile','profile-count-llvm')]
    if bench=='fix':
        pairs += [('entry','empty'),('hybrid','llvm')]
    for test,ref in pairs:
        row = [bench,test,ref]
        for d in data:
            t = d['ms']
            gain = [100*(x/y-1) for x,y in zip(t[ref],t[test],strict=True)]
            rng = random.Random(101)
            samples = sorted(median(rng.choices(gain,k=len(gain))) for _ in range(5000))
            row.append(f'{median(gain):+.2f} [{samples[125]:+.2f}, {samples[4874]:+.2f}]')
        print('| '+' | '.join(row)+' |')
print("""
На Beast profile задаёт статические частоты Luna, profile-luna дополнительно
специализирует три вызова. profile-count-llvm использует статические частоты
LLVM и один вызов. Бюджет у этих стратегий разный. control и empty используют
соответствующий конвейер opt без подсказок. На FIX entry задаёт частоты Luna,
hybrid дополняет их статическим анализом, llvm использует только анализ LLVM,
inline применяет ParserSelectInline. PGO использует тренировочный профиль.

Для повторения нужны локальные сборки из [GuardedCallback](../guarded/README.md),
[статического профиля](../protocol-static/README.md), [инлайнинга](../select-inline/README.md)
и соответствующие сборки bench/run. Запустить run.py из этого каталога,
затем report.py. По умолчанию run.py перезаписывает JSON замеров.
""",end="")
