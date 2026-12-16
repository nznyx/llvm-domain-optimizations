# Специализация состояний без тренировочных запусков

В эксперименте фиксируем по одному месту диспетчеризации на парсер вручную.
Luna выбирает значение и вес. Первое обращение (numeric.json) включало
драйвер, фрагмент C++ или C вокруг switch и числовые значения case.
Второе (named.json) добавляет имена состояний из enum и напоминает про
fallthrough. Никаких замеров или входных данных в запросах нет. Вместе
два запроса израсходовали 16 149 токенов. ask.py воспроизводит второй
запрос через локальный API с OPENAI_API_KEY. Сборка использует сохранённые
планы независимо от API.

Проход [StateSpecialize](../../passes/state-specialize/README.md) выделяет
один case в отдельную ветку с сохранением остальных переходов. Следующие
стадии могут снова объединить её со switch. Это специализация диспетчеризации,
без клонирования всего парсера. LLVM 23.1.6, O3 без LTO. По 32 раунда
на каждом входе, CPU 2, случайный порядок, сверка контрольных сумм.

- control использует тот же opt-конвейер без выделения case.
- O3 собирается штатным clang без плагинов.
- auto выбирает ребро по BranchProbabilityInfo с весом 99%.
- numeric и named выбирают case из соответствующего ответа, вес 99%.
- weighted использует case и вероятность второго ответа.
- combined объединяет Loop Static Entry и GuardedCallback на Beast.
  В combined_state добавляется специализация состояния 0.
- Во второй серии auto-weight использует состояние LLVM с той же вероятностью,
  что weighted. neutral применяет 50% к состоянию модели.

## Воспроизведение

Нужны сборки O3-none для Beast и O3-transition-split для трёх остальных
парсеров, как в экспериментах guarded и protocol-static. Для остальных
файлов парсеров берутся контрольные объекты без подсказок и TransitionSplit.

```bash
cmake --build build/llvm23-check --target StateSpecialize GuardedCallback LLMHotCold
python3 measurements/beast-luna/replay.py
python3 measurements/guarded/run.py prepare
python3 measurements/protocol-static/run.py prepare itch hpack qpack
python3 measurements/protocol-static/run.py replay itch hpack qpack
python3 measurements/state-specialize/run.py build
python3 measurements/state-specialize/run.py measure
python3 measurements/state-specialize/run.py matched-build hpack itch qpack
python3 measurements/state-specialize/run.py matched-measure hpack itch qpack
python3 measurements/state-specialize/report.py
```

Новые замеры находятся в build/state-specialize. report.py читает сохранённые
JSON из репозитория и считает медианы парных ускорений с бутстреп-интервалами
95% по раундам. Разброс между запросами модели не измерялся.

## Первая серия

| Бенчмарк | Выбор Luna | Вероятность | weighted к O3, a / b |
|---|---|---:|---:|
| Beast | nothing_yet | 99% | −4,61% / −1,96% |
| ITCH | Add Order | 30% | −0,19% / +0,07% |
| HPACK | OPCODE | 30% | +3,75% / +1,61% |
| QPACK | OPCODE | 25% | −0,02% / −1,57% |

На Beast auto, named и weighted дают одинаковую секцию .text. Добавление
нового прохода к combined замедлило его на 7,55% и 7,92%. На ITCH при
весе 99% выбор A вместо S ускорил относительно auto на 3,52% и 9,76%,
относительно O3 результат −1,66% и +5,20%. Уже после фиксации планов
проверили частоты в сообщениях: доля A составила 8,43% и 40,11%.

## Сравнение при одинаковых весах

| Парсер | Вес | Luna к auto-weight, a / b | Luna к O3, a / b |
|---|---:|---:|---:|
| HPACK | 30% | +2,50% / +2,35% | +3,79% / +1,75% |
| ITCH | 30% | +0,93% / +1,57% | +0,44% / −0,27% |
| QPACK | 25% | −2,22% / +0,58% | −0,34% / +0,20% |

На HPACK ранее измеренный прирост к O3 повторился. Статический вариант
выбрал нулевое состояние, Luna выбрала OPCODE. Сравнение с auto-weight
проверяет выбор при заданном весе. Эвристика выбора по локальным
вероятностям не моделирует переходы между итерациями. Сравнение не
доказывает превосходства над другими статическими алгоритмами.
