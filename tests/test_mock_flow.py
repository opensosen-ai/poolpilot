#!/usr/bin/env python3
"""Mock end-to-end test: account line -> protocol login -> sub2api account payload."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_openai_server  # noqa: E402

import poolpilot  # noqa: E402
import protocol.oauth_client as oauth_module  # noqa: E402


class MockFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.base = mock_openai_server.start_server()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        os.environ["POOLPILOT_AUTH_BASE"] = self.base
        os.environ["POOLPILOT_CHATGPT_BASE"] = self.base
        self._orig_sentinel = oauth_module.build_sentinel_token
        oauth_module.build_sentinel_token = lambda *args, **kwargs: '{"flow":"test"}'

    def tearDown(self):
        oauth_module.build_sentinel_token = self._orig_sentinel
        os.environ.pop("POOLPILOT_AUTH_BASE", None)
        os.environ.pop("POOLPILOT_CHATGPT_BASE", None)

    def test_login_builds_payload(self):
        account = poolpilot.AccountLine(
            email="mfa-test@example.com",
            password="local-test-password",
            totp_secret="JBSWY3DPEHPK3PXP",
        )
        result = poolpilot.login_one(account, proxy="", verbose=False)
        self.assertEqual(result.status, "success", result.error)
        self.assertIsNotNone(result.payload)
        creds = result.payload["credentials"]
        self.assertEqual(creds["access_token"], "mock-access-token")
        self.assertEqual(creds["refresh_token"], "mock-refresh-token")
        self.assertEqual(creds["chatgpt_account_id"], "acct-mock-1")
        self.assertEqual(creds["plan_type"], "plus")
        self.assertEqual(creds["email"], "mfa-test@example.com")


if __name__ == "__main__":
    unittest.main()
