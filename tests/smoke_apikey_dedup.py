#!/usr/bin/env python3
"""Duplicate API Key handling: existing base_url + key fingerprint must be updated, not re-created.

真实 sub2api 的账号列表接口会把 credentials.api_key 脱敏剔除，所以去重依赖账号
extra 里保存的 key 指纹（poolpilot_key_hash）。本测试的 mock 同样模拟了脱敏行为。
"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_sub2api_server
import poolpilot as g

BASE = "https://relay.example.com/v1"
DUP_HASH = g.api_key_fingerprint("sk-dup")

# Pre-seed one existing apikey account that matches an incoming key.
# 模拟真实 sub2api 列表返回：credentials 里没有 api_key，只有 extra 里的指纹。
mock_sub2api_server.STATE["apikey_accounts"] = [
    {
        "id": 8001,
        "name": "relay-1",
        "notes": "keep me",
        "platform": "openai",
        "type": "apikey",
        "credentials": {"base_url": BASE},
        "extra": {"import_source": "poolpilot", "poolpilot_key_hash": DUP_HASH},
        "group_ids": [4],
        "concurrency": 10,
        "priority": 1,
        "auto_pause_on_expired": True,
    },
]

# 兼容未脱敏的响应：凭证里有 api_key 但 extra 没有指纹时也能算出一致身份
assert g.Sub2APIAdmin._api_key_identity({"base_url": BASE + "/", "api_key": "sk-x"}, {}) == (
    BASE.lower(), g.api_key_fingerprint("sk-x")
)
assert g.Sub2APIAdmin._api_key_identity({"base_url": BASE}, {"poolpilot_key_hash": DUP_HASH}) == (
    BASE.lower(), DUP_HASH
)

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

# The duplicate key must have been updated via PUT against the existing account id.
updates = mock_sub2api_server.STATE["updated"]
assert len(updates) == 1, updates
assert updates[0]["id"] == 8001, updates[0]
# 原名称保留，不被新前缀覆盖
assert updates[0]["payload"]["name"] == "relay-1", updates[0]["payload"]
assert updates[0]["payload"]["credentials"]["api_key"] == "sk-dup"
# 新创建的账号 extra 里必须带 key 指纹
assert created[0]["extra"].get("poolpilot_key_hash") == g.api_key_fingerprint("sk-new"), created[0]["extra"]

# 再次导入同一批 key：全部走更新，不新建
mock_sub2api_server.STATE["updated"].clear()
code = g.import_api_key_accounts_cli(args, {})
assert code == 0, code
assert len(mock_sub2api_server.STATE["created"]) == 1, "re-import must not create new accounts"
assert len(mock_sub2api_server.STATE["updated"]) == 2, mock_sub2api_server.STATE["updated"]

# 失败行保留逻辑
failed_line = g.remaining_api_key_text(
    "sk-new\nsk-dup\nsk-bad\n# comment\n",
    {g.api_key_fingerprint("sk-bad")},
)
assert failed_line == "sk-bad", repr(failed_line)

print("DEDUP OK created=%s updated_ids=%s" % (created_keys, [u["id"] for u in updates]))
sub_srv.shutdown()