"""Check direct transitions, clobbered predictions, and loop exhaustion."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

opt, plugin = sys.argv[1:]
ir = """
define i32 @dispatch(ptr %s, i32 %n, i32 %override) {
entry:
  br label %head
head:
  %i = phi i32 [ 0, %entry ], [ %next, %latch ]
  %state = load i32, ptr %s
  switch i32 %state, label %latch [
    i32 0, label %start
    i32 1, label %done
    i32 2, label %other
  ]
start:
  store i32 1, ptr %s
  br label %latch
done:
  %v = phi i32 [ %i, %head ]
  %r = add i32 %v, %state
  ret i32 %r
other:
  ret i32 42
latch:
  %next = phi i32 [ 1, %start ], [ 1, %head ]
  %more = icmp slt i32 %next, %n
  br i1 %more, label %head, label %exit
exit:
  %out = phi i32 [ %next, %latch ]
  ret i32 %out
}
"""
cmd = [opt, '-load-pass-plugin='+plugin, '-passes=state-chain,verify', '-S', '-o', '-', '-']
env = {**os.environ, 'STATE_FUNCTION':'dispatch','STATE_CASE':'1'}


def transform(code):
    return sp.check_output(cmd, input=code, text=True, env=env)


assert 'state.fast' not in transform(ir.replace('load i32', 'load volatile i32'))
assert 'state.fast' not in transform(ir.replace('store i32', 'store volatile i32'))
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)
    for guard in (False, True):
        code = ir
        if guard:
            code = ir.replace('br label %latch', '''br label %join
join:
  store i32 %override, ptr %s
  br label %latch''').replace('[ 1, %start ]', '[ 1, %join ]')
        out = transform(code)
        assert 'state.fast' in out
        (path/'test.ll').write_text(out)
        (path/'main.c').write_text("""
extern int dispatch(int *, int, int);
int main(void) {
    int s = 0;
    if (dispatch(&s, 1, 1) != 1 || s != 1) return 1;
    s = 0;
    if (dispatch(&s, 2, 1) != 2) return 2;
    s = 0;
    if (dispatch(&s, 2, 2) != EXPECTED) return 3;
    return 0;
}
""".replace('EXPECTED', '42' if guard else '2'))
        sp.run([Path(opt).with_name('clang'),'-O0','test.ll','main.c','-o','test'],cwd=tmp,check=True)
        sp.run([path/'test'],check=True)
