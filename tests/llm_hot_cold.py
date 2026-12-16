"""Exercise the agent and both plugin stages against a local Chat Completions stub."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

opt, plugin = sys.argv[1:]
agent = Path(__file__).resolve().parents[1] / "passes/llm-hot-cold/agent.py"
source = """define i32 @parse_frame(i32 %length, i1 %flag) {
entry:
  %short = icmp ult i32 %length, 4
  br i1 %short, label %error, label %valid
valid:
  br i1 %flag, label %ok, label %error, !prof !0
error:
  call void @reject()
  ret i32 -1
ok:
  ret i32 0
}
declare void @reject()
define i32 @receive(i32 %length) {
  %r = call i32 @parse_frame(i32 %length, i1 true)
  ret i32 %r
}
!0 = !{!"branch_weights", i32 3, i32 7}
"""


class Endpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == "test"
        fn = json.loads(body["messages"][1]["content"])
        if "graph" in fn:
            assert fn["workload"] == "test workload"
            assert fn["graph"][0][1] == "parse_frame"
            assert set(fn["graph"][0][3]) == {"0"}
        else:
            assert fn["branches"] == [{"id": "0", "block": "%entry"}]
            assert "@parse_frame" in fn["ir"]
            ctx = fn["context"]
            assert [e["name"] for e in ctx["callers"]] == ["receive"]
            assert [e["name"] for e in ctx["callees"]] == ["reject"]
            assert "ret i32 %r" in ctx["neighbor_ir"]["receive"]
            assert "declare void @reject" in ctx["neighbor_ir"]["reject"]
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": {
            "content": json.dumps(self.server.answer)}}]}).encode())


with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Endpoint) as server:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    inp, out = (Path(tmp) / name for name in ("in.ll", "out.ll"))
    inp.write_text(source)
    cmd = [sys.executable, agent, inp, out, "--plugin", plugin, "--opt", opt, "--model", "test",
           "--base-url", f"http://127.0.0.1:{server.server_port}/v1"]
    for answer, weights in [("true", "i32 1, i32 100"), ("false", "i32 100, i32 1")]:
        server.answer = {"0": answer}
        subprocess.run(cmd, check=True)
        assert weights in out.read_text() and "i32 3, i32 7" in out.read_text()
    server.answer = {}
    subprocess.run(cmd, check=True)
    assert out.read_text().count("!prof") == 1
    previous = out.read_bytes()
    server.answer = {"99": "true"}
    assert subprocess.run(cmd).returncode and previous == out.read_bytes()
    server.answer = {"counts": {"0": 1000}, "true": {"0": 300}}
    subprocess.run([*cmd, "--workload", "test workload"], check=True)
    assert "i32 300, i32 9700" in out.read_text()
    assert '"function_entry_count", i64 1000' in out.read_text()
    server.shutdown()

with tempfile.TemporaryDirectory() as tmp:
    import os
    plan = Path(tmp) / "predictions.json"
    plan.write_text(json.dumps({"counts": {"parse_frame": 1200}, "true": {"0": 250}}))
    def apply_profile(ir):
        return subprocess.run([opt, "-load-pass-plugin=" + plugin,
                               "-passes=llm-synthetic-profile,verify", "-S", "-o", "-", "-"],
                              input=ir, text=True, capture_output=True,
                              env={**os.environ, "LLVM_HOT_COLD_PLAN": str(plan)})
    result = apply_profile(source)
    assert result.returncode == 0, result.stderr
    assert '"function_entry_count", i64 1200' in result.stdout
    assert '"ProfileSummary"' in result.stdout
    assert "i32 250, i32 9750" in result.stdout and "i32 3, i32 7" in result.stdout
    assert apply_profile(result.stdout).returncode != 0
    for invalid in [{"0": -1}, {"0": 10001}, {"1": 123}]:
        plan.write_text(json.dumps({"counts": {}, "true": invalid}))
        assert apply_profile(source).returncode != 0

# A statically known loop must not be multiplied by LLVM's default trip estimate.
loop_ir = """
declare void @visit()
define void @walk() {
entry:
  br label %body
body:
  %i = phi i32 [0, %entry], [%next, %body]
  call void @visit()
  %next = add nuw i32 %i, 1
  %again = icmp ult i32 %next, 7
  br i1 %again, label %body, label %exit
exit:
  ret void
}
"""
rates = json.loads(subprocess.check_output(
    [opt, "-load-pass-plugin=" + plugin, "-passes=llm-static-call-rates", "-disable-output", "-"],
    text=True, input=loop_ir))
assert len(rates) == 1 and rates[0]["depth"] == 1 and rates[0]["callee"] == "visit"
assert abs(rates[0]["rate"] - 7) < 0.001, rates

sys.path.insert(0, str(agent.parents[2] / "measurements/protocol-static"))
from hybrid import propagate
assert propagate({0: {1: 2, 2: 1}, 1: {2: 3}}, {0: 100}) == {"0": 100, "1": 200, "2": 700}
assert propagate({0: {1: 2}, 1: {0: 3}}, {0: 100}) == {"0": 100, "1": 200}
