#!/usr/bin/env python3
"""Imported apikey management: list imported keys, query balance, delete empty/low-balance keys."""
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
sys.path.insert(0, str(ROOT / "tests"))

import mock_sub2api_server  # noqa: E402
import poolpilot as g  # noqa: E402
import webui  # noqa: E402

BOH_BASE = "https://open.bohrium.com/openapi/model-gateway/v1"
KEY_USABLE = "cpa_usable_key"
KEY_EMPTY = "cpa_empty_key"
KEY_LOW = "cpa_low_key"
KEY_LEGACY = "cpa_legacy_key"   # 只有明文 key，sub2api 里没有 extra 指纹（旧数据）

BALANCES = {
    KEY_USABLE: {"balance": "5.00", "balance_cny": "5.00", "currency": "CNY", "photon": 100, "user_id": 1},
    KEY_EMPTY: {"balance": "0.00", "balance_cny": "0.00", "currency": "CNY", "photon": 0, "user_id": 1},
    KEY_LOW: {"balance": "0.00", "balance_cny": "0.00", "currency": "CNY", "photon": 0, "user_id": 1},
}


class BohriumMock(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        token = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
        if self.path != "/openapi/model-gateway/v1/billing/balance":
            self._send(404, {"error": {"code": "not_found", "message": "Route not found"}})
            return
        if token not in BALANCES:
            self._send(401, {"error": {"code": "invalid_api_key", "message": "API key validation failed"}})
            return
        self._send(200, BALANCES[token])

    def _send(self, code, payload):
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


boh_srv = ThreadingHTTPServer(("127.0.0.1", 0), BohriumMock)
threading.Thread(target=boh_srv.serve_forever, daemon=True).start()
boh_base = f"http://127.0.0.1:{boh_srv.server_address[1]}/openapi/model-gateway/v1"

# --- 准备：mock sub2api 里已有 4 个 apikey 账号 ---
# usable / empty / low 三个账号带指纹；legacy 账号没有指纹、明文 key 只在导出接口里。
TMP = tempfile.mkdtemp(prefix="poolpilot-imported-test-")
vault_path = os.path.join(TMP, "accounts-vault.json")
store_path = os.path.join(TMP, "apikey-keys.json")

import apikey_vault  # noqa: E402

mock_sub2api_server.STATE["apikey_accounts"] = [
    {
        "id": 5101, "name": "boh-1", "platform": "openai", "type": "apikey",
        "credentials": {"base_url": boh_base},
        "extra": {"poolpilot_key_hash": g.api_key_fingerprint(KEY_USABLE)},
        "group_ids": [4], "concurrency": 10, "priority": 1, "auto_pause_on_expired": True,
    },
    {
        "id": 5102, "name": "boh-2", "platform": "openai", "type": "apikey",
        "credentials": {"base_url": boh_base},
        "extra": {"poolpilot_key_hash": g.api_key_fingerprint(KEY_EMPTY)},
        "group_ids": [4], "concurrency": 10, "priority": 1, "auto_pause_on_expired": True,
    },
    {
        "id": 5103, "name": "boh-3", "platform": "openai", "type": "apikey",
        "credentials": {"base_url": boh_base},
        "extra": {"poolpilot_key_hash": g.api_key_fingerprint(KEY_LOW)},
        "group_ids": [4], "concurrency": 10, "priority": 1, "auto_pause_on_expired": True,
    },
    {
        "id": 5104, "name": "boh-legacy", "platform": "openai", "type": "apikey",
        "credentials": {"base_url": boh_base, "api_key": KEY_LEGACY},
        "extra": {},
        "group_ids": [4], "concurrency": 10, "priority": 1, "auto_pause_on_expired": True,
    },
]
# 初始本地库只有 usable / empty / low 三个明文 key（legacy 需要靠 sync 补）
apikey_vault.upsert(store_path, [
    {"api_key": KEY_USABLE, "base_url": boh_base, "name": "boh-1", "account_id": 5101},
    {"api_key": KEY_EMPTY, "base_url": boh_base, "name": "boh-2", "account_id": 5102},
    {"api_key": KEY_LOW, "base_url": boh_base, "name": "boh-3", "account_id": 5103},
])
# KEY_LOW 其实是「余额不足」：把它的余额设成 0.005 元（小于 0.01）
BALANCES[KEY_LOW] = {"balance": "0.005", "balance_cny": "0.005", "currency": "CNY", "photon": 0, "user_id": 1}

sub_srv, sub_base = mock_sub2api_server.start_server(port=18092)

server = webui.ThreadingHTTPServer(("127.0.0.1", 18904), webui.Handler)
server.cfg = {
    "site": sub_base,
    "admin_key": "admin-test-key",
    "web_settings_path": os.path.join(TMP, "web-settings.json"),
    "vault_path": vault_path,
}
threading.Thread(target=server.serve_forever, daemon=True).start()


def post(path, payload):
    req = urllib.request.Request(
        "http://127.0.0.1:18904" + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(req, timeout=15).read())


# 1) 列出已入库 key（含 sync）：legacy 账号通过导出接口补到了明文 key
listed = post("/api/imported-keys/list", {"site": sub_base, "admin_key": "admin-test-key", "sync": True})
by_id = {item["account_id"]: item for item in listed["items"]}
assert len(by_id) == 4, sorted(by_id)
assert by_id[5101]["has_key"] and by_id[5101]["masked_key"], by_id[5101]
assert by_id[5104]["has_key"], f"legacy account should be synced from export: {by_id[5104]}"
assert by_id[5101]["base_url_provider"] == "boh", by_id[5101]

# 2) 查询余额并分类：usable / empty / low
balance = post("/api/imported-keys/balance", {"site": sub_base, "admin_key": "admin-test-key", "sync": True, "min_balance": 0.01})
res = {item["account_id"]: item for item in balance["items"]}
assert res[5101]["status"] == "usable", res[5101]
assert res[5102]["status"] == "empty", res[5102]
assert res[5103]["status"] == "low", res[5103]
assert res[5104]["ok"] is False and res[5104]["status"] == "error", res[5104]  # unknown key -> 401

# 3) 一键删除：删除 status 为 empty / low 的账号（5102, 5103）
to_delete = [aid for aid, item in res.items() if item["status"] in ("empty", "low")]
assert sorted(to_delete) == [5102, 5103], to_delete
deleted = post("/api/imported-keys/delete", {"site": sub_base, "admin_key": "admin-test-key", "account_ids": to_delete})
assert sorted(deleted["deleted"]) == [5102, 5103], deleted
assert not deleted["failed"], deleted
remaining_ids = {a["id"] for a in mock_sub2api_server.STATE["apikey_accounts"]}
assert remaining_ids == {5101, 5104}, remaining_ids
# 本地密钥库同步移除了被删账号的 key
assert set(apikey_vault.load(store_path)) == {
    g.api_key_fingerprint(KEY_USABLE),
    g.api_key_fingerprint(KEY_LEGACY),
}, list(apikey_vault.load(store_path))

# 4) 再次查询：剩余 2 个
again = post("/api/imported-keys/balance", {"site": sub_base, "admin_key": "admin-test-key", "sync": False})
assert {item["account_id"] for item in again["items"]} == {5101, 5104}, again["items"]

# 5) classify_balance 边界
assert g.classify_balance("boh", {"ok": True, "balance": "0", "balance_cny": "0", "photon": 0}) == ("empty", 0.0)
assert g.classify_balance("boh", {"ok": True, "balance": "0", "balance_cny": "0", "photon": 5})[0] == "usable"  # 5 光子 = ¥0.05
assert g.classify_balance("boh", {"ok": False, "error": "x"}) == ("error", None)

print("IMPORTED KEYS OK", sorted(by_id), "deleted", sorted(deleted["deleted"]))

# 6) async 后台任务模式 + 进度轮询
server2 = webui.ThreadingHTTPServer(("127.0.0.1", 18905), webui.Handler)
server2.cfg = dict(server.cfg)
threading.Thread(target=server2.serve_forever, daemon=True).start()


def post2(path, payload):
    req = urllib.request.Request(
        "http://127.0.0.1:18905" + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(req, timeout=15).read())


import time  # noqa: E402

job = post2("/api/imported-keys/balance", {"site": sub_base, "admin_key": "admin-test-key", "async": True, "sync": False})
assert job.get("job_id"), job
for _ in range(50):
    state = json.loads(urllib.request.urlopen(f"http://127.0.0.1:18905/api/imported-keys/balance-job/{job['job_id']}", timeout=15).read())
    if state.get("status") != "running":
        break
    time.sleep(0.1)
assert state["status"] == "done", state
assert state["done"] == state["total"] == 2, state
assert {item["account_id"] for item in state["items"]} == {5101, 5104}, state["items"]

# 7) 批量删除失败时回退逐条删除（模拟老版本 sub2api 无 batch-delete）
mock_sub2api_server.STATE["no_batch_delete"] = True
mock_sub2api_server.STATE["apikey_accounts"].append({
    "id": 5105, "name": "boh-dup", "platform": "openai", "type": "apikey",
    "credentials": {"base_url": boh_base}, "extra": {}, "group_ids": [4],
})
res2 = post2("/api/imported-keys/delete", {"site": sub_base, "admin_key": "admin-test-key", "account_ids": [5105]})
assert res2["deleted"] == [5105] and not res2["failed"], res2
assert 5105 not in {a["id"] for a in mock_sub2api_server.STATE["apikey_accounts"]}

print("ASYNC + BATCH FALLBACK OK")
server2.shutdown()

server.shutdown()
sub_srv.shutdown()
boh_srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
