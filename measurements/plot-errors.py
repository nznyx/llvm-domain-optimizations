"""Plot the effect of ErrorHeuristic as the rejection rate changes."""
import argparse
import csv
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

here = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("data", type=Path, nargs="?", default=here / "error-rates.csv")
parser.add_argument("--out", type=Path, default=here.parent / "passes/error/error-rate.png")
args = parser.parse_args()

pairs = defaultdict(dict)
fixtures = defaultdict(set)
environment = set()
with args.data.open() as stream:
    for row in csv.DictReader(stream):
        key = row["bench"], int(row["rate"])
        round_id = int(row["round"])
        assert round_id not in pairs[key]
        assert int(row["rejections"]) == int(row["messages"]) * key[1] // 100 * int(row["repeats"])
        pairs[key][round_id] = 100 * (float(row["baseline_ms"]) / float(row["error_ms"]) - 1)
        fixtures[key].add((row["stream_sha256"], row["digest"], row["repeats"]))
        environment.add((row["llvm"], row["cpu"], row["seed"], row["messages"]))

benches = sorted({bench for bench, _ in pairs})
rates = sorted({rate for _, rate in pairs})
assert benches and rates and len(environment) == 1
assert set(pairs) == {(bench, rate) for bench in benches for rate in rates}
assert all(len(records) == 1 for records in fixtures.values())
llvm, cpu, seed, messages = next(iter(environment))
round_count = len(next(iter(pairs.values())))
assert all(set(records) == set(range(1, round_count + 1)) for records in pairs.values())
rng = np.random.default_rng(42)
samples = rng.integers(0, round_count, (6000, round_count))
stats = {}
for key, records in pairs.items():
    values = np.array([records[r] for r in range(1, round_count + 1)])
    low, high = np.percentile(np.median(values[samples], axis=1), [2.5, 97.5])
    stats[key] = (np.median(values), low, high)

columns = min(4, len(benches))
rows = (len(benches) + columns - 1) // columns
fig, axes = plt.subplots(rows, columns, squeeze=False, figsize=(3.25 * columns, 1.95 * rows + 1.5),
                         sharex=True, sharey=True, layout="constrained")
positions = np.arange(len(rates))
for index, axis in enumerate(axes.flat):
    if index >= len(benches):
        axis.set_axis_off()
        continue
    bench = benches[index]
    mid, low, high = np.asarray([stats[bench, rate] for rate in rates]).T
    axis.axhline(0, color="#687684", lw=.9)
    axis.fill_between(positions, low, high, color="#7ab9cf", alpha=.35)
    axis.plot(positions, mid, color="#075b75", marker="o", markersize=3.5, linewidth=1.4)
    axis.set_xticks(positions, rates)
    axis.grid(axis="y", color="#e5e9ec", lw=.6)
    axis.set_title(bench, loc="left", fontsize=11, weight="bold")
    axis.spines[["top", "right"]].set_visible(False)
    if index + columns >= len(benches):
        axis.tick_params(labelbottom=True)
fig.suptitle("ErrorHeuristic при разной доле некорректных сообщений\n"
             f"LLVM {llvm} · CPU {cpu} · seed {seed} · {messages} сообщений в потоке · "
             f"{round_count} парных раундов", fontsize=14)
fig.supxlabel("Некорректные сообщения, % · линия — медиана · область — 95%-й интервал")
fig.supylabel("Ускорение к −O3, %")
fig.savefig(args.out, dpi=170, facecolor="white")
