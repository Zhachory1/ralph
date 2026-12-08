"""Serve one Hindsight bank with read and append-only MCP credentials."""

import hmac
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
from socket import SHUT_RDWR
from threading import BoundedSemaphore, Timer


MCP_PATH = "/mcp/ralph/"
MAX_REQUEST = 128 * 1024
MAX_RESPONSE = 8 * 1024 * 1024
READ_TIMEOUT = 10
UPSTREAM_TIMEOUT = 120
MAX_WORKERS = 16
CONTROL = {"initialize", "notifications/initialized", "ping", "tools/list"}
APPEND_TOOLS = {"retain", "sync_retain"}
APPEND_FIELDS = {"content", "context", "tags", "timestamp", "metadata"}


def unique_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate JSON field")
    return value


def invalid_constant(_):
    raise ValueError("non-JSON constant")


def access_role(authorization, reader, writer):
    actual = (authorization or "").encode()
    if hmac.compare_digest(actual, f"Bearer {writer}".encode()):
        return "writer"
    if hmac.compare_digest(actual, f"Bearer {reader}".encode()):
        return "reader"
    return None


def authorize(path, authorization, body, reader, writer):
    if path != MCP_PATH:
        return 404, None
    role = access_role(authorization, reader, writer)
    if role is None:
        return 401, None
    return authorize_request(body, role)


def authorize_request(body, role):
    try:
        request = json.loads(body, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        return 400, None
    if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0"
            or request.keys() - {"jsonrpc", "id", "method", "params"}
            or not isinstance(request.get("method"), str)):
        return 400, None
    method = request["method"]
    if method in CONTROL:
        return 200, request
    params = request.get("params")
    if method != "tools/call" or not isinstance(params, dict):
        return 403, None
    name, args = params.get("name"), params.get("arguments", {})
    if (not isinstance(name, str) or not isinstance(args, dict)
            or params.keys() - {"name", "arguments", "_meta"} or "bank_id" in args):
        return 403, None
    if name == "recall" or (role == "writer" and name in APPEND_TOOLS and not (args.keys() - APPEND_FIELDS)):
        request["params"] = {"name": name, "arguments": args}
        return 200, request
    return 403, None


class GatewayServer(ThreadingHTTPServer):
    def __init__(self, address, handler):
        self.workers = BoundedSemaphore(MAX_WORKERS)
        super().__init__(address, handler)

    def process_request(self, request, address):
        if not self.workers.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.workers.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.workers.release()


class Gateway(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(READ_TIMEOUT)
        self.upstream_socket = None
        self.deadline = self.timer(READ_TIMEOUT)

    def timer(self, seconds):
        timer = Timer(seconds, self.expire)
        timer.daemon = True
        timer.start()
        return timer

    def expire(self):
        for sock in (self.connection, self.upstream_socket):
            if sock is not None:
                try:
                    sock.shutdown(SHUT_RDWR)
                except OSError:
                    pass

    def finish(self):
        self.deadline.cancel()
        super().finish()

    def log_message(self, *_):
        pass

    def respond(self, status, body=b"", content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.respond(204 if self.path == "/health" else 405)

    def do_POST(self):
        if self.path != MCP_PATH:
            self.respond(404)
            return
        authorizations = self.headers.get_all("Authorization", [])
        role = access_role(authorizations[0] if len(authorizations) == 1 else None,
                           self.server.reader_token, self.server.writer_token)
        if role is None:
            self.respond(401)
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,7}", lengths[0])
                or self.headers.get("Transfer-Encoding")):
            self.respond(400)
            return
        length = int(lengths[0])
        if length > MAX_REQUEST:
            self.respond(413)
            return
        try:
            body = self.rfile.read(length)
        except OSError:
            self.respond(400)
            return
        code, request = authorize_request(body, role)
        if code != 200:
            self.respond(code)
            return
        headers = {"Authorization": f"Bearer {self.server.owner_token}",
                   "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        protocol = self.headers.get("MCP-Protocol-Version", "")
        if re.fullmatch(r"\d{4}-\d\d-\d\d", protocol):
            headers["MCP-Protocol-Version"] = protocol
        upstream = HTTPConnection("memory", 8888, timeout=UPSTREAM_TIMEOUT)
        self.deadline.cancel()
        self.deadline = self.timer(UPSTREAM_TIMEOUT)
        try:
            upstream.connect()
            self.upstream_socket = upstream.sock
            upstream.request("POST", MCP_PATH, json.dumps(request).encode(), headers)
            response = upstream.getresponse()
            result = response.read(MAX_RESPONSE + 1)
            content_type = response.getheader("Content-Type", "application/json")
            status = response.status
        except (HTTPException, OSError, ValueError):
            status, result, content_type = 502, b"", "application/json"
        finally:
            upstream.close()
        if len(result) > MAX_RESPONSE:
            self.respond(502)
        else:
            self.respond(status, result, content_type)


def main():
    owner, reader, writer = (os.environ[key] for key in
                             ("RALPH_MEMORY_TOKEN", "RALPH_MEMORY_READER", "RALPH_MEMORY_WRITER"))
    if len({owner, reader, writer}) != 3 or any(not re.fullmatch(r"[a-f0-9]{64}", token)
                                                for token in (owner, reader, writer)):
        raise ValueError("Memory gateway requires three distinct credentials.")
    with GatewayServer(("0.0.0.0", 8888), Gateway) as server:
        server.owner_token, server.reader_token, server.writer_token = owner, reader, writer
        server.serve_forever()


if __name__ == "__main__":
    main()
