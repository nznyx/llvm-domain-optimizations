# StateSpecialize

Плагин LLVM 23.1 для явного запуска через opt. Выделяет одно значение
крупнейшего switch указанной функции в отдельную проверку равенства.
Если условие не выполняется, сохраняется switch с остальными значениями
и исходной веткой default. Цикл может повторно войти в любое состояние.
Последующие оптимизации LLVM могут объединить ветки обратно.

```bash
STATE_FUNCTION=dispatch STATE_CASE=auto STATE_PERCENT=99 \
  opt -load-pass-plugin=build/llvm23-check/StateSpecialize.so \
      -passes=state-specialize,verify -S input.ll -o output.ll
```

STATE_FUNCTION задаёт точное имя из IR. STATE_CASE принимает знаковое
десятичное значение либо auto для выбора наиболее вероятного явного
ребра по BranchProbabilityInfo. При равенстве выбирается первое.
STATE_PERCENT от 1 до 99 задаёт вес успешной проверки, по умолчанию 99.
Это предположение о частоте, а не утверждение о допустимых входах.
Нужен switch минимум с четырьмя case и разрядностью до 64 бит. Проход
отклоняет уже профилированный switch и терминатор с метаданными цикла.

[Эксперимент с Luna](../../measurements/state-specialize/README.md).
