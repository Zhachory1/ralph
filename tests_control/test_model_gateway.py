"""Model gateway keeps the provider key on the host and scopes worker tokens."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
import urllib.error
import urllib.request

from ralph_control.model_gateway import GatewayConfig, make_server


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
            upstream=upstream_url, host="127.0.0.1", port=0,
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


if __name__ == "__main__":
    unittest.main()
