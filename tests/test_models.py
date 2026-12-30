"""Run models against a local server that answers as Xolotl's /models does."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "dot_local/bin/executable_models"
KEY = "test-client-key"


def entry(provider, name, **more):
    return {
        "provider": provider, "model": name, "name": name, "effort": "high", "maker": "example", "cost_per_task": 0.5,
        "reachable": True, "reachable_at": None, "note": None, "scores": {"intelligence_index": 60.0}, **more,
    }


class ModelsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="models-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.requests = requests = []
        self.status = 200
        self.answer = {
            "models": [],
            "work_types": [{"id": "execute", "name": "Execute"}, {"id": "ui-design", "name": "UI Design"}],
            "sources": {"artificial_analysis": {"name": "Artificial Analysis", "url": "https://source.example"}},
        }
        test = self

        class Xolotl(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlsplit(self.path)
                requests.append((url.path, parse_qs(url.query, keep_blank_values=True), self.headers["Authorization"]))
                self.send_response(test.status)
                self.end_headers()
                self.wfile.write(json.dumps(test.answer).encode())

            def log_message(self, *_):
                pass

        server = HTTPServer(("127.0.0.1", 0), Xolotl)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.config = self.root / "config.yml"
        self.config.write_text(f'name: Test\nxolotl_url: "http://127.0.0.1:{server.server_port}"\n')
        self.helper(f"echo {KEY}")

    def helper(self, body):
        helper = self.root / "xolotl-api-key"
        helper.write_text(f"#!/bin/sh\n{body}\n")
        helper.chmod(0o755)

    def run_command(self, *args, status=0):
        env = dict(
            os.environ, PATH=f"{self.root}{os.pathsep}{os.environ['PATH']}", WYRD_WORKSPACE_CONFIG=str(self.config),
        )
        result = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertNotIn(KEY, result.stdout + result.stderr)
        return result

    def test_types(self):
        self.assertEqual(self.run_command("types").stdout, "execute\nui-design\n")
        self.assertEqual(json.loads(self.run_command("types", "--json").stdout), self.answer["work_types"])
        self.assertEqual(self.requests[0], ("/models", {}, f"Bearer {KEY}"))

    def test_list_keeps_the_order_and_says_what_can_be_reached(self):
        self.answer["models"] = [
            entry("codex", "example-small", reachable=False, reachable_at=1798466700),
            entry("claude", "example-medium", reachable=False, note="Follows\ninstructions."),
            entry("antigravity", "example-pro", effort=None, cost_per_task=None, reachable=None),
            entry("codex", "example-large", effort="xhigh", cost_per_task=11),
        ]
        result = self.run_command("list", "execute", "normal")
        self.assertEqual(result.stdout.splitlines(), [
            "PROVIDER     MODEL           EFFORT  COST/TASK  REACHABLE                       NOTE",
            "codex        example-small   high    $0.50      no, until 2026-12-28 14:05 UTC",
            "claude       example-medium  high    $0.50      no                              Follows instructions.",
            "antigravity  example-pro     -       -          unknown",
            "codex        example-large   xhigh   $11.00     yes",
        ])
        self.assertIn("Artificial Analysis, https://source.example", result.stderr)
        self.assertEqual(self.requests, [("/models", {"work": ["execute"], "level": ["normal"]}, f"Bearer {KEY}")])

    def test_json_has_the_documented_fields(self):
        self.answer["models"] = [entry("codex", "example-small")]
        self.assertEqual(json.loads(self.run_command("list", "review", "low", "--json").stdout), [{
            "provider": "codex", "name": "example-small", "effort": "high", "maker": "example", "cost_per_task": 0.5,
            "reachable": True, "reachable_at": None, "note": None,
        }])

    def test_nothing_left_apart_from_a_maker(self):
        result = self.run_command("list", "review", "high", "--apart-from", "claude/example", status=3)
        self.assertEqual(result.stdout, "")
        self.assertIn("no model is trusted with this apart from claude/example; run it again without", result.stderr)
        self.assertEqual(self.requests[0][1]["apart_from"], ["claude/example"])

    def test_an_empty_maker_is_not_dropped_from_the_question(self):
        self.status, self.answer = 400, {"error": {"message": "apart_from takes a maker"}}
        self.run_command("list", "review", "high", "--apart-from", "", status=2)
        self.assertEqual(self.requests[0][1]["apart_from"], [""])

    def test_nothing_reachable_is_listed_and_fails(self):
        self.answer["models"] = [entry("codex", "example-small", reachable=False)]
        result = self.run_command("list", "review", "high", status=3)
        self.assertIn("example-small", result.stdout)
        self.assertIn("none of these can be reached now", result.stderr)

    def test_a_question_xolotl_refuses(self):
        self.status, self.answer = 400, {"error": {"message": 'unknown work type "x": known are execute'}}
        self.assertIn("known are execute", self.run_command("list", "x", "low", status=2).stderr)
        self.status, self.answer = 401, {"error": {"message": "invalid API key"}}
        self.assertIn("401: invalid API key", self.run_command("types", status=1).stderr)

    def test_a_level_is_required(self):
        self.run_command("list", "execute", status=2)
        self.assertEqual(self.requests, [])

    def test_a_malformed_key_is_not_shown(self):
        for printed in (f"{KEY}\\nmore", ""):
            self.helper(f"printf '{printed}'")
            self.assertIn("something else than one key", self.run_command("types", status=1).stderr)
        self.assertEqual(self.requests, [])

    def test_no_key_and_no_xolotl(self):
        self.helper("echo 'permission denied' >&2; exit 2")
        self.assertIn("xolotl-api-key: permission denied", self.run_command("types", status=1).stderr)
        self.config.write_text("name: Test\n")
        self.assertIn("sets no xolotl_url", self.run_command("types", status=1).stderr)
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
