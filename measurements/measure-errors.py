"""Compare -O3 and ErrorHeuristic on the same reproducible mixed streams."""
import argparse
import csv
import hashlib
import math
import os
from pathlib import Path
import random
import subprocess as sp
import sys
import tempfile

from error_inputs import stream

root = Path(__file__).resolve().parents[1]
available = sorted(p.parent.name for p in (root / "bench").glob("*/CMakeLists.txt"))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("benchmarks", nargs="+", choices=[*available, "all"])
parser.add_argument("--cpu", required=True, type=int)
parser.add_argument("--seed", type=int, default=20261202)
parser.add_argument("--rates", type=int, nargs="+", default=[0, 1, 5, 10, 25, 50, 100])
parser.add_argument("--messages", type=int, default=200)
parser.add_argument("--rounds", type=int, default=12)
parser.add_argument("--sample-ms", type=float, default=45)
parser.add_argument("--skip-build", action="store_true")
args = parser.parse_args()
if args.benchmarks == ["all"]:
    args.benchmarks = available
elif "all" in args.benchmarks:
    parser.error("use all by itself or pass benchmark names")
if args.messages <= 0 or args.messages % 100:
    parser.error("--messages must be a positive multiple of 100")
if args.rounds <= 0 or not math.isfinite(args.sample_ms) or args.sample_ms <= 0:
    parser.error("--rounds and --sample-ms must be positive")
if not set(args.rates) <= set(range(101)):
    parser.error("--rates must be between 0 and 100")

version = sp.check_output([os.environ.get("LLVM_CONFIG", "llvm-config"), "--version"], text=True).strip()
build = root / "build" / f"{version}-native"
modes = ("none", "error")
for bench in args.benchmarks:
    for mode in modes:
        if not args.skip_build:
            sp.run([root / "bench/run", bench, "a", "O3", mode],
                   env={**os.environ, "REPEATS": "1", "BENCH_LTO": "OFF"},
                   stdout=sys.stderr, check=True)

os.sched_setaffinity(0, {args.cpu})
siblings = set()
topology = Path(f"/sys/devices/system/cpu/cpu{args.cpu}/topology/thread_siblings_list")
for item in topology.read_text().strip().split(","):
    first, _, last = item.partition("-")
    siblings.update(range(int(first), int(last or first) + 1))
siblings.discard(args.cpu)
rng = random.Random(args.seed)
writer = csv.writer(sys.stdout, lineterminator="\n")
writer.writerow(["llvm", "bench", "rate", "cpu", "seed", "round", "messages", "repeats",
                 "baseline_ms", "error_ms", "digest", "rejections", "stream_sha256",
                 "sibling_busy_pct"])


def cpu_times(cpu):
    with open("/proc/stat") as source:
        line = next(line for line in source if line.startswith(f"cpu{cpu} "))
    ticks = list(map(int, line.split()[1:9]))
    return sum(ticks), ticks[3] + ticks[4]


def sample(binary, repetitions, corpus, expected_errors):
    ms, digest, rejections = sp.check_output(
        [binary, "--errors", str(repetitions), corpus], text=True,
    ).split()
    if float(ms) <= 0 or int(rejections) != expected_errors * repetitions:
        raise ValueError(f"unexpected timing or error count for {binary}")
    return float(ms), int(digest)


with tempfile.TemporaryDirectory() as directory:
    corpus = Path(directory) / "stream"
    for bench in args.benchmarks:
        binaries = {mode: build / bench / f"O3-{mode}" / f"{bench}-bench" for mode in modes}
        for rate in sorted(set(args.rates)):
            data = stream(bench, rate, args.messages, args.seed)
            corpus.write_bytes(data)
            fingerprint = hashlib.sha256(data).hexdigest()
            expected_errors = args.messages * rate // 100
            pilot, control = sample(binaries["none"], 1, corpus, expected_errors)
            repeats = max(1, math.ceil(args.sample_ms / pilot))
            order = list(modes)
            for pair in range(args.rounds):
                if pair % 2 == 0:
                    rng.shuffle(order)
                else:
                    order.reverse()
                timings = {}
                busy = []
                for mode in order:
                    before = {cpu: cpu_times(cpu) for cpu in siblings}
                    ms, digest = sample(binaries[mode], repeats, corpus, expected_errors)
                    for cpu, (total, idle) in before.items():
                        end, idle_end = cpu_times(cpu)
                        if end > total:
                            busy.append(100 * (1 - (idle_end - idle) / (end - total)))
                    if digest != (control * repeats) % (1 << 64):
                        raise ValueError(f"output changed on {bench}, {rate}%, {mode}")
                    timings[mode] = ms
                writer.writerow([version, bench, rate, args.cpu, args.seed, pair + 1, args.messages,
                                 repeats, timings["none"], timings["error"], digest,
                                 expected_errors * repeats, fingerprint,
                                 round(max(busy), 1) if busy else ""])
                sys.stdout.flush()
        print(bench, file=sys.stderr, flush=True)
