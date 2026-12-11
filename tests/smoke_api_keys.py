#!/usr/bin/env python3
"""End-to-end test: import upstream API Keys as sub2api `apikey` accounts.

One key per line, one shared base_url, names prefixed with a sequence number.
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_sub2api_server
import poolpilot as g

sub_srv, sub_base = mock_sub2api_server.start_server(port=18087)

args = SimpleNamespace(
    site=sub_base, admin_key="admin-test-key", admin_email="", admin_password="",
    group_id="4", group_name="", proxy="", proxy_file="", concurrency=2, delay=0,
    retries=0, priority=1, account_concurrency=10, rate_multiplier=None,
    name_template="", model_mapping="gpt-5.5=gpt-5.1-codex", json_out="",
    report_out="", no_import=False, skip_existing=True, update_existing=False,
    all_workspaces=False, dry_run=False, verbose=False,
    api_key_text="# 中转站 A\nsk-aaa111\nsk-bbb222\n\nsk-aaa111\nsk-ccc333\n",
    api_key_file="", api_key_base_url="https://relay.example.com/v1",
    api_key_platform="openai", api_key_prefix="relay",
)

code = g.import_api_key_accounts_cli(args, {})
assert code == 0, code

created = mock_sub2api_server.STATE["created"]
assert len(created) == 3, [c["name"] for c in created]

names = [c["name"] for c in created]
assert names == ["relay-1", "relay-2", "relay-3"], names

for account in created:
    assert account["platform"] == "openai", account
    assert account["type"] == "apikey", account
    assert account["group_ids"] == [4], account
    assert account["credentials"]["base_url"] == "https://relay.example.com/v1", account
    assert account["credentials"]["model_mapping"] == {"gpt-5.5": "gpt-5.1-codex"}, account

keys = [c["credentials"]["api_key"] for c in created]
assert keys == ["sk-aaa111", "sk-bbb222", "sk-ccc333"], keys

print("OK names=%s keys=%s base_url=%s" % (names, keys, created[0]["credentials"]["base_url"]))
sub_srv.shutdown()
