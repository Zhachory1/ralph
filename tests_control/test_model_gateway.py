"""Model gateway keeps the provider key on the host and scopes worker tokens."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from ralph_control.model_gateway import GatewayConfig, config_from_env, make_server


class Upstream(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, format, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length))
        self.seen.append((self.headers.get("Authorization"), body))
        payload = json.dumps({"id": "chatcmpl-test", "choices": [{"message": {"content": "ok"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        Upstream.seen = []
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=self.upstream.serve_forever, daemon=True).start()
        upstream_url = "http://127.0.0.1:%d/api/v1/chat/completions" % self.upstream.server_address[1]
        self.config = GatewayConfig(
            "provider-secret", "worker-token", ["provider/model-a"],
            upstream=upstream_url, host="127.0.0.1", port=0, max_requests=None,
        )
        self.gateway = make_server(self.config)
        threading.Thread(target=self.gateway.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/api/v1/chat/completions" % self.gateway.server_address[1]

    def tearDown(self):
        self.gateway.shutdown()
        self.gateway.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()

    def call(self, token, model):
        request = urllib.request.Request(
            self.url,
            data=json.dumps({"model": model, "messages": []}).encode(),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_gateway_env_can_bind_container_address_with_upstream(self):
        values = {
            "RALPH_OPENROUTER_API_KEY_FILE": "/run/secrets/openrouter-key",
            "RALPH_GATEWAY_TOKEN": "worker-token",
            "RALPH_GATEWAY_ALLOWED_MODELS": "provider/model-a",
            "RALPH_GATEWAY_USAGE_FILE": "/state/usage.json",
            "RALPH_GATEWAY_HOST": "0.0.0.0",
            "RALPH_GATEWAY_PORT": "8788",
            "RALPH_GATEWAY_UPSTREAM": "https://openrouter.ai/api/v1/chat/completions",
        }
        with tempfile.TemporaryDirectory() as tmp:
            key_file = os.path.join(tmp, "openrouter-key")
            with open(key_file, "w", encoding="utf-8") as file:
                file.write("provider-secret\n")
            values["RALPH_OPENROUTER_API_KEY_FILE"] = key_file
            with patch.dict(os.environ, values, clear=False):
                config = config_from_env()
        self.assertEqual(config.host, "0.0.0.0")
        self.assertEqual(config.port, 8788)
        self.assertEqual(config.upstream, "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(config.provider_key, "provider-secret")

    def test_worker_token_and_model_allowlist_are_required(self):
        status, body = self.call("provider-secret", "provider/model-a")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "invalid_gateway_token")
        status, body = self.call("worker-token", "other/model")
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "model_not_allowed")
        self.assertEqual(Upstream.seen, [])

    def test_gateway_replaces_worker_token_with_provider_key(self):
        status, body = self.call("worker-token", "provider/model-a")
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], "chatcmpl-test")
        self.assertEqual(Upstream.seen[0][0], "Bearer provider-secret")
        self.assertEqual(Upstream.seen[0][1]["model"], "provider/model-a")
        self.assertNotIn("worker-token", json.dumps(Upstream.seen))

    def test_openrouter_routing_fields_are_stripped_from_upstream_payload(self):
        request = urllib.request.Request(
            self.url,
            data=json.dumps({
                "model": "provider/model-a", "messages": [],
                "models": ["other/model"], "route": "fallback",
                "provider": {"order": ["other"]}, "transforms": ["bad"],
            }).encode(),
            headers={"Authorization": "Bearer worker-token", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
        forwarded = Upstream.seen[0][1]
        self.assertEqual(set(forwarded), {"model", "messages"})

    def test_request_budget_survives_gateway_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            usage = tmp + "/usage.json"
            config = GatewayConfig(
                "provider-secret", "worker-token", ["provider/model-a"],
                upstream="http://127.0.0.1:%d/api/v1/chat/completions" % self.upstream.server_address[1],
                max_requests=1, usage_file=usage,
            )
            server = make_server(config)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                url = "http://127.0.0.1:%d/api/v1/chat/completions" % server.server_address[1]
                request = urllib.request.Request(
                    url, data=json.dumps({"model": "provider/model-a", "messages": []}).encode(),
                    headers={"Authorization": "Bearer worker-token", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=5) as response:
                    self.assertEqual(response.status, 200)
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(caught.exception.code, 429)
                with open(usage, encoding="utf-8") as file:
                    self.assertEqual(json.load(file)["used"], 1)
                with open(usage, "w", encoding="utf-8") as file:
                    file.write("{corrupt")
                with self.assertRaises(urllib.error.HTTPError) as corrupt:
                    urllib.request.urlopen(request, timeout=5)
                self.assertEqual(corrupt.exception.code, 503)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
