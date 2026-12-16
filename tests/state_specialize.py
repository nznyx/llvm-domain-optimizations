"""Verify repeated switch destinations, default, invalid plans, and runtime behavior."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

opt, plugin = sys.argv[1:]
ir = """
define i32 @dispatch(i32 %state) {
entry:
  switch i32 %state, label %shared [
    i32 0, label %zero
    i32 1, label %shared
    i32 2, label %shared
    i32 3, label %three
  ]
zero:
  ret i32 11
three:
  ret i32 43
shared:
  %v = phi i32 [ 17, %entry ], [ 17, %entry ], [ 17, %entry ]
  ret i32 %v
}
"""
cmd = [opt, '-load-pass-plugin='+plugin, '-passes=state-specialize,verify', '-S', '-o', '-', '-']
env = {**os.environ, 'STATE_FUNCTION':'dispatch','STATE_CASE':'2', 'STATE_PERCENT':'90'}
out = sp.check_output(cmd,input=ir,text=True,env=env)
assert 'icmp eq i32 %state, 2' in out
assert 'i32 2, label' not in out
assert 'i32 90, i32 10' in out
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)
    (path/'test.ll').write_text(out)
    (path/'main.c').write_text("""
extern int dispatch(int);
int main(void) {
    for (int i = -10; i <= 10; ++i)
        if (dispatch(i) != (i == 0 ? 11 : i == 3 ? 43 : 17)) return 1;
    return 0;
}
""")
    sp.run([Path(opt).with_name('clang'),'-O3','test.ll','main.c','-o','test'],cwd=tmp,check=True)
    sp.run([path/'test'],check=True)
    for invalid in [{'STATE_CASE':'9'}, {'STATE_PERCENT':'0'}, {'STATE_PERCENT':'101'}]:
        assert sp.run(cmd,input=ir,text=True,env={**env, **invalid},cwd=tmp,capture_output=True).returncode
