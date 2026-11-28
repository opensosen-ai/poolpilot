#!/usr/bin/env python3
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import poolpilot as g
import vault

p = os.path.join(tempfile.gettempdir(), "vault401-test.json")
vault.upsert(p, {"email": "a@example.com", "password": "p", "totp_secret": "JBSWY3DPEHPK3PXP"})


class FakeAdmin:
    def list_accounts(self):
        return [
            {
                "name": "a@example.com",
                "status": "error",
                "error_message": "HTTP 401 Unauthorized",
                "credentials": {"email": "a@example.com", "chatgpt_account_id": "x"},
            }
        ]


plan = g.build_401_relogin_plan(FakeAdmin(), p)
print(plan["401_count"], plan["queued"], [a.email for a in plan["accounts"]])
os.remove(p)
