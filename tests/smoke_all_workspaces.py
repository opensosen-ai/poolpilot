#!/usr/bin/env python3
"""Ad-hoc multi-workspace smoke test."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_openai_server
import poolpilot as g
import protocol.oauth_client as om

srv, base = mock_openai_server.start_server()
os.environ["POOLPILOT_AUTH_BASE"] = base
os.environ["POOLPILOT_CHATGPT_BASE"] = base
om.build_sentinel_token = lambda *a, **k: '{"flow":"test"}'
account = g.AccountLine(
    email="mfa-test@example.com",
    password="local-test-password",
    totp_secret="JBSWY3DPEHPK3PXP",
)
results = g.login_all_workspaces(account, "", False)
print("RESULTS", len(results))
for result in results:
    print(result.status, result.error, result.workspace.get("name") if result.workspace else "", result.payload["name"] if result.payload else "")
srv.shutdown()
