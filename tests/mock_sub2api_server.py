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
    # 已存在的 apikey 账号，用于去重测试（按 base_url + key 指纹匹配）
    "apikey_accounts": [],
    # 创建时对这些 name 返回失败（测试失败行保留用）
    "fail_names": set(),
    "deleted": [],
}

# 模拟真实 sub2api：列表接口会把 credentials 里的敏感键剔除（只留 credentials_status）
SENSITIVE_CREDENTIAL_KEYS = ("api_key",)


def _redact_account(account: dict) -> dict:
    credentials = dict(account.get("credentials") or {})
    status = dict(account.get("credentials_status") or {})
    for key in SENSITIVE_CREDENTIAL_KEYS:
        if credentials.get(key):
            status["has_" + key] = True
            credentials.pop(key, None)
    copy = dict(account)
    copy["credentials"] = credentials
    if status:
        copy["credentials_status"] = status
    return copy


def _sorted_accounts(query: dict) -> list[dict]:
    """Sort apikey accounts the way real sub2api list/export do (sort_by=id|name)."""
    items = list(STATE["apikey_accounts"])
    sort_by = (query.get("sort_by") or ["name"])[0]
    sort_order = (query.get("sort_order") or ["asc"])[0].lower()
    if sort_by == "id":
        items.sort(key=lambda a: int(a.get("id") or 0))
    else:
        items.sort(key=lambda a: (str(a.get("name") or ""), int(a.get("id") or 0)))
    if sort_order == "desc":
        items.reverse()
    return items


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
                items = [_redact_account(account) for account in _sorted_accounts(query)]
            else:
                items = STATE["existing"] if STATE["existing"] else []
            self._send_json(200, {"code": 0, "message": "success", "data": {"items": items, "total": len(items), "page": 1, "page_size": 500}})
            return
        if parsed.path == "/api/v1/admin/accounts/data":
            query = urllib.parse.parse_qs(parsed.query)
            account_type = (query.get("type") or [""])[0]
            if account_type and account_type != "apikey":
                accounts = []
            else:
                # 真实 sub2api 的导出项不含 id 字段；顺序与列表接口一致
                accounts = []
                for account in _sorted_accounts(query):
                    exported = {k: v for k, v in account.items() if k != "id"}
                    accounts.append(exported)
            self._send_json(200, {"code": 0, "message": "success", "data": {
                "type": "sub2api-data", "version": 1, "exported_at": "mock",
                "proxies": [], "accounts": accounts,
            }})
            return
        self._send_json(404, {"code": 404, "message": "not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/v1/admin/accounts/batch":
            body = self._read_json()
            results = []
            for item in body.get("accounts", []):
                if str(item.get("name") or "") in STATE.get("fail_names", set()):
                    results.append({"name": item.get("name"), "success": False, "error": "mock create failed"})
                    continue
                account_id = STATE["next_id"]
                STATE["next_id"] += 1
                STATE["created"].append(item)
                if str(item.get("type") or "") == "apikey":
                    stored = dict(item)
                    stored["id"] = account_id
                    STATE["apikey_accounts"].append(stored)
                results.append({"name": item.get("name"), "id": account_id, "success": True})
            failed = sum(1 for item in results if not item.get("success"))
            self._send_json(200, {"code": 0, "message": "success", "data": {
                "total": len(results), "success": len(results) - failed, "failed": failed, "results": results
            }})
            return
        if parsed.path == "/api/v1/admin/accounts/batch-delete":
            if STATE.get("no_batch_delete"):
                self._read_json()
                self._send_json(404, {"code": 404, "message": "not found"})
                return
            body = self._read_json()
            ids = [int(x) for x in (body.get("account_ids") or [])]
            before = {a.get("id") for a in STATE["apikey_accounts"]}
            success_ids = [i for i in ids if i in before]
            failed_ids = [i for i in ids if i not in before]
            STATE["apikey_accounts"] = [a for a in STATE["apikey_accounts"] if a.get("id") not in success_ids]
            STATE["deleted"].extend(success_ids)
            self._send_json(200, {"code": 0, "message": "success", "data": {
                "total": len(ids),
                "success": len(success_ids),
                "failed": len(failed_ids),
                "success_ids": success_ids,
                "failed_ids": failed_ids,
                "errors": [{"account_id": i, "error": "account not found"} for i in failed_ids],
            }})
            return
        self._read_json()
        self._send_json(404, {"code": 404, "message": "not found"})

    def do_PUT(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/v1/admin/accounts/"):
            account_id = int(parsed.path.rsplit("/", 1)[-1])
            body = self._read_json()
            STATE["updated"].append({"id": account_id, "payload": body})
            for account in STATE["apikey_accounts"]:
                if account.get("id") == account_id:
                    account.update(body)
                    break
            self._send_json(200, {"code": 0, "message": "success", "data": {"id": account_id}})
            return
        self._send_json(404, {"code": 404, "message": "not found"})

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/v1/admin/accounts/"):
            try:
                account_id = int(parsed.path.rsplit("/", 1)[-1])
            except ValueError:
                account_id = None
            before = len(STATE["apikey_accounts"])
            STATE["apikey_accounts"] = [a for a in STATE["apikey_accounts"] if a.get("id") != account_id]
            STATE["deleted"].append(account_id)
            self._send_json(200, {"code": 0, "message": "success", "data": {}})
            return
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
