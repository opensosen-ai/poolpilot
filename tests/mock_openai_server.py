#!/usr/bin/env python3
"""Minimal mock of the OpenAI auth flow used by poolpilot tests."""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {"state": "", "mfa_issued": 0, "token_calls": 0}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, code: int, payload: dict, extra_headers: dict | None = None):
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, code: int, text: str):
        raw = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode() or "{}")
        except Exception:
            return {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/oauth/authorize":
            qs = urllib.parse.parse_qs(parsed.query)
            STATE["state"] = (qs.get("state") or [""])[0]
            self.send_response(302)
            self.send_header("Location", "/log-in")
            self.send_header("Set-Cookie", "login_session=mock; Path=/; Domain=127.0.0.1")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/workspace":
            self._send_html(
                200,
                '<html><script>window.__DATA__={"workspace_id":"11111111-1111-1111-1111-111111111111"}</script></html>',
            )
            return
        if path in ("/log-in", "/log-in/password", "/mfa-challenge/factor1", "/"):
            self._send_html(200, "<html><title>mock</title></html>")
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/api/accounts/authorize/continue":
            self._read_json()
            self._send_json(200, {"continue_url": "/log-in/password", "page": {"type": "login_password"}})
            return
        if path == "/api/accounts/password/verify":
            self._read_json()
            self._send_json(200, {
                "continue_url": "/mfa-challenge/factor1",
                "page": {"type": "mfa_challenge"},
                "oai-client-auth-session": {
                    "mfa_factors": [{"id": "factor1", "factor_type": "totp"}],
                    "mfa_challenge_factors": [{"id": "factor1", "factor_type": "totp"}],
                    "workspaces": [
                        {"id": "ws-personal", "kind": "personal"},
                        {"id": "ws-org", "kind": "organization"},
                    ],
                },
            })
            return
        if path == "/api/accounts/mfa/issue_challenge":
            STATE["mfa_issued"] += 1
            self._read_json()
            self._send_json(200, {"ok": True})
            return
        if path == "/api/accounts/mfa/verify":
            import base64
            self._read_json()
            session_blob = {
                "workspaces": [
                    {"id": "11111111-1111-1111-1111-111111111111", "kind": "personal", "name": "Personal"},
                    {"id": "22222222-2222-2222-2222-222222222222", "kind": "organization", "name": "Team A"},
                ]
            }
            cookie_value = base64.b64encode(json.dumps(session_blob).encode()).decode()
            self._send_json(
                200,
                {
                    "continue_url": "/workspace",
                    "page": {"type": "workspace"},
                    "oai-client-auth-session": session_blob,
                },
                {"Set-Cookie": f"oai-client-auth-session={cookie_value}; Path=/; Domain=127.0.0.1"},
            )
            return
        if path == "/api/accounts/workspace/select":
            self._read_json()
            state = STATE["state"] or "mock-state"
            self._send_json(200, {
                "continue_url": f"http://localhost:1455/auth/callback?code=mock-code&state={state}",
                "page": {"type": "external_url"},
            })
            return
        if path == "/oauth/token":
            STATE["token_calls"] += 1
            email = "mfa-test@example.com"
            header = {"alg": "none", "typ": "JWT"}
            payload = {
                "email": email,
                "sub": "user-mock-1",
                "https://api.openai.com/auth": {
                    "chatgpt_account_id": "acct-mock-1",
                    "chatgpt_user_id": "user-mock-1",
                    "chatgpt_plan_type": "plus",
                },
            }
            import base64
            def enc(obj):
                raw = json.dumps(obj, separators=(",", ":")).encode()
                return base64.urlsafe_b64encode(raw).decode().rstrip("=")
            id_token = f"{enc(header)}.{enc(payload)}.sig"
            self._send_json(200, {
                "access_token": "mock-access-token",
                "refresh_token": "mock-refresh-token",
                "id_token": id_token,
                "expires_in": 3600,
                "token_type": "Bearer",
            })
            return
        self._send_json(404, {"error": "not found"})


def start_server(host="127.0.0.1", port=0):
    server = ThreadingHTTPServer((host, port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://{host}:{server.server_address[1]}"


if __name__ == "__main__":
    srv, base = start_server(port=18080)
    print(base)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        srv.shutdown()
