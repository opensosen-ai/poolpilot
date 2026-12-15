#!/usr/bin/env python3
"""Minimal mock of sub2api admin API for poolpilot tests."""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {
    "created": [],
    "updated": [],
    "next_id": 9001,
    "existing": [
        {
            "id": 7001,
            "name": "mfa-test@example.com",
            "notes": "old",
            "platform": "openai",
            "type": "oauth",
            "credentials": {"email": "mfa-test@example.com", "plan_type": "free"},
            "extra": {"email": "mfa-test@example.com"},
            "group_ids": [4],
            "concurrency": 10,
            "priority": 1,
            "auto_pause_on_expired": True,
        }
    ]
    if __import__("os").environ.get("MOCK_EXISTING") == "1"
    else [],
    # 已存在的 apikey 账号，用于去重测试（按 base_url + api_key 匹配）
    "apikey_accounts": [],
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, code: int, payload: dict):
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode() or "{}")

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/v1/admin/groups/all":
            self._send_json(200, {"code": 0, "message": "success", "data": [
                {"id": 4, "name": "gpt-free", "platform": "openai", "status": "active"}
            ]})
            return
        if parsed.path == "/api/v1/admin/accounts":
            query = urllib.parse.parse_qs(parsed.query)
            account_type = (query.get("type") or [""])[0]
            if account_type == "apikey":
                items = list(STATE["apikey_accounts"])
            else:
                items = STATE["existing"] if STATE["existing"] else []
            self._send_json(200, {"code": 0, "message": "success", "data": {"items": items, "total": len(items), "page": 1, "page_size": 500}})
            return
        self._send_json(404, {"code": 404, "message": "not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/v1/admin/accounts/batch":
            body = self._read_json()
            results = []
            for item in body.get("accounts", []):
                account_id = STATE["next_id"]
                STATE["next_id"] += 1
                STATE["created"].append(item)
                results.append({"name": item.get("name"), "id": account_id, "success": True})
            self._send_json(200, {"code": 0, "message": "success", "data": {
                "total": len(results), "success": len(results), "failed": 0, "results": results
            }})
            return
        self._send_json(404, {"code": 404, "message": "not found"})

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/v1/admin/accounts/"):
            account_id = int(parsed.path.rsplit("/", 1)[-1])
            body = self._read_json()
            STATE["updated"].append({"id": account_id, "payload": body})
            self._send_json(200, {"code": 0, "message": "success", "data": {"id": account_id}})
            return
        self._send_json(404, {"code": 404, "message": "not found"})

    def do_DELETE(self):
        self._send_json(200, {"code": 0, "message": "success", "data": {}})


def start_server(host="127.0.0.1", port=0):
    server = ThreadingHTTPServer((host, port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://{host}:{server.server_address[1]}"


if __name__ == "__main__":
    import sys

    srv, base = start_server(port=int(sys.argv[1]) if len(sys.argv) > 1 else 18081)
    print(base)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        srv.shutdown()
