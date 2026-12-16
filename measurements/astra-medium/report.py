"""Generate the three-model comparison from stored API usage and paired timings."""
from pathlib import Path
import json
import random
from statistics import median

here = Path(__file__).resolve().parent
models = ('luna','sol','astra')


def read(path):
    return json.loads(path.read_text())


def estimate(d,v,ref):
    if d['text'][v]==d['text'][ref]:
        return 'одинаковая .text'
    rows = d['ms']
    ratios = [100*(t/y-1) for t,y in zip(rows[ref],rows[v],strict=True)]
    assert len(ratios)==48
    rng = random.Random(123)
    samples = sorted(median(rng.choices(ratios,k=len(ratios))) for _ in range(5000))
    return f'{median(ratios):+.2f} [{samples[125]:+.2f}, {samples[4874]:+.2f}]'


print("""# GPT-6 Luna, GPT-6.2 Sol и GPT-6.3 Astra

LLVM 23.1.6 без LTO, CPU 2. По 48 раундов на каждом входе, порядок
случайный (seed 622), контрольные суммы проверены внутри каждой серии.
Медиана 100 × (время базы / время варианта − 1), в процентах. В скобках
95% интервалы бутстрепа по раундам. Они отражают разброс времени при одном
фиксированном плане на модель. Сравнение с control сохраняет конвейер opt
и отключает подсказки. Варианты calls добавляют GuardedCallback.

| Парсер | Вариант | База | A, % | B, % |
|---|---|---|---:|---:|""")
for bench in ('beast','fix'):
    data = [read(here/f'{bench}-{label}.json') for label in 'ab']
    assert data[0]['text']==data[1]['text']
    for suffix in (['','-calls'] if bench=='beast' else ['']):
        variants = [m+suffix for m in models]
        for v,ref in ([(v,r) for r in ('O3','control') for v in variants] +
                      [(variants[-1],r) for r in variants[:-1]]):
            print('| '+' | '.join([bench,v,ref]+[estimate(d,v,ref) for d in data])+' |')

print("""
## Расход за пять запросов

| Модель | Beast | FIX | Всего | Суммарное время API, с | Вызовы Beast |
|---|---:|---:|---:|---:|---|""")
for model in models:
    costs = {}
    seconds = 0
    for bench in ('beast','fix'):
        costs[bench] = 0
        for stage in ['analysis','prediction']+(['sites'] if bench=='beast' else []):
            if model=='luna':
                src = here.parent/('beast-luna/loop-static' if bench=='beast' else 'protocol-static/fix')
                if stage=='sites':
                    answer = read(here.parent/'guarded/answer.json')
                    usage = answer['usage']
                else:
                    usage = read(src/f'{stage}-usage.json')
            else:
                record = read(here.parent/(model+'-medium')/f'{bench}-{stage}.json')
                assert record['model']==record['requested']
                usage = record['usage']
                seconds += record['seconds']
                if stage=='sites':
                    answer = record['answer']
            costs[bench] += usage['total_tokens']
    print(f"| {model} | {costs['beast']} | {costs['fix']} | {sum(costs.values())} | "
          f"{round(seconds,2) if seconds else 'нет данных'} | {sorted(answer['sites'])} |")

print("""
Использованы сохранённые планы Luna (настройки по умолчанию) и Sol,
а также новый ответ Astra. В запросах Sol и Astra указан reasoning_effort=medium.
Сервер подтвердил названия моделей без отдельного подтверждения уровня.
В первом запросе даны код драйвера и граф прямых вызовов. Во втором каждая
модель получает свой анализ и один и тот же граф с ветвлениями. Для сборки
берутся частоты функций, пропуски равны нулю. Веса ветвей отключены.
Третий запрос на Beast выбирает до трёх вызовов. Профили запусков, входы
и замеры моделям не передавались.

Для повтора нужны [сборки Beast и FIX](../sol-medium/README.md).
Из корня репозитория запустить следующие команды.

```bash
python3 measurements/sol-medium/run.py --astra
python3 measurements/astra-medium/report.py
```

Команда run.py перезаписывает JSON замеров в этом каталоге и проверяет
совпадение секций .text Luna и Sol с предыдущей серией. Для нового запроса
служит measurements/sol-medium/ask.py --model gpt-6.3-astra с OPENAI_API_KEY.
Кэш запросов и ответов находится в build/astra-medium. Оттуда пять файлов
ответов скопированы в этот каталог для автономной сборки.
""",end="")
