"""Predict a transition destination from parser sources alone."""
from pathlib import Path
import json, os, re, urllib.request

root = Path(__file__).resolve().parents[2]
work = root/'build/chain'
work.mkdir(exist_ok=True)
inputs = {}
for b, src, fn, enum, choices in [
    ('hpack','nghttp2-src/lib/nghttp2_hd','nghttp2_hd_inflate_hd_nv',
     'nghttp2_hd_inflate_state',[1,3,4,5,9]),
    ('qpack','nghttp3-src/lib/nghttp3_qpack','nghttp3_qpack_decoder_read_request',
     'nghttp3_qpack_request_stream_state',[1,4,5,9])
]:
    path = root/'build/deps'/src
    code = path.with_suffix('.c').read_text()
    start = code.rindex(fn+'(')
    header = path.with_suffix('.h').read_text()
    body = header.split('} '+enum+';')[0].rsplit('{',1)[1]
    labels = re.findall(r'^[ ]*(NGHTTP\w+)',body,re.M)
    inputs[b] = dict(source=code[start:code.index('\n}',start)+2],
                     states=dict(enumerate(labels)), candidates=choices)
    print(b,len(inputs[b]['source']),labels,flush=True)
prompt = """Choose ONE destination per parser for bypassing the repeated state switch
after an internal transition in a typical compressed HTTP header block.
Estimate which destination receives the most transitions via loop backedges.
Ignore function entries, returns and fallthrough. Use only source semantics.
Return JSON only mapping each parser name to {"case":integer from candidates,"why":"short rationale naming the source states"}."""
payload = {'model':'gpt-6-luna','messages':[{'role':'system','content':prompt},
                                         {'role':'user','content':json.dumps(inputs)}]}
(work/'request.json').write_text(json.dumps(payload))
req=urllib.request.Request('http://127.0.0.1:18080/v1/chat/completions',json.dumps(payload).encode(),
                           {'Content-Type':'application/json','Authorization':'Bearer '+os.environ['OPENAI_API_KEY']})
with urllib.request.urlopen(req,timeout=180) as response:
    result=json.load(response)
answer=json.loads(result['choices'][0]['message']['content'])
assert set(answer)==set(inputs)
for b,d in answer.items():
    assert type(d['case'])==int and d['case'] in inputs[b]['candidates']
print(answer,result.get('usage'))
(work/'answer.json').write_text(json.dumps(dict(plan=answer, usage=result.get('usage')),indent=2))
