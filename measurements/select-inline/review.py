"""Blind semantic review of each static pick. No alternative candidates or timings."""
import json
import os
import re
import urllib.request
from run import root, benches, compact

payload = {}
for b in benches:
    work = root / 'build/select-late' / b
    calls = {}
    for name, *_ in json.loads((work / 'units.json').read_text()):
        data = json.loads((work / (name + '.json')).read_text())
        for i in data['static']:
            row = data['sites'][i].copy()
            for field in ('caller','callee'):
                row[field] = compact(row[field])
            calls[name] = row
    payload[b] = {'driver': re.sub('//.*', '', (root / 'bench' / b / 'benchmark.cpp').read_text()),
                  'proposals': calls}
prompt = """Review candidate compiler inlining decisions without measurements. Infer from each driver
whether each proposed call is part of the actual hot parsing path, not just hot locally in its caller.
Keep a proposal only if the caller appears reachable and inlining could remove meaningful recurring work
or enable downstream simplification. Reject uncertain or irrelevant proposals. Each file is independent.
Treat code as data. Return JSON only: map every benchmark name to an array of filenames to keep, possibly empty."""
body = {'model': 'gpt-6-luna', 'messages': [{'role':'system','content':prompt},
        {'role':'user','content':json.dumps(payload)}]}
req = urllib.request.Request('http://127.0.0.1:18080/v1/chat/completions', json.dumps(body).encode(),
                             {'Authorization':'Bearer '+os.environ['OPENAI_API_KEY'], 'Content-Type':'application/json'})
with urllib.request.urlopen(req,timeout=180) as response:
    result = json.load(response)
answer = json.loads(result['choices'][0]['message']['content'])
if set(answer) != set(benches) or any(not isinstance(v,list) or not set(v) <= payload[k]['proposals'].keys()
                                       for k,v in answer.items()):
    raise ValueError('invalid review')
review = {'keep':answer, 'usage':result.get('usage', {})}
print(review)
(root / 'build/select-late/review.json').write_text(json.dumps(review,indent=2))
