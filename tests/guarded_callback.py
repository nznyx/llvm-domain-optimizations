"""Both a matching and an unseen implementation must dispatch correctly."""
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

opt, plugin = sys.argv[1:]
clang = Path(opt).with_name('clang++')
base = 'struct Base { virtual void on_value(int*) = 0; };\n'
known = base + """
struct A : Base { void on_value(int* p) override { *p = 17; } };
A a;
__attribute__((noinline)) void visit(Base* obj, int* p) { obj->on_value(p); }
extern "C" int check(Base* other) {
    int x=0, y=0;
    A local;
    visit(&local,&x);
    visit(other,&y);
    return x==17 && y==31 ? 0 : 1;
}
"""
other = base + """
struct B : Base { void on_value(int* p) override { *p = 31; } };
extern "C" int check(Base*);
int main() { B b; return check(&b); }
"""
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)
    (path/'known.cpp').write_text(known)
    (path/'other.cpp').write_text(other)
    sp.run([clang,'-g','-O1','-S','-emit-llvm','known.cpp','-o','known.ll'],cwd=tmp,check=True)
    cmd = [opt,'-load-pass-plugin='+plugin,'known.ll']
    sites = json.loads(sp.check_output([*cmd,'-passes=guarded-callback-inspect','-disable-output'],cwd=tmp))
    assert len(sites)==1 and sites[0]['available']
    for stage in ('guarded-callback','guarded-callback-vtable',
                  'guarded-callback-loop-vtable','guarded-callback-cold'):
        sp.run([*cmd,f'-passes={stage},verify','-S','-o','out.ll'],cwd=tmp,
               env={**os.environ,'GUARDED_CALLBACK_IDS':'0'},check=True)
        ir = (path/'out.ll').read_text()
        assert 'icmp eq ptr' in ir and 'call void %' in ir and 'call void @_ZN1A8on_value' in ir
        guard = next(line for line in ir.splitlines() if 'icmp eq ptr' in line)
        if stage == 'guarded-callback-vtable':
            assert '@_ZTV1A' in guard and 'inrange' not in guard, guard
            assert 'load ptr' in ir.split('if.false.orig_indirect:',1)[1].split('call void %',1)[0]
        else:
            assert '@_ZN1A8on_value' in guard
        if stage.endswith('-cold'):
            assert 'i32 2000, i32 1' in ir
        sp.run([clang,'-O3','out.ll','other.cpp','-o','test'],cwd=tmp,check=True)
        sp.run([path/'test'],check=True)
