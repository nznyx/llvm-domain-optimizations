"""Combine frozen LLM estimates with LLVM's static call-site frequencies."""
from collections import defaultdict
import json
from pathlib import Path
import subprocess as sp


def rates(units, plugin):
    definitions = defaultdict(list)
    for unit in units:
        for name, idx in unit['ids'].items():
            definitions[name].append(idx)
    graph = defaultdict(lambda: defaultdict(float))
    for unit in units:
        opt = Path(unit['compiler']).parent / 'opt'
        edges = json.loads(sp.check_output([opt, '-load-pass-plugin=' + str(plugin),
                                           '-passes=llm-static-call-rates', '-disable-output', unit['ir']]))
        for edge in edges:
            name = edge['callee']
            target = unit['ids'].get(name)
            if target is None:
                if edge['local'] or len(definitions[name]) != 1:
                    continue
                target = definitions[name][0]
            caller = unit['ids'][edge['caller']]
            # Cap large estimates caused by unknown or nested loop bounds.
            graph[caller][target] += min(edge['rate'], 64.0)
    return graph


def propagate(graph, seeds):
    # Fixed positive anchors include callbacks that may lack a direct caller.
    # Recursive paths are truncated after 12 calls. Do not mark unreachable
    # functions cold: external and virtual callers can be absent from the graph.
    counts = dict(seeds)
    for _ in range(12):
        next_counts = defaultdict(float, seeds)
        for caller, count in counts.items():
            for target, rate in graph.get(caller, {}).items():
                if target not in seeds and rate > 0:
                    next_counts[target] = min(1_000_000, next_counts[target] + count * rate)
        if next_counts == counts:
            break
        counts = dict(next_counts)
    return {str(k): max(1, round(v)) for k, v in counts.items() if v > 0}


def plans(units, plugin, predictions):
    graph = rates(units, plugin)
    incoming = {target for edges in graph.values() for target in edges}
    roots = {i: 1000 for unit in units for i in unit['ids'].values() if i not in incoming}
    seeds = {int(i): n for i, n in predictions.items() if n > 0}
    return {'llvm': propagate(graph, roots), 'hybrid': propagate(graph, seeds)}
