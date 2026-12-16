"""Test deterministic ranking, external decisions and the per-module budget."""
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

opt, plugin = sys.argv[1:]
ops = '\n'.join(f'  %x{i+1} = add i32 %x{i}, 1' for i in range(40))
ir = f"""
define internal i32 @candidate(i32 %x0) {{
{ops}
  ret i32 %x40
}}
define internal i32 @blocked(i32 %x0) noinline {{
{ops}
  ret i32 %x40
}}
define i32 @parse(i32 %x) {{
  %a = call i32 @candidate(i32 %x)
  %b = call i32 @candidate(i32 %a)
  %c = call i32 @blocked(i32 %b)
  ret i32 %c
}}
"""
cmd = [opt, '-load-pass-plugin=' + plugin, '-passes=parser-select-inline,verify', '-S', '-o', '-', '-']
env = {k:v for k,v in os.environ.items() if not k.startswith('PARSER_INLINE_')}

def run(**kwargs):
    return sp.check_output(cmd, input=ir, text=True, env={**env, **kwargs})

with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / 'plan'
    assert 'alwaysinline' not in run(PARSER_INLINE_DUMP=path)
    data = json.loads(path.read_text())
    assert len(data['sites']) == 2 and data['static'] == [0], data
    for i in [0, 1]:
        path.write_text(json.dumps([i]))
        result = run(PARSER_INLINE_PLAN=path) if i else run()
        attrs = re.search(r'attributes (#\d+) = \{ alwaysinline \}', result)[1]
        calls = [l for l in result.splitlines() if ' = call ' in l]
        assert [j for j, line in enumerate(calls) if attrs in line] == [i]
    for wrong in ('[0,1]', '[2]', '[-1]'):
        path.write_text(wrong)
        assert sp.run(cmd, input=ir, text=True, capture_output=True,
                      env={**env, 'PARSER_INLINE_PLAN': path}).returncode != 0
