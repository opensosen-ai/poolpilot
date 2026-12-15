#!/usr/bin/env python3
"""Key store sync must align list/export by id order (not by name), keep multi-account keys,
and dedup import must update every legacy account sharing the same key."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import apikey_vault  # noqa: E402
import mock_sub2api_server  # noqa: E402
import poolpilot as g  # noqa: E402

BOH = "https://open.bohrium.com/openapi/model-gateway/v1"
TMP = tempfile.mkdtemp(prefix="poolpilot-sync-align-")
store_path = os.path.join(TMP, "apikey-keys.json")

# 同名组（boh-1）里有 3 个账号，其中两个共用同一把 key（K1），另一个是 K2。
# 另一个同名组（hf-1）有 2 个账号，各有一把不同 key（K3、K4），base_url 不同。
# 所有账号的 extra 都没有 poolpilot_key_hash（旧数据）；导出不含 id 字段。
mock_sub2api_server.STATE["apikey_accounts"] = [
    {"id": 6001, "name": "boh-1", "platform": "openai", "type": "apikey",
     "credentials": {"base_url": BOH, "api_key": "K1"}, "extra": {}, "group_ids": [4]},
    {"id": 6002, "name": "boh-1", "platform": "openai", "type": "apikey",
     "credentials": {"base_url": BOH, "api_key": "K1"}, "extra": {}, "group_ids": [4]},
    {"id": 6003, "name": "boh-1", "platform": "openai", "type": "apikey",
     "credentials": {"base_url": BOH, "api_key": "K2"}, "extra": {}, "group_ids": [4]},
    {"id": 6004, "name": "hf-1", "platform": "openai", "type": "apikey",
     "credentials": {"base_url": "https://router.huggingface.co", "api_key": "K3"}, "extra": {}, "group_ids": [4]},
    {"id": 6005, "name": "hf-1", "platform": "openai", "type": "apikey",
     "credentials": {"base_url": "https://router.huggingface.co/v1", "api_key": "K4"}, "extra": {}, "group_ids": [4]},
]

sub_srv, sub_base = mock_sub2api_server.start_server(port=18094)
admin = g.Sub2APIAdmin(sub_base, "admin-test-key")

# 1) 同步：按 id 顺序逐位配对（导出不含 id，需从列表对齐）
result = g.sync_api_key_store(admin, store_path)
assert result["ok"] and result["exported"] == 4, result  # 4 把不同 key
store = apikey_vault.load(store_path)
assert len(store) == 4, list(store)

h1 = g.api_key_fingerprint("K1")
h2 = g.api_key_fingerprint("K2")
h3 = g.api_key_fingerprint("K3")
h4 = g.api_key_fingerprint("K4")
# K1 对应两个账号 [6001, 6002]（一把 key 多账号）
assert store[h1]["account_ids"] == [6001, 6002], store[h1]
# K2 对应 [6003]（同名组内另一把 key 不能错配到 6001）
assert store[h2]["account_ids"] == [6003], store[h2]
assert store[h3]["account_ids"] == [6004], store[h3]
assert store[h4]["account_ids"] == [6005], store[h4]

# 2) 库存清单：每个账号都能通过 account_ids 找到自己的明文 key，无缺失
inventory = g.build_imported_key_inventory(admin, store_path)
by_id = {item["account_id"]: item for item in inventory["items"]}
assert len(by_id) == 5, sorted(by_id)
for aid in (6001, 6002):
    assert by_id[aid]["has_key"] and by_id[aid]["api_key"] == "K1", by_id[aid]
assert by_id[6003]["api_key"] == "K2", by_id[6003]
assert by_id[6004]["api_key"] == "K3", by_id[6004]
assert by_id[6005]["api_key"] == "K4", by_id[6005]

# 3) 重复导入 K1：应更新 6001 和 6002 两个账号（都写回指纹），不新建
payloads = g.build_api_key_accounts(["K1"], BOH, name_prefix="boh", group_ids=[4])
legacy = apikey_vault.account_ids_map(store_path)
resp = admin.import_api_key_accounts_dedup(payloads, legacy_account_ids=legacy)
assert resp["created"] == 0 and resp["updated"] == 2 and resp["failed"] == 0, resp
updated_ids = sorted(item["account_id"] for item in resp["results"])
assert updated_ids == [6001, 6002], resp["results"]
# 两个账号的 extra 都被写入了指纹
for account in mock_sub2api_server.STATE["apikey_accounts"]:
    if account["id"] in (6001, 6002):
        assert account["extra"].get(g.API_KEY_HASH_EXTRA_KEY) == h1, account
# 没有误更新 6003
assert 6003 not in [item["account_id"] for item in resp["results"]]

# 4) 再次导入 K1：现在 extra 里有指纹，按指纹直接匹配（不再需要 legacy 映射），仍更新 2 个账号
resp2 = admin.import_api_key_accounts_dedup(payloads)
assert resp2["created"] == 0 and resp2["updated"] == 2, resp2
assert sorted(item["account_id"] for item in resp2["results"]) == [6001, 6002]

# 5) 删除其中一个账号后，密钥库只移除该账号 id，K1 仍保留（对应 6002）
g.delete_api_key_accounts(admin, [6001], store_path=store_path)
store = apikey_vault.load(store_path)
assert store[h1]["account_ids"] == [6002], store[h1]
# 删除最后一个账号后，K1 条目被移除
g.delete_api_key_accounts(admin, [6002], store_path=store_path)
store = apikey_vault.load(store_path)
assert h1 not in store, list(store)

print("SYNC ALIGN OK multi-account keys and position alignment verified")
sub_srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
