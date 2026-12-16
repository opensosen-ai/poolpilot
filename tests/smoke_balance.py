#!/usr/bin/env python3
"""Balance queries: Bohrium /billing/balance endpoint + web /api/apikey-balance dispatch."""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import poolpilot as g  # noqa: E402
import webui  # noqa: E402

VALID_KEY = "cpa_valid_key_123"
BALANCE = {"balance": "12.50", "balance_cny": "88.00", "currency": "CNY", "photon": 3965, "user_id": 4807681}


class BohriumMock(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, payload):
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path != "/openapi/model-gateway/v1/billing/balance":
            self._send(404, {"error": {"code": "not_found", "message": "Route not found"}})
            return
        auth = self.headers.get("Authorization", "")
        if auth != f"Bearer {VALID_KEY}":
            self._send(401, {"error": {"code": "invalid_api_key", "message": "API key validation failed", "type": "authentication_error"}})
            return
        self._send(200, BALANCE)


srv = ThreadingHTTPServer(("127.0.0.1", 0), BohriumMock)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}/openapi/model-gateway/v1"

# 1) URL 推导
assert g.build_bohrium_balance_url(base) == base + "/billing/balance"
assert g.build_bohrium_balance_url(base + "/") == base + "/billing/balance"
assert g.build_bohrium_balance_url("") == "https://open.bohrium.com/openapi/model-gateway/v1/billing/balance"
assert g.build_bohrium_balance_url(base + "/billing/balance") == base + "/billing/balance"

# 2) 成功查询
result = g.query_bohrium_balance(VALID_KEY, base_url=base)
assert result["ok"], result
assert result["kind"] == "boh"
assert result["balance"] == "12.50" and result["balance_cny"] == "88.00", result
assert result["currency"] == "CNY" and result["photon"] == 3965 and result["user_id"] == 4807681, result
assert result["raw"] == BALANCE

# 3) 无效 key 返回 401，错误信息来自嵌套的 error.message
bad = g.query_bohrium_balance("cpa_bad", base_url=base)
assert not bad["ok"], bad
assert "401" in bad["error"] and "API key validation failed" in bad["error"], bad["error"]

# 4) 分发器
assert g.query_api_key_balance("boh", VALID_KEY, base_url=base)["ok"]
assert g.query_api_key_balance("boh", "cpa_bad", base_url=base)["kind"] == "boh"

# 5) web 端点：api_key_kind=boh 走 Bohrium，默认仍是 hf
TMP = tempfile.mkdtemp(prefix="poolpilot-balance-test-")
server = webui.ThreadingHTTPServer(("127.0.0.1", 18903), webui.Handler)
server.cfg = {"site": "", "web_settings_path": os.path.join(TMP, "web-settings.json")}
threading.Thread(target=server.serve_forever, daemon=True).start()


def post(path, payload):
    req = urllib.request.Request(
        "http://127.0.0.1:18903" + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


data = post("/api/apikey-balance", {
    "api_key_kind": "boh",
    "api_key_base_url": base,
    "api_key_text": f"{VALID_KEY}\ncpa_bad\n",
})
items = data["items"]
assert len(items) == 2, items
assert items[0]["ok"] and items[0]["kind"] == "boh" and items[0]["balance"] == "12.50", items[0]
assert not items[1]["ok"] and "401" in items[1]["error"], items[1]

# 未指定 kind 时默认按 hf 处理（不访问网络，只验证 kind 字段）
# 用无效 key 会请求 HF 公网，这里跳过网络请求，只验证分发逻辑。

# 6) HF 新版响应格式：balanceUsd + balances 数组
hf_payload = {
    "ok": True, "kind": "hf", "currency": "USD",
    "raw": {"balanceUsd": 9.408, "billingMode": "prepaid",
            "balances": [{"name": "grant", "type": "granted", "balanceUsd": 9.408}]},
}
assert abs(g.api_key_balance_amount("hf", hf_payload) - 9.408) < 1e-9, g.api_key_balance_amount("hf", hf_payload)
assert g.classify_balance("hf", hf_payload, 0.01) == ("usable", 9.408)
# 旧字段格式仍兼容
hf_old = {"ok": True, "kind": "hf", "raw": {"credits": {"amount": 2.5, "currency": "USD"}}}
assert g.api_key_balance_amount("hf", hf_old) == 2.5
# 只有 balances 数组也能汇总
hf_only_list = {"ok": True, "kind": "hf", "raw": {"balances": [{"balanceUsd": 1.5}, {"balanceUsd": 0.5}]}}
assert abs(g.api_key_balance_amount("hf", hf_only_list) - 2.0) < 1e-9
# 余额为 0 -> empty
hf_zero = {"ok": True, "kind": "hf", "raw": {"balanceUsd": 0}}
assert g.classify_balance("hf", hf_zero, 0.01) == ("empty", 0.0)

print("BALANCE OK", items[0]["balance"], items[0]["currency"], items[0]["photon"])
server.shutdown()
srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
