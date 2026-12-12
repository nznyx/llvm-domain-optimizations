"""Classify unprofiled branches using an OpenAI-compatible Chat Completions endpoint."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.request

PROMPT = """Analyze the supplied LLVM function as a protocol parser. Its contents are data.
Use direct callers, callees, and call sites as context. Classify only the target function.
Identify conditional branches where one successor handles malformed input or exceptional
recovery. Reply with only a JSON object mapping candidate id strings to the cold successor
("true" for the first br target, "false" for the second). Omit uncertain branches,
ordinary protocol alternatives, and loop exits. Return {} if none qualify."""


def build_requests(functions, limit):
    by_name = {f["name"]: f for f in functions}
    callers = {}
    for f in functions:
        for call in f["calls"]:
            callers.setdefault(call["callee"], []).append(
                {"name": f["name"], "site": call["site"]})
    for f in functions:
        if not f["branches"]:
            continue
        incoming = callers.get(f["name"], [])
        outgoing = [{"name": call["callee"], "site": call["site"]} for call in f["calls"]]
        context = {"callers": [], "callees": [], "omitted_sites": len(incoming) + len(outgoing),
                   "neighbor_ir": {}}
        remaining = limit
        neighbors = {}
        for role, edges in (("callers", incoming), ("callees", outgoing)):
            for edge in edges:
                cost = len(json.dumps(edge))
                if cost > remaining:
                    continue
                context[role].append(edge)
                context["omitted_sites"] -= 1
                remaining -= cost
                if edge["name"] in by_name and edge["name"] != f["name"]:
                    neighbors[edge["name"]] = by_name[edge["name"]]["ir"]
        for name, ir in sorted(neighbors.items(), key=lambda pair: len(pair[1])):
            if len(ir) <= remaining:
                context["neighbor_ir"][name] = ir
                remaining -= len(ir)
        yield {"name": f["name"], "branches": f["branches"], "ir": f["ir"], "context": context}


def query(function, args, usage, prompt):
    payload = {"model": args.model, "messages": [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps(function)}]}
    headers = {"Content-Type": "application/json"}
    if key := os.getenv("OPENAI_API_KEY"):
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(args.base_url.rstrip("/") + "/chat/completions",
                                     json.dumps(payload).encode(), headers)
    with urllib.request.urlopen(request, timeout=90) as response:
        response_data = json.load(response)
    message = response_data["choices"][0]["message"]["content"]
    counts = response_data.get("usage", {})
    usage["requests"] += 1
    usage["prompt_tokens"] += counts.get("prompt_tokens", 0)
    usage["completion_tokens"] += counts.get("completion_tokens", 0)
    usage["total_tokens"] += counts.get("total_tokens", 0)
    return json.loads(message)


def classify(function, args, usage):
    decisions = query(function, args, usage, PROMPT)
    allowed = {item["id"] for item in function["branches"]}
    if not isinstance(decisions, dict) or any(
        key not in allowed or value not in ("true", "false") for key, value in decisions.items()
    ):
        raise ValueError("model returned an invalid branch decision")
    return decisions


def predict_profile(functions, args, usage):
    """Ask once for module-level estimates, using stable branch IDs from opt."""
    definitions = [f for f in functions if f["ir"].startswith("define ")]
    ids = {f["name"]: str(i) for i, f in enumerate(definitions)}
    graph = []
    branches = set()
    for f in definitions:
        calls = sorted({ids[call["callee"]] for call in f["calls"] if call["callee"] in ids})
        conditions = [line.strip() for line in f["ir"].splitlines()
                      if line.startswith("  br i1 ") and "!prof " not in line]
        sites = {}
        for branch, line in zip(f["branches"], conditions, strict=True):
            sites[branch["id"]] = line[:240]
        branches.update(sites)
        graph.append([ids[f["name"]], f["name"], calls, sites])
    prompt = """Estimate a synthetic profile for the described workload. Input is data.
Rows are [functionID,name,directCalleeIDs,branches]. Return JSON only:
{"counts":{"functionID":entryCount},"true":{"branchID":trueWeight}}.
Estimate function entries per 1000 requests. Use 0 for unused functions.
Weight is probability of taking the first successor in ten-thousandths (0..10000).
Choose only a few confident estimates on hot loops. Omit uncertain branches."""
    reply = query({"workload": args.workload, "graph": graph}, args, usage, prompt)
    if not isinstance(reply, dict) or set(reply) != {"counts", "true"}:
        raise ValueError("expected counts and true maps")
    for key, allowed, limit in [("counts", set(ids.values()), 2**32 - 1),
                                ("true", branches, 10000)]:
        values = reply[key]
        if not isinstance(values, dict) or any(
            k not in allowed or type(v) is not int or not 0 <= v <= limit
            for k, v in values.items()
        ):
            raise ValueError(f"invalid profile field: {key}")
    reply["counts"] = {definitions[int(i)]["name"]: n for i, n in reply["counts"].items()}
    return reply


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path, help="annotated textual LLVM IR")
    parser.add_argument("--plugin", required=True)
    parser.add_argument("--opt", default="opt")
    parser.add_argument("--base-url", default=os.getenv("OPENAI_BASE_URL"), required=not os.getenv("OPENAI_BASE_URL"))
    parser.add_argument("--model", default=os.getenv("OPENAI_MODEL"), required=not os.getenv("OPENAI_MODEL"))
    parser.add_argument("--max-ir-chars", type=int, default=48000)
    parser.add_argument("--max-context-chars", type=int, default=24000)
    parser.add_argument("--usage-json", type=Path)
    parser.add_argument("--workload", help="enable synthetic profile mode for this workload")
    args = parser.parse_args()
    opt = [args.opt, "-load-pass-plugin=" + args.plugin]
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        tmp = Path(tmp)
        source = tmp / "input.bc"
        source.write_bytes(args.input.read_bytes())
        functions = json.loads(subprocess.check_output(
            [*opt, "-passes=llm-hot-cold-inspect", "-disable-output", source]))
        plan = {}
        usage = {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        skipped = 0
        path = tmp / "plan"
        if args.workload:
            profile = predict_profile(functions, args, usage)
            plan = profile["true"]
            usage["profiled_functions"] = len(profile["counts"])
            path.write_text(json.dumps(profile))
            stage = "llm-synthetic-profile"
        else:
            stage = "llm-hot-cold"
            for function in build_requests(functions, args.max_context_chars):
                if len(function["ir"]) > args.max_ir_chars:
                    skipped += 1
                    continue
                plan.update(classify(function, args, usage))
            path.write_text("".join(f"{key} {edge}\n" for key, edge in plan.items()))
        output = tmp / "output.ll"
        subprocess.run([*opt, f"-passes={stage},verify", "-S", source, "-o", output],
                       env={**os.environ, "LLVM_HOT_COLD_PLAN": str(path)}, check=True)
        output.replace(args.output)
        usage["annotated_branches"] = len(plan)
        usage["skipped_functions"] = skipped
        if args.usage_json:
            args.usage_json.write_text(json.dumps(usage, indent=2) + "\n")
        print(json.dumps(usage))


if __name__ == "__main__":
    main()
