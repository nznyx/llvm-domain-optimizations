"""Rebuild the frozen Beast variants from a local LLVM 23 O3-none build."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess as sp

here = Path(__file__).resolve().parent
root = here.parents[1]
build = root / "build"
base = build / "23.1.6-native/beast/O3-none"
work = build / "beast-luna-replay"
work.mkdir(exist_ok=True)
item = next(x for x in json.loads((base / "compile_commands.json").read_text())
            if x["file"].endswith("/bench/beast/benchmark.cpp"))
cmd = shlex.split(item["command"])
opt = Path(cmd[0]).parent / "opt"
plugin = build / "llvm23-check/LLMHotCold.so"
sp.run([*cmd[:cmd.index("-o")], "-Xclang", "-disable-llvm-passes", "-emit-llvm", "-S",
        item["file"], "-o", work / "early.ll"], cwd=item["directory"], check=True)
args = [opt, "-passes=default<O3>", "-pgo-kind=pgo-instr-gen-pipeline",
        "-disable-output", "early.ll"]
# Capture the IR before instrumentation. No profile is collected or consumed.
result = sp.run([*args, "-print-before=ctx-instr-gen"], cwd=work, check=True,
                stderr=sp.PIPE, text=True)
ir = result.stderr
sites = [re.sub(r", !dbg ![0-9]+", "", line) for line in ir.splitlines()
         if line.startswith("  br i1 ") and "!prof " not in line]
if hashlib.sha256("\n".join(sites).encode()).hexdigest() != (here / "sites.sha256").read_text().strip():
    raise RuntimeError("Branch IDs changed. Regenerate predictions for this IR.")
pipeline = sp.check_output([*args, "-print-pipeline-passes"], cwd=work, text=True)
post = pipeline.strip().split(",instrprof,")[1]
names = re.findall(r"^define .*?@([^ (]+)", ir, re.M)
if names != list(json.loads((here / "code-only/static.json").read_text())["counts"]):
    raise RuntimeError("Function IDs changed. Regenerate predictions for this IR.")
for name in ["two-stage", "loop-static", "loop-static-entry", "entry", "ref",
             "freq81", "l", "static", "static-entry", "first-with-description"]:
    if name in ("two-stage", "loop-static", "loop-static-entry"):
        stage = name.removesuffix("-entry")
        answer = json.loads((here / stage / "prediction.json").read_text())
        plan = {"counts": {n: answer["counts"].get(str(i), 0) for i, n in enumerate(names)},
                "true": answer.get("true", {})}
    else:
        if name.startswith("static"):
            source = here / "code-only/static.json"
        elif name == "first-with-description":
            source = here / "code-only/first-with-description.json"
        else:
            source = here / ("ref.json" if name == "entry" else name + ".json")
        plan = json.loads(source.read_text())
    if name in ("entry", "static-entry", "loop-static-entry"):
        plan["true"] = {}
    path = work / (name + ".json")
    path.write_text(json.dumps(plan))
    ll = sp.check_output([opt, "-load-pass-plugin=" + str(plugin),
                          "-passes=llm-synthetic-profile,verify," + post, "-S", "-o", "-", "-"],
                         input=ir, text=True, env={**os.environ, "LLVM_HOT_COLD_PLAN": str(path)})
    sp.run([cmd[0], "-O3", "-Xclang", "-disable-llvm-passes", "-x", "ir", "-", "-x", "none",
            base / "bench/beast/CMakeFiles/beast-bench.dir/__/main.cpp.o", "-o", work / name],
           input=ll, text=True, check=True)
    print(work / name)
