#!/usr/bin/env python3
"""Drive the web console's /api/apikey-accounts endpoint and check the result."""
import json
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_sub2api_server
import webui

sub_srv, sub_base = mock_sub2api_server.start_server(port=18088)

server = webui.ThreadingHTTPServer(("127.0.0.1", 18902), webui.Handler)
server.cfg = {"site": sub_base, "admin_key": "admin-test-key", "group_ids": [4]}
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

# Empty key list must be rejected with a clear 400.
try:
    post("/api/apikey-accounts", {"site": sub_base, "admin_key": "k", "api_key_text": "   "})
    raise AssertionError("expected 400 for empty key list")
except urllib.error.HTTPError as exc:
    assert exc.code == 400, exc.code

print("WEB OK", data["results"])
server.shutdown()
sub_srv.shutdown()
