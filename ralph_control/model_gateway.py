"""Host-side OpenRouter gateway: provider key never enters a worker."""

import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.error
import urllib.request


DEFAULT_UPSTREAM = "https://openrouter.ai/api/v1/chat/completions"


class GatewayConfig:
    def __init__(self, provider_key, gateway_token, allowed_models, upstream=DEFAULT_UPSTREAM,
                 host="127.0.0.1", port=8788):
        if not provider_key or not gateway_token or not allowed_models:
            raise ValueError("provider key, gateway token, and allowed models are required")
        self.provider_key = provider_key
        self.gateway_token = gateway_token
        self.allowed_models = set(allowed_models)
        self.upstream = upstream
        self.host = host
        self.port = int(port)


def config_from_env():
    key = os.environ.get("RALPH_OPENROUTER_API_KEY")
    key_file = os.environ.get("RALPH_OPENROUTER_API_KEY_FILE")
    if not key and key_file:
        with open(key_file, encoding="utf-8") as file:
            key = file.read().strip()
    token = os.environ.get("RALPH_GATEWAY_TOKEN")
    allowed = [item.strip() for item in os.environ.get("RALPH_GATEWAY_ALLOWED_MODELS", "").split(",") if item.strip()]
    if not key or not token or not allowed:
        raise SystemExit("set RALPH_OPENROUTER_API_KEY_FILE, RALPH_GATEWAY_TOKEN, and RALPH_GATEWAY_ALLOWED_MODELS")
    return GatewayConfig(
        key, token, allowed,
        upstream=os.environ.get("RALPH_GATEWAY_UPSTREAM", DEFAULT_UPSTREAM),
        host=os.environ.get("RALPH_GATEWAY_HOST", "127.0.0.1"),
        port=os.environ.get("RALPH_GATEWAY_PORT", "8788"),
    )


class GatewayHandler(BaseHTTPRequestHandler):
    config = None

    def log_message(self, format, *args):
        return

    def _reply(self, status, payload, content_type="application/json"):
        if not isinstance(payload, bytes):
            payload = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _error(self, status, code):
        self._reply(status, json.dumps({"error": {"code": code}}))

    def do_POST(self):
        if self.path not in ("/api/v1/chat/completions", "/v1/chat/completions", "/chat/completions"):
            self._error(404, "not_found")
            return
        given = self.headers.get("Authorization", "")
        expected = "Bearer " + self.config.gateway_token
        if not hmac.compare_digest(given, expected):
            self._error(401, "invalid_gateway_token")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._error(400, "invalid_length")
            return
        if length <= 0 or length > 1_000_000:
            self._error(413, "request_too_large")
            return
        try:
            body = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._error(400, "invalid_json")
            return
        if not isinstance(body, dict) or body.get("model") not in self.config.allowed_models:
            self._error(403, "model_not_allowed")
            return
        request = urllib.request.Request(
            self.config.upstream,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + self.config.provider_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "HTTP-Referer": "https://opencode.ai",
                "X-Title": "Ralph local proof",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                payload = response.read()
                self._reply(response.status, payload, response.headers.get("Content-Type", "application/json"))
        except urllib.error.HTTPError as error:
            self._reply(error.code, error.read() or b'{"error":{"code":"upstream_error"}}',
                        error.headers.get("Content-Type", "application/json"))
        except (urllib.error.URLError, TimeoutError):
            self._error(502, "upstream_unavailable")


def make_server(config):
    handler = type("ConfiguredGatewayHandler", (GatewayHandler,), {"config": config})
    return ThreadingHTTPServer((config.host, config.port), handler)


def main():
    config = config_from_env()
    server = make_server(config)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
