#!/usr/bin/env python3
"""CQL preset: base_url + model mapping aliases + force_chat_completions."""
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

import mock_sub2api_server  # noqa: E402
import poolpilot as g  # noqa: E402
import webui  # noqa: E402

TMP = tempfile.mkdtemp(prefix="poolpilot-cql-test-")
sub_srv, sub_base = mock_sub2api_server.start_server(port=18097)
server = webui.ThreadingHTTPServer(("127.0.0.1", 18908), webui.Handler)
server.cfg = {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": [4],
    "web_settings_path": os.path.join(TMP, "web-settings.json"),
    "vault_path": os.path.join(TMP, "accounts-vault.json"),
}
threading.Thread(target=server.serve_forever, daemon=True).start()


def post(path, payload):
    req = urllib.request.Request(
        "http://127.0.0.1:18908" + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(req, timeout=15).read())


mapping = "deepseek-v4.1-flash-1214=DeepSeek-V4.1-Flash-1214\ndeepseek-v4.1-flash=DeepSeek-V4.1-Flash-1214"
data = post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_kind": "cql",
    "api_key_base_url": "https://api.cql.ca/v1",
    "api_key_platform": "openai",
    "api_key_prefix": "cql",
    "api_key_model_mapping": mapping,
    "api_key_text": "cql-aaa\ncql-bbb\n",
})
assert data["created"] == 2 and data["failed"] == 0, data
created = mock_sub2api_server.STATE["created"]
assert [c["name"] for c in created] == ["cql-1", "cql-2"], created
c = created[0]
assert c["platform"] == "openai" and c["type"] == "apikey", c
assert c["credentials"]["base_url"] == "https://api.cql.ca/v1", c
assert c["credentials"]["model_mapping"] == {
    "deepseek-v4.1-flash-1214": "DeepSeek-V4.1-Flash-1214",
    "deepseek-v4.1-flash": "DeepSeek-V4.1-Flash-1214",
}, c
assert c["extra"]["openai_responses_mode"] == "force_chat_completions", c

# The page HTML must expose the CQL tab and default mapping
html = urllib.request.urlopen("http://127.0.0.1:18908/", timeout=10).read().decode("utf-8")
assert 'data-tab="cql"' in html and "CQL_DEFAULTS" in html, "CQL tab missing from page"
assert "deepseek-v4.1-flash-1214=DeepSeek-V4.1-Flash-1214" in html

# Re-import -> update, not create
mock_sub2api_server.STATE["created"].clear()
again = post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_kind": "cql", "api_key_base_url": "https://api.cql.ca/v1",
    "api_key_prefix": "cql", "api_key_model_mapping": mapping,
    "api_key_text": "cql-aaa\n",
})
assert again["created"] == 0 and again["updated"] == 1, again

# provider detection
assert g.provider_of_base_url("https://api.cql.ca/v1") == "cql"

print("CQL OK", [c["name"] for c in created])
server.shutdown()
sub_srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
