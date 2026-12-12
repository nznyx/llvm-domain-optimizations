"""Measure frozen code-only Beast plans on evaluation inputs, without training."""
import json
from pathlib import Path
import random
from statistics import median
import subprocess
import sys

build = Path(__file__).resolve().parents[2] / "build"
base = build / "23.1.6-native/beast/O3-none"
output = Path(sys.argv[1])
output.mkdir(parents=True, exist_ok=False)
variants = {"O3": base / "beast-bench"}
for name in ("static", "static-entry", "two-stage", "loop-static", "loop-static-entry"):
    variants[name] = build / "beast-luna-replay" / name

for label in "ab":
    def run(name, repeats):
        ms, checksum = subprocess.check_output(
            ["taskset", "-c", "2", variants[name], str(repeats), base / "inputs" / label],
            text=True).split()
        return float(ms), checksum

    repeats = max(1, round(8000 / run("O3", 100)[0]))
    rng = random.Random(44)
    rows = {name: [] for name in variants}
    for _ in range(32):
        checks = set()
        for name in rng.sample(list(variants), len(variants)):
            ms, checksum = run(name, repeats)
            rows[name].append(ms)
            checks.add(checksum)
        if len(checks) != 1:
            raise RuntimeError("checksum mismatch")
    (output / (label + ".json")).write_text(json.dumps(rows, indent=2))
    print(label, repeats, checksum, flush=True)
    for name, times in rows.items():
        gains = [100 * (t / v - 1) for t, v in zip(rows["O3"], times)]
        print(name, round(median(gains), 2), sum(g > 0 for g in gains), flush=True)
