"""End-to-end: engine + AI agent + local API, with a fake OpenAI-compatible model server. PROTECTED."""
import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import openai  # noqa: F401
    HAVE_OPENAI = True
except ImportError:
    HAVE_OPENAI = False

from cpuloadkeeper.storage import EventLog


def _script(n_tool_msgs):
    """What the fake model does, depending on how many tool results it has seen so far."""
    calls = [
        [("get_status", {}), ("get_power_up_history", {"limit": 5})],
        [("update_settings", {"changes": {"stall_log_seconds": 4}, "reason": "test"})],
        [("propose_code_change", {"title": "Tweak", "rationale": "r", "expected_effect": "e",
                                  "edits": [{"path": "cpuloadkeeper/engine.py", "old_text": "B = 2", "new_text": "B = 3"}]})],
        [("schedule_followup", {"after_hours": 24, "what_to_check": "freezes after the tweak"})],
    ]
    idx = {0: 0, 2: 1, 3: 2, 4: 3}.get(n_tool_msgs)
    if idx is None:
        return {"role": "assistant", "content": "Summary: found the pattern, changed one setting, proposed a fix."}, "stop"
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": f"call_{idx}_{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
        for i, (n, a) in enumerate(calls[idx])]}, "tool_calls"


class FakeModel(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def _json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._json({"object": "list", "data": [{"id": "fake-model", "object": "model", "created": 0, "owned_by": "t"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.seen.append(body)
        n = sum(1 for m in body["messages"] if m["role"] == "tool")
        msg, reason = _script(n)
        self._json({"id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
                    "choices": [{"index": 0, "message": msg, "finish_reason": reason}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})


@unittest.skipUnless(HAVE_OPENAI, "openai package not installed")
class AgentEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="clk-agent-"))
        self.model = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=self.model.serve_forever, daemon=True).start()

    def tearDown(self):
        self.model.shutdown()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_agent_run_and_api(self):
        from cpuloadkeeper.ai.changes import ChangeManager
        from cpuloadkeeper.ai.manager import AiManager
        from cpuloadkeeper.api import make_server
        from cpuloadkeeper.engine import Engine

        app = self.tmp / "app" / "cpuloadkeeper"
        app.mkdir(parents=True)
        (app / "engine.py").write_text("A = 1\nB = 2\n", encoding="utf-8")

        class NoTests(ChangeManager):
            def run_tests(self, overlay=None, timeout=300):
                return {"passed": True, "steps": [], "t": "now"}

        eng = Engine(self.tmp / "data", dev=True)
        eng.ai = AiManager(eng)
        eng.ai.changes = NoTests(eng.p, eng.events, lambda: eng.sid, app_dir=self.tmp / "app")
        eng.start()
        try:
            port = self.model.server_address[1]
            eng.ai.update_config({"enabled": True, "provider": "custom", "model": "fake-model",
                                  "base_url": f"http://127.0.0.1:{port}/v1", "api_key": "sk-test-secret-123456"})
            self.assertTrue(eng.ai.configured())
            self.assertEqual(eng.ai.test_connection()["models"], ["fake-model"])

            rid = eng.ai.start_run("manual", "why does it freeze?", manual=True)
            for _ in range(100):
                if eng.ai.current.status != "running":
                    break
                time.sleep(0.1)
            run = eng.ai.get_run(rid)
            self.assertEqual(run["status"], "done", run.get("error"))
            self.assertIn("Summary", run["summary"])
            self.assertEqual(eng.settings.stall_log_seconds, 4)
            kinds = [a["type"] for a in run["actions"]]
            self.assertEqual(kinds, ["settings", "code_change", "followup"])
            self.assertEqual(eng.ai.changes.list()[0]["status"], "awaiting_approval")
            self.assertEqual(len(eng.ai.followups()), 1)
            # the system prompt and tools reached the model
            self.assertEqual(FakeModel.seen[0]["messages"][0]["role"], "system")
            self.assertTrue(any(t["function"]["name"] == "propose_code_change" for t in FakeModel.seen[0]["tools"]))

            # API: auth, host check, status
            srv = make_server(eng, 0, "tok")
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"

            def get(path, token="tok", host=None):
                req = urllib.request.Request(base + path, headers={"X-Auth-Token": token, **({"Host": host} if host else {})})
                try:
                    with urllib.request.urlopen(req, timeout=5) as r:
                        return r.status, json.loads(r.read() or b"null")
                except urllib.error.HTTPError as e:
                    return e.code, None

            self.assertEqual(get("/api/status")[0], 200)
            self.assertEqual(get("/api/status", token="wrong")[0], 401)
            self.assertEqual(get("/api/status", host="evil.example")[0], 403)
            # a port that is already taken must be refused (Windows would otherwise share it silently)
            with self.assertRaises(OSError):
                make_server(eng, srv.server_address[1], "other")
            cfg_json = json.dumps(get("/api/ai/config")[1])
            self.assertNotIn("sk-test-secret", cfg_json)
            self.assertIn("3456", cfg_json)
            srv.shutdown()
        finally:
            eng.shutdown("service_stopped")
            eng.close()
        types = [e["type"] for e in EventLog(eng.p.events).read()]
        self.assertIn("ai_run_finished", types)
        self.assertEqual(types[-1], "session_end")


if __name__ == "__main__":
    unittest.main()
