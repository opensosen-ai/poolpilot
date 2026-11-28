#!/usr/bin/env python3
"""Ad-hoc full import test for --all-workspaces."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_openai_server
import mock_sub2api_server
import poolpilot as g
import protocol.oauth_client as om

auth_srv, auth_base = mock_openai_server.start_server()
sub_srv, sub_base = mock_sub2api_server.start_server(port=18083)
os.environ["POOLPILOT_AUTH_BASE"] = auth_base
os.environ["POOLPILOT_CHATGPT_BASE"] = auth_base
om.build_sentinel_token = lambda *a, **k: '{"flow":"test"}'

args = SimpleNamespace(
    site=sub_base,
    admin_key="test-key",
    admin_email="",
    admin_password="",
    group_id="4",
    group_name="",
    proxy="",
    proxy_file="",
    concurrency=1,
    delay=0,
    retries=0,
    priority=1,
    account_concurrency=10,
    rate_multiplier=None,
    name_template="",
    json_out="",
    report_out="",
    no_import=False,
    skip_existing=True,
    update_existing=False,
    all_workspaces=True,
    dry_run=False,
    verbose=False,
)
account = g.AccountLine(
    email="mfa-test@example.com",
    password="local-test-password",
    totp_secret="JBSWY3DPEHPK3PXP",
)
results = g.run_batch(args, {}, [account])
print("RESULTS", len(results))
for result in results:
    print(result.status, result.error, result.payload["name"] if result.payload else "")
print("CREATED", len(mock_sub2api_server.STATE["created"]))
auth_srv.shutdown()
sub_srv.shutdown()
