"""Replay Luna's static prompts with each model's own intermediate analysis."""
import argparse
import json
import os
from pathlib import Path
import time
import urllib.request

here = Path(__file__).resolve().parent
build = here.parents[1]/'build'
parser = argparse.ArgumentParser()
parser.add_argument('--model', choices=['gpt-6.2-sol','gpt-6.3-astra'], default='gpt-6.2-sol')
model = parser.parse_args().model
out = build/(model.split('-')[-1]+'-medium')
out.mkdir(exist_ok=True)


def ask(name, payload):
    payload.update(model=model, reasoning_effort='medium')
    request = out/(name+'-request.json')
    result_path = out/(name+'.json')
    if result_path.exists():
        assert json.loads(request.read_text()) == payload
        return json.loads(result_path.read_text())['answer']
    request.write_text(json.dumps(payload, indent=2))
    req = urllib.request.Request('http://127.0.0.1:18080/v1/chat/completions',
        json.dumps(payload).encode(), {'Content-Type':'application/json',
        'Authorization':'Bearer '+os.environ['OPENAI_API_KEY']})
    start = time.monotonic()
    with urllib.request.urlopen(req,timeout=300) as response:
        result = json.load(response)
    answer = json.loads(result['choices'][0]['message']['content'])
    record = dict(model=result.get('model'), requested=model, reasoning_effort='medium',
                  seconds=round(time.monotonic()-start,2), usage=result.get('usage'),answer=answer)
    result_path.write_text(json.dumps(record,indent=2))
    print(name,record['model'],record['seconds'],record['usage'],flush=True)
    return answer


for bench,src in [('beast',here.parent/'beast-luna/loop-static'),
                  ('fix',build/'protocol-static/fix/agent')]:
    summary = ask(bench+'-analysis', json.loads((src/'analysis-request.json').read_text()))
    request = json.loads((src/'prediction-request.json').read_text())
    body = json.loads(request['messages'][1]['content'])
    body['analysis'] = summary
    request['messages'][1]['content'] = json.dumps(body,separators=(',',':'))
    prediction = ask(bench+'-prediction',request)
    ids = {str(r[0]) for r in body['graph']}
    assert all(k in ids and type(v)==int and 0<=v<2**32 for k,v in prediction['counts'].items())
sites = ask('beast-sites',json.loads((here.parent/'guarded/request.json').read_text()))['sites']
assert len(set(sites))==len(sites)<=3 and all(type(i)==int and 0<=i<11 for i in sites)
