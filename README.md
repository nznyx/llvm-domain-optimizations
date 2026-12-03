# llvm-domain-optimizations

LLVM-проходы для парсеров. Совместный проект со Spectral::Technologies.

| Проход | Что меняет |
|---|---|
| [error](passes/error/) | Находит проверки ошибок по именам и помечает ветку обработки ошибки как маловероятную. |
| [parser-hot-inline](passes/parser-hot-inline/) | Ищет обработчики байтов и позволяет LLVM встраивать более крупные вызовы на частых путях. |
| [transition-split](passes/transition-split/) | Предвычисляет переходы табличного лексера и ускоряет чтение серий байтов в одном состоянии. |
| [reader-marginal](passes/reader-marginal/) | Повышает бюджет частого вызова рядом с чтением поля, если штатная оценка отклонила инлайнинг. |

## Запуск

Нужны Linux x86-64, CMake ≥ 3.27, Python 3 и LLVM 23.1.x с Clang, LLD, compiler-rt и заголовками. Для бенчмарка gzip нужен `gzip`, для ITCH — `patch`. В релизах лексеров уже есть сгенерированные C-файлы.

```sh
export LLVM_CONFIG=llvm-config-23
./bench/run cjson a O3
./bench/run cjson a O3 parser-hot-inline
./bench/run graphviz b O3 transition-split
./bench/run graphviz b O3 transition-split
BENCH_LTO=OFF ./bench/run beast a O3 reader-marginal
./bench/run itch b PGO
```

Выберите бенчмарк, вход (`a`, `b` или путь к файлу) и режим (`O2`, `O3` или `PGO`). Четвёртый аргумент задаёт проходы через запятую. PGO обучается на отдельном входе `train`. По умолчанию используется Full LTO. Для нативной сборки задайте `BENCH_LTO=OFF`. Число повторов и флаги компилятора можно передать через `REPEATS` и `BENCH_FLAGS`.

[Что разбирает каждый бенчмарк](bench/README.md) · [Таблицы и тепловые карты по 19 бенчмаркам](measurements/README.md)
