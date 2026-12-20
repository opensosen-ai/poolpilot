#!/usr/bin/env python3
"""Freepi preset: base_url + model mapping aliases + adaptive Responses mode."""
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

TMP = tempfile.mkdtemp(prefix="poolpilot-freepi-test-")
sub_srv, sub_base = mock_sub2api_server.start_server(port=18098)
server = webui.ThreadingHTTPServer(("127.0.0.1", 18909), webui.Handler)
server.cfg = {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": [4],
    "web_settings_path": os.path.join(TMP, "web-settings.json"),
    "vault_path": os.path.join(TMP, "accounts-vault.json"),
}
threading.Thread(target=server.serve_forever, daemon=True).start()


def post(path, payload):
    req = urllib.request.Request(
        "http://127.0.0.1:18909" + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    return json.loads(urllib.request.urlopen(req, timeout=15).read())


mapping = "\n".join([
    "deepseek-v4.1-flash-1214=deepseek-v4.1-flash",
    "deepseek-v4.1-flash=deepseek-v4.1-flash",
    "deepseek-v4.1-flash-1017=deepseek-v4.1-flash",
])
data = post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_kind": "freepi",
    "api_key_base_url": "https://inference.freepi.ai/v1",
    "api_key_platform": "openai",
    "api_key_prefix": "freepi",
    "api_key_model_mapping": mapping,
    "api_key_text": "fp-aaa\nfp-bbb\n",
})
assert data["created"] == 2 and data["failed"] == 0, data
assert data["responses_mode"] == "auto", data
created = mock_sub2api_server.STATE["created"]
assert [c["name"] for c in created] == ["freepi-1", "freepi-2"], created
c = created[0]
assert c["platform"] == "openai" and c["type"] == "apikey", c
assert c["credentials"]["base_url"] == "https://inference.freepi.ai/v1", c
assert c["credentials"]["model_mapping"] == {
    "deepseek-v4.1-flash-1214": "deepseek-v4.1-flash",
    "deepseek-v4.1-flash": "deepseek-v4.1-flash",
    "deepseek-v4.1-flash-1017": "deepseek-v4.1-flash",
}, c
# 自适应：openai_responses_mode=auto（跟随 sub2api 自动探测）
assert c["extra"]["openai_responses_mode"] == "auto", c

# The page HTML must expose the Freepi tab and default mapping
html = urllib.request.urlopen("http://127.0.0.1:18909/", timeout=10).read().decode("utf-8")
assert 'data-tab="freepi"' in html and "FREEPI_DEFAULTS" in html, "Freepi tab missing from page"
assert "deepseek-v4.1-flash-1214=deepseek-v4.1-flash" in html
assert "deepseek-v4.1-flash-1017=deepseek-v4.1-flash" in html
assert "https://inference.freepi.ai/v1" in html

# Re-import -> update, not create
mock_sub2api_server.STATE["created"].clear()
again = post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_kind": "freepi", "api_key_base_url": "https://inference.freepi.ai/v1",
    "api_key_prefix": "freepi", "api_key_model_mapping": mapping,
    "api_key_text": "fp-aaa\n",
})
assert again["created"] == 0 and again["updated"] == 1, again
assert again["remaining_text"] == "", again["remaining_text"]

# Other providers keep force_chat_completions as default
mock_sub2api_server.STATE["created"].clear()
other = post("/api/apikey-accounts", {
    "site": sub_base, "admin_key": "admin-test-key", "group_ids": ["4"],
    "api_key_kind": "hf", "api_key_base_url": "https://router.huggingface.co/v1",
    "api_key_prefix": "hf", "api_key_text": "hf-zzz\n",
})
assert other["created"] == 1, other
assert mock_sub2api_server.STATE["created"][0]["extra"]["openai_responses_mode"] == "force_chat_completions"

# Case-insensitive host detection
assert g.provider_of_base_url("https://inference.freepi.ai/v1") == "freepi"
assert g.provider_of_base_url("https://INFERENCE.FREEPI.AI/v1/") == "freepi"
assert g.provider_of_base_url("https://open.bohrium.com/openapi/model-gateway/v1") == "boh"

# normalize helper
assert g.normalize_api_key_responses_mode("auto") == "auto"
assert g.normalize_api_key_responses_mode("force_responses") == "force_responses"
assert g.normalize_api_key_responses_mode("force_chat_completions") == "force_chat_completions"
assert g.normalize_api_key_responses_mode("") == "force_chat_completions"
assert g.normalize_api_key_responses_mode("bogus", default="auto") == "auto"

print("FREEPI OK", [c["name"] for c in created])
server.shutdown()
sub_srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
