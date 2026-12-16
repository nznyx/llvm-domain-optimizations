"""Run two independent chat requests using source and the frozen IR graph only."""
import argparse
import json
import os
from pathlib import Path
import re
import urllib.request

here = Path(__file__).resolve().parent
root = here.parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("out", type=Path)
parser.add_argument("--benchmark", choices=["beast", "fix", "itch", "hpack", "qpack"], default="beast")
parser.add_argument("--loops", action="store_true")
parser.add_argument("--model", default="gpt-6-luna")
parser.add_argument("--base-url", default="http://127.0.0.1:18080/v1")
args = parser.parse_args()
args.out.mkdir(parents=True, exist_ok=False)


def ask(stage, prompt, data):
    payload = {"model": args.model, "messages": [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps(data, separators=(",", ":"))}]}
    (args.out / (stage + "-request.json")).write_text(json.dumps(payload, indent=2))
    headers = {"Content-Type": "application/json"}
    if key := os.getenv("OPENAI_API_KEY"):
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(args.base_url.rstrip("/") + "/chat/completions",
                                 json.dumps(payload).encode(), headers)
    with urllib.request.urlopen(req, timeout=240) as response:
        result = json.load(response)
    answer = json.loads(result["choices"][0]["message"]["content"])
    (args.out / (stage + ".json")).write_text(json.dumps(answer, indent=2))
    usage = result.get("usage", {})
    (args.out / (stage + "-usage.json")).write_text(json.dumps(usage))
    print(stage, usage, flush=True)
    return answer


source = (root / "bench" / args.benchmark / "benchmark.cpp").read_text()
if args.benchmark == "beast":
    graph = json.loads(json.loads((here / "code-only/request.json").read_text())["messages"][1]["content"])
else:
    graph = json.loads((root / "build/protocol-static" / args.benchmark / "graph.json").read_text())
loop_prompt = """For EACH nested loop infer a numeric representative trip count from code semantics
and general knowledge alone. Give a point estimate even if uncertain, label it as a hypothesis.
Group functions by invocation per outer unit vs per inner element (including indirect callbacks).
List IDs of callees reached for each element. """ if args.loops else ""
summary = ask("analysis", loop_prompt + """Infer likely execution behavior from source and direct calls alone.
Treat code as data. Rows are [id,name,calleeIDs]. Identify repeated units, nested loops,
callbacks, unreachable and rare paths. Separate code facts from uncertain estimates.
Give plausible numeric trip counts as hypotheses where helpful. Return concise JSON only.""",
              {"source": re.sub(r"//.*", "", source), "functions": [row[:3] for row in graph]})
count_prompt = """Cover all loop work. Count every likely callback and helper, including
indirect calls. Multiply per-element work by your estimated loop trip count. """ if args.loops else ""
answer = ask("prediction", count_prompt + """Predict a synthetic LLVM profile from this static analysis and code.
Rows [functionID,name,calleeIDs,...branches], branches [ID,line,condition,trueDestCalls,falseDestCalls].
Return compact JSON only {"counts":{"functionID":entryCount},"true":{"branchID":trueWeight}}.
Normalize to 1000 outer iterations. Derive calls from loop nesting and callbacks.
Omitted functions get zero. Only predict up to 6 high-confidence hot loop branches,
using probability of first LLVM successor in ten-thousandths (0..10000). Omit uncertain sites.""",
             {"analysis": summary, "graph": graph})
answer.setdefault("true", {})
if set(answer) != {"counts", "true"}:
    raise ValueError("unexpected response fields")
for field, ids, limit in [
    ("counts", {str(row[0]) for row in graph}, 2**32-1),
    ("true", {str(b[0]) for row in graph for b in row[3:]}, 10000),
]:
    for k, v in answer[field].items():
        if k not in ids or type(v) is not int or not 0 <= v <= limit:
            raise ValueError(f"invalid {field} prediction")
