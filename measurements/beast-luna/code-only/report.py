"""Paired median speedup with deterministic bootstrap intervals, in percent."""
import json
from pathlib import Path
import random
from statistics import median

for label in "ab":
    rows = json.loads(Path(__file__).with_name(label + ".json").read_text())
    baseline = next(iter(rows.values()))
    rng = random.Random(44)
    for name, times in rows.items():
        gains = [100 * (x / y - 1) for x, y in zip(baseline, times, strict=True)]
        samples = sorted(median(rng.choices(gains, k=len(gains))) for _ in range(10000))
        print(label, name, f"{median(gains):+.2f}% [{samples[250]:+.2f}, {samples[9749]:+.2f}]",
              sum(g > 0 for g in gains), "/", len(gains))
