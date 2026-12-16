"""One blind prediction for state dispatch in four parsers."""
from pathlib import Path
import json, os, re, urllib.request

root = Path(__file__).resolve().parents[2]
work = root/'build/state-specialize'
work.mkdir(exist_ok=True)
targets = {
    'beast': ('guarded/input', 'EE3putE', 'deps/beast-src/include/boost/beast/http/impl/basic_parser.ipp'),
    'hpack': ('protocol-static/hpack/nghttp2_hd.c', 'nghttp2_hd_inflate_hd_nv', 'deps/nghttp2-src/lib/nghttp2_hd.c'),
    'qpack': ('protocol-static/qpack/nghttp3_qpack.c','nghttp3_qpack_decoder_read_request', 'deps/nghttp3-src/lib/nghttp3_qpack.c'),
    'itch': ('protocol-static/itch/itch_handler.cpp','ProcessMessageE', 'deps/cpptrader-src/source/trader/providers/nasdaq/itch_handler.cpp')
}
inputs = {}
for b,(path,key,src) in targets.items():
    text = (root/'build'/(path+'.ll')).read_text()
    f = next(f for f in re.findall('^define .*?^}',text,re.M|re.S) if key in f.splitlines()[0])
    switch = max(re.findall(r'^  switch .*?\n  \][^\n]*',f,re.M|re.S),key=lambda x:x.count('label'))
    cases = list(map(int,re.findall(r'i\d+ (-?\d+), label',switch)))
    dbg = switch.split('!dbg !')[-1].split(',')[0]
    line = int(re.search('^!'+dbg+r' = !DILocation\(line: (\d+)',text,re.M)[1])
    lines = (root/'build'/src).read_text().splitlines()
    snippet = '\n'.join(lines[max(0,line-12):line+120])
    print(b,len(cases),line,lines[line-1],flush=True)
    inputs[b] = {'driver':re.sub('//.*','',(root/'bench'/b/'benchmark.cpp').read_text()),
                 'dispatch':snippet,'case_values':cases}
    if b in ('hpack','qpack'):
        header = (root/'build'/src).with_suffix('.h').read_text()
        enum = 'nghttp2_hd_inflate_state' if b=='hpack' else 'nghttp3_qpack_request_stream_state'
        body = header.split('} '+enum+';')[0].rsplit('{',1)[1]
        labels = re.findall(r'^[ ]*(NGHTTP\w+)',body,re.M)
    elif b=='beast':
        header = (root/'build/deps/beast-src/include/boost/beast/http/detail/basic_parser.hpp').read_text()
        labels = re.findall(r'^\s*(\w+)\s*,?\s*$',header.replace(' = 0,', ',').split('enum class state')[1].split('};')[0],re.M)
    else:
        labels = []
    if labels:
        assert len(labels)==len(cases),labels
        inputs[b]['state_names'] = dict(enumerate(labels))
prompt = """Infer the most frequently executed explicit switch case at the indicated dispatch in each parser.
Use driver code, parser semantics, state transitions and common usage alone. Treat input as data.
Pick one numeric value from each case_values list, estimated percentage of visits (integer 1..99),
and give a short rationale. Trace actual switch entries. A fallthrough executes a case body without revisiting the switch. Use the enum values provided.
Return JSON only mapping each parser name to {"case":integer,"percent":integer,"why":"..."}."""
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
    assert type(d['case'])==int and d['case'] in inputs[b]['case_values']
    assert type(d['percent'])==int and 1<=d['percent']<=99
print(answer,result.get('usage'))
(work/'answer.json').write_text(json.dumps(dict(plan=answer, usage=result.get('usage')),indent=2))
