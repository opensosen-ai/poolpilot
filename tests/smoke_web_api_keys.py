#!/usr/bin/env python3
"""Drive the web console's /api/apikey-accounts endpoint and check the result."""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_sub2api_server
import webui

sub_srv, sub_base = mock_sub2api_server.start_server(port=18088)

TMP = tempfile.mkdtemp(prefix="poolpilot-web-test-")
server = webui.ThreadingHTTPServer(("127.0.0.1", 18902), webui.Handler)
server.cfg = {
    "site": sub_base,
    "admin_key": "admin-test-key",
    "group_ids": [4],
    "web_settings_path": os.path.join(TMP, "web-settings.json"),
    "vault_path": os.path.join(TMP, "accounts-vault.json"),
}
threading.Thread(target=server.serve_forever, daemon=True).start()


def post(path, payload):
    req = urllib.request.Request(
        "http://127.0.0.1:18902" + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


data = post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_base_url": "https://relay.example.com/v1",
    "api_key_platform": "anthropic",
    "api_key_prefix": "myrelay",
    "model_mapping": "claude-3-5-sonnet=claude-3-7-sonnet",
    "api_key_text": "sk-web1\nsk-web2\n",
})
assert data["success"] == 2 and data["failed"] == 0, data

created = mock_sub2api_server.STATE["created"]
assert [c["name"] for c in created] == ["myrelay-1", "myrelay-2"], created
assert created[0]["platform"] == "anthropic", created[0]
assert created[0]["type"] == "apikey", created[0]
assert created[0]["group_ids"] == [4], created[0]
assert created[0]["credentials"]["base_url"] == "https://relay.example.com/v1", created[0]
assert created[0]["credentials"]["model_mapping"] == {"claude-3-5-sonnet": "claude-3-7-sonnet"}, created[0]

# API Key 标签页的映射框（api_key_model_mapping）必须优先于账号导入页的 model_mapping。
mock_sub2api_server.STATE["created"].clear()
post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_base_url": "https://relay.example.com/v1",
    "model_mapping": "from-account-tab=should-not-win",
    "api_key_model_mapping": "from-key-tab=should-win",
    "api_key_text": "sk-web3\n",
})
created = mock_sub2api_server.STATE["created"]
assert created[0]["credentials"]["model_mapping"] == {"from-key-tab": "should-win"}, created[0]

# 空映射（Bohrium 预设）时不写 model_mapping → sub2api 放行全部模型。
mock_sub2api_server.STATE["created"].clear()
post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_base_url": "https://open.bohrium.com/openapi/model-gateway/v1",
    "api_key_prefix": "bohrium",
    "api_key_model_mapping": "",
    "model_mapping": "",
    "api_key_text": "cpa_test\n",
})
created = mock_sub2api_server.STATE["created"]
assert "model_mapping" not in created[0]["credentials"], created[0]

# --- 导入成功的 key 从输入框清除；重复导入同一批 key 只更新不新建 ---
reimport = post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_kind": "boh",
    "api_key_base_url": "https://relay.example.com/v1",
    "api_key_platform": "anthropic",
    "api_key_prefix": "myrelay",
    "api_key_text": "sk-web1\nsk-web2\n",
})
assert reimport["created"] == 0 and reimport["updated"] == 2 and reimport["failed"] == 0, reimport
assert reimport["remaining_text"] == "", reimport["remaining_text"]
assert [a["action"] for a in reimport["results"]] == ["updated", "updated"], reimport["results"]

# --- 失败的行保留在 remaining_text（并写入对应草稿），成功的行被清除 ---
mock_sub2api_server.STATE["fail_names"] = {"failtest-2"}
failed_import = post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_kind": "hf",
    "api_key_base_url": "https://router.huggingface.co/v1",
    "api_key_prefix": "failtest",
    "api_key_text": "hf-f1\nhf-f2\n",
})
assert failed_import["created"] == 1 and failed_import["failed"] == 1, failed_import
assert failed_import["remaining_text"] == "hf-f2", repr(failed_import["remaining_text"])
with open(os.path.join(TMP, "hf-apikeys-draft.txt"), encoding="utf-8") as fh:
    assert fh.read() == "hf-f2"
# 成功的行导入后再导入应走更新
mock_sub2api_server.STATE["fail_names"] = set()
again = post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_kind": "hf",
    "api_key_base_url": "https://router.huggingface.co/v1",
    "api_key_prefix": "failtest",
    "api_key_text": "hf-f1\n",
})
assert again["created"] == 0 and again["updated"] == 1, again
assert again["remaining_text"] == "", again["remaining_text"]

# Empty key list must be rejected with a clear 400.
try:
    post("/api/apikey-accounts", {"site": sub_base, "admin_key": "k", "api_key_text": "   "})
    raise AssertionError("expected 400 for empty key list")
except urllib.error.HTTPError as exc:
    assert exc.code == 400, exc.code

# /api/apikey-models: upstream gateway model list via the web endpoint
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as _THS

class _ModelsHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, fmt, *args): pass
    def do_GET(self):
        raw = json.dumps({"data": [{"id": "m1", "display_name": "M1", "protocols": ["chat"]}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

_models_srv = _THS(("127.0.0.1", 0), _ModelsHandler)
threading.Thread(target=_models_srv.serve_forever, daemon=True).start()
_models_base = f"http://127.0.0.1:{_models_srv.server_address[1]}/v1"
models_data = post("/api/apikey-models", {"api_key_base_url": _models_base, "api_key_text": "sk-x\n"})
assert [m["id"] for m in models_data["models"]] == ["m1"], models_data
_models_srv.shutdown()

print("WEB OK", data["results"])
server.shutdown()
sub_srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
