#!/usr/bin/env python3
"""Duplicate API Key handling: existing base_url + api_key must be updated, not re-created."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_sub2api_server
import poolpilot as g

BASE = "https://relay.example.com/v1"

# Pre-seed one existing apikey account that matches an incoming key.
mock_sub2api_server.STATE["apikey_accounts"] = [
    {
        "id": 8001,
        "name": "relay-1",
        "notes": "keep me",
        "platform": "openai",
        "type": "apikey",
        "credentials": {"base_url": BASE, "api_key": "sk-dup"},
        "extra": {"import_source": "poolpilot"},
        "group_ids": [4],
        "concurrency": 10,
        "priority": 1,
        "auto_pause_on_expired": True,
    },
]

sub_srv, sub_base = mock_sub2api_server.start_server(port=18089)

args = SimpleNamespace(
    site=sub_base, admin_key="admin-test-key", admin_email="", admin_password="",
    group_id="4", group_name="", proxy="", proxy_file="", concurrency=2, delay=0,
    retries=0, priority=1, account_concurrency=10, rate_multiplier=None,
    name_template="", model_mapping="", json_out="", report_out="", no_import=False,
    skip_existing=True, update_existing=False, all_workspaces=False, dry_run=False,
    verbose=False,
    api_key_text="sk-dup\nsk-new\n", api_key_file="", api_key_base_url=BASE,
    api_key_platform="openai", api_key_prefix="relay",
)
code = g.import_api_key_accounts_cli(args, {})
assert code == 0, code

# The duplicate key must NOT be created again.
created = mock_sub2api_server.STATE["created"]
created_keys = [c["credentials"]["api_key"] for c in created]
assert created_keys == ["sk-new"], created_keys

# It must have been updated via PUT against the existing account id.
updates = mock_sub2api_server.STATE["updated"]
assert len(updates) == 1, updates
assert updates[0]["id"] == 8001, updates[0]
# 原名称保留，不被新前缀覆盖
assert updates[0]["payload"]["name"] == "relay-1", updates[0]["payload"]
assert updates[0]["payload"]["credentials"]["api_key"] == "sk-dup"

print("DEDUP OK created=%s updated_ids=%s" % (created_keys, [u["id"] for u in updates]))
sub_srv.shutdown()