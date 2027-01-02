"""Host-side OpenRouter gateway: provider key never enters a worker."""

import fcntl
import hmac
import json
import os
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.error
import urllib.request


DEFAULT_UPSTREAM = "https://openrouter.ai/api/v1/chat/completions"
ALLOWED_PAYLOAD_FIELDS = {
    "model", "messages", "temperature", "max_tokens", "max_completion_tokens",
    "top_p", "frequency_penalty", "presence_penalty", "stop", "stream",
    "stream_options", "tools", "tool_choice", "parallel_tool_calls",
    "response_format", "seed", "user", "n", "logprobs", "top_logprobs",
    "reasoning_effort", "verbosity",
}


def filter_upstream_payload(body, allowed_models):
    if not isinstance(body, dict) or body.get("model") not in allowed_models:
        raise ValueError("model_not_allowed")
    payload = {key: value for key, value in body.items() if key in ALLOWED_PAYLOAD_FIELDS}
    if not isinstance(payload.get("messages"), list):
        raise ValueError("messages_required")
    return payload


class GatewayConfig:
    def __init__(self, provider_key, gateway_token, allowed_models, upstream=DEFAULT_UPSTREAM,
                 host="127.0.0.1", port=8788, max_requests=20, usage_file=None):
        if not provider_key or not gateway_token or not allowed_models:
            raise ValueError("provider key, gateway token, and allowed models are required")
        if max_requests is not None and int(max_requests) < 1:
            raise ValueError("max_requests must be positive")
        if max_requests is not None and not usage_file:
            raise ValueError("durable usage_file is required when max_requests is set")
        self.provider_key = provider_key
        self.gateway_token = gateway_token
        self.allowed_models = set(allowed_models)
        self.upstream = upstream
        self.host = host
        self.port = int(port)
        self.max_requests = int(max_requests) if max_requests is not None else None
        self.usage_file = usage_file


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
    usage_file = os.environ.get("RALPH_GATEWAY_USAGE_FILE")
    if not usage_file:
        raise SystemExit("set RALPH_GATEWAY_USAGE_FILE so request budgets survive restarts")
    return GatewayConfig(
        key, token, allowed,
        upstream=os.environ.get("RALPH_GATEWAY_UPSTREAM", DEFAULT_UPSTREAM),
        host=os.environ.get("RALPH_GATEWAY_HOST", "127.0.0.1"),
        port=os.environ.get("RALPH_GATEWAY_PORT", "8788"),
        max_requests=int(os.environ.get("RALPH_GATEWAY_MAX_REQUESTS", "20")),
        usage_file=usage_file,
    )


def _reserve_request(config):
    if config.max_requests is None:
        return
    path = os.path.abspath(config.usage_file)
    lock_path = path + ".lock"
    with open(lock_path, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as file:
                        data = json.load(file)
                except (json.JSONDecodeError, UnicodeDecodeError) as error:
                    raise OSError("corrupt usage state") from error
                used = data.get("used") if isinstance(data, dict) else None
                if type(used) is not int or used < 0:
                    raise OSError("corrupt usage state")
            else:
                used = 0
            if used >= config.max_requests:
                raise PermissionError("budget_exhausted")
            fd, temp = tempfile.mkstemp(prefix=".gateway-usage-", dir=os.path.dirname(path))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump({"used": used + 1, "max_requests": config.max_requests}, file)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temp, path)
                directory_fd = os.open(os.path.dirname(path) or ".", os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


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
        try:
            payload = filter_upstream_payload(body, self.config.allowed_models)
        except ValueError as error:
            self._error(403 if str(error) == "model_not_allowed" else 400, str(error))
            return
        try:
            _reserve_request(self.config)
        except PermissionError:
            self._error(429, "gateway_budget_exhausted")
            return
        except OSError:
            self._error(503, "gateway_usage_store_unavailable")
            return
        request = urllib.request.Request(
            self.config.upstream,
            data=json.dumps(payload).encode("utf-8"),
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
