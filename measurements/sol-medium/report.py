"""Median paired throughput ratios with 95% bootstrap intervals."""
import json
from pathlib import Path
import random
from statistics import median

here = Path(__file__).resolve().parent
print("""# Sol medium и Luna на Beast и FIX

LLVM 23.1.6, O3 без LTO, CPU 2. По 48 раундов на каждом входе, порядок
случайный (seed 622). Медиана 100 × (время базы / время варианта − 1).
В скобках 95% интервал бутстрепа по раундам. Он оценивает разброс времени
при одном фиксированном плане на модель. Сравнение с control сохраняет
конвейер opt и отключает подсказки. Варианты calls добавляют GuardedCallback.

| Парсер | Вариант | База | A, % | B, % |
|---|---|---|---:|---:|""")
for bench in ('beast','fix'):
    data = [json.loads((here/f'{bench}-{label}.json').read_text()) for label in 'ab']
    assert data[0]['text']==data[1]['text']
    for suffix in (['','-calls'] if bench=='beast' else ['']):
        luna,sol = 'luna'+suffix,'sol'+suffix
        for v,ref in [(luna,'O3'),(sol,'O3'),(luna,'control'),(sol,'control'),(sol,luna)]:
            row = [bench,v,ref]
            for d in data:
                if d['text'][v]==d['text'][ref]:
                    row.append('одинаковая .text')
                    continue
                rows = d['ms']
                g = [100*(t/y-1) for t,y in zip(rows[ref],rows[v],strict=True)]
                rng = random.Random(123)
                samples = sorted(median(rng.choices(g,k=len(g))) for _ in range(5000))
                row.append(f'{median(g):+.2f} [{samples[125]:+.2f}, {samples[4874]:+.2f}]')
            print('| '+' | '.join(row)+' |')
print("""
Использованы сохранённые ответы gpt-6-luna с настройками по умолчанию.
Для gpt-6.2-sol в пяти запросах указан reasoning_effort=medium. Сервер
вернул имя модели, отдельного подтверждения уровня рассуждений нет.
Обе модели получили код драйвера, статический граф и одинаковые инструкции.
Второй запрос использует собственный анализ каждой модели. Как и в предыдущих
замерах, используем только частоты входа в функции, пропуски равны нулю.
Для Beast обе модели выбрали одни и те же вызовы 10, 8, 4. На FIX оценки
частот функций 7 и 8 различаются, но секции .text совпадают.

Sol израсходовала 24 409 токенов за 90,92 с, Luna ранее израсходовала
23 685 токенов. Сопоставимых данных о времени ответа Luna нет.
Контрольные суммы внутри каждой серии совпали. При повторной сборке
Luna проверяется совпадение .text с предыдущими бинарниками.

Нужны локальные сборки из [GuardedCallback](../guarded/README.md)
и [статического профиля](../protocol-static/README.md). Для воспроизведения
по сохранённым планам запустить run.py и затем report.py. Скрипт ask.py
обращается к локальному API с OPENAI_API_KEY и сохраняет ответы в
build/sol-medium, повторно используя кэш. Для замены планов надо скопировать
файлы ответов из этого каталога в measurements/sol-medium.
""",end="")
