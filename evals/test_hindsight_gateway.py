from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
import json
import socket
from threading import Thread
import unittest
from unittest.mock import patch

from bootstrap import hindsight_gateway as memory
from bootstrap.hindsight_gateway import authorize


@contextmanager
def serving(server):
    with server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class NativeMCPFixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, self.headers["Authorization"], self.headers.get("X-Bank-Id")))
        method, params = request["method"], request.get("params", {})
        if method == "initialize":
            result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "fixture", "version": "1"}}
        elif method == "tools/call" and params["name"] == "retain":
            args = params["arguments"]
            key = args.get("document_id", "appended")
            self.server.documents[key] = args["content"]
            result = {"content": [{"type": "text", "text": "stored"}], "isError": False}
        else:
            result = {"content": [{"type": "text", "text": json.dumps(self.server.documents)}], "isError": False}
        packet = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()
        body = b"event: message\ndata: " + packet + b"\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class GatewayTest(unittest.TestCase):
    reader = "example-reader"
    writer = "example-writer"

    def request(self, credential, tool, arguments=None, path="/mcp/ralph/"):
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": tool, "arguments": arguments or {}}}
        return authorize(path, f"Bearer {credential}", json.dumps(payload).encode(), self.reader, self.writer)

    def test_shared_read_and_trusted_write(self):
        for key in (self.reader, self.writer):
            self.assertEqual(self.request(key, "recall", {"query": "release decision"})[0], 200)
        self.assertEqual(self.request(self.reader, "retain", {"content": "example"})[0], 403)
        self.assertEqual(self.request(self.writer, "retain", {"content": "example"})[0], 200)
        self.assertEqual(self.request(self.writer, "sync_retain", {"content": "example"})[0], 200)

    def test_denies_admin_overwrite_other_banks_and_unknown_keys(self):
        for tool in ("update_bank", "delete_bank", "delete_document", "clear_memories"):
            self.assertEqual(self.request(self.writer, tool)[0], 403)
        for name in ("document_id", "update_mode", "bank_id"):
            self.assertEqual(self.request(self.writer, "retain", {"content": "example", name: "other"})[0], 403)
        for path in ("/mcp/other/", "/v1/default/banks/ralph/memories", "/mcp/ralph/?bank_id=other"):
            self.assertEqual(self.request(self.writer, "recall", path=path)[0], 404)
        self.assertEqual(self.request("unknown", "recall")[0], 401)

    def test_denies_ambiguous_json_and_batches(self):
        for body in (b'[{"method":"tools/call"}]',
                     b'{"jsonrpc":"2.0","method":"ping","method":"tools/call"}',
                     b'{"jsonrpc":"2.0","method":"tools/call","params":{"name":"recall","name":"retain"}}'):
            self.assertEqual(authorize("/mcp/ralph/", f"Bearer {self.reader}", body, self.reader, self.writer)[0], 400)

    def test_opencode_metadata_does_not_break_or_leave_the_gateway(self):
        data = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "recall", "arguments": {"query": "decision"},
                           "_meta": {"ai.opencode/sessionID": "fixture-session"}}}
        code, forwarded = authorize("/mcp/ralph/", f"Bearer {self.reader}", json.dumps(data).encode(),
                                    self.reader, self.writer)
        self.assertEqual(code, 200)
        self.assertNotIn("_meta", forwarded["params"])

    def test_invalid_credentials_are_rejected_before_receiving_the_body(self):
        with memory.GatewayServer(("127.0.0.1", 0), memory.Gateway) as server:
            server.reader_token, server.writer_token = self.reader, self.writer
            thread = Thread(target=server.handle_request)
            thread.start()
            try:
                with socket.create_connection(server.server_address, timeout=1) as client:
                    client.sendall(b"POST /mcp/ralph/ HTTP/1.1\r\nHost: localhost\r\n"
                                   b"Authorization: Bearer wrong\r\nContent-Length: 200\r\n\r\n")
                    self.assertIn(b" 401 ", client.recv(1024))
            finally:
                thread.join()

    def test_mcp_handshake_append_and_overwrite_protection(self):
        with serving(memory.ThreadingHTTPServer(("127.0.0.1", 0), NativeMCPFixture)) as upstream, \
             serving(memory.GatewayServer(("127.0.0.1", 0), memory.Gateway)) as gateway:
            upstream.documents, upstream.requests = {"existing": "preserve this"}, []
            gateway.reader_token, gateway.writer_token, gateway.owner_token = self.reader, self.writer, "example-owner"

            def dial(host, port, **kwargs):
                self.assertEqual((host, port), ("memory", 8888))
                return HTTPConnection("127.0.0.1", upstream.server_port, **kwargs)

            def call(token, method, params):
                conn = HTTPConnection("127.0.0.1", gateway.server_port, timeout=2)
                body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
                try:
                    conn.request("POST", memory.MCP_PATH, json.dumps(body),
                                 {"Authorization": f"Bearer {token}", "X-Bank-Id": "other"})
                    response = conn.getresponse()
                    payload = response.read()
                    if response.status == 200:
                        self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
                        payload = json.loads(payload.split(b"data: ", 1)[1])["result"]
                    return response.status, payload
                finally:
                    conn.close()

            with patch.object(memory, "HTTPConnection", side_effect=dial):
                for credential in (self.reader, self.writer):
                    self.assertEqual(call(credential, "initialize", {
                        "protocolVersion": "2025-03-26", "capabilities": {},
                        "clientInfo": {"name": "fixture", "version": "1"},
                    })[1]["protocolVersion"], "2025-03-26")
                self.assertEqual(call(self.reader, "tools/call", {
                    "name": "retain", "arguments": {"content": "unauthorized"},
                })[0], 403)
                self.assertEqual(call(self.writer, "tools/call", {
                    "name": "retain", "arguments": {"content": "new source-linked fact"},
                })[1]["content"][0]["text"], "stored")
                self.assertEqual(call(self.writer, "tools/call", {
                    "name": "retain", "arguments": {"content": "overwrite", "document_id": "existing"},
                })[0], 403)
                recalled = call(self.reader, "tools/call", {"name": "recall", "arguments": {"query": "fact"}})
            self.assertEqual(json.loads(recalled[1]["content"][0]["text"]),
                             {"existing": "preserve this", "appended": "new source-linked fact"})
            self.assertEqual(upstream.requests, [(memory.MCP_PATH, "Bearer example-owner", None)] * 4)


if __name__ == "__main__":
    unittest.main()
