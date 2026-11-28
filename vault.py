#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local account vault for poolpilot.

Stores the minimum fields needed for a later one-click re-login. The file is
created with mode 600; keep it on the local/private machine only.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def load(path: str | Path) -> dict[str, dict[str, Any]]:
    file = Path(path)
    with _LOCK:
        if not file.exists():
            return {}
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except Exception:
            return {}
        accounts = data.get("accounts") if isinstance(data, dict) else None
        return accounts if isinstance(accounts, dict) else {}


def save(path: str | Path, accounts: dict[str, dict[str, Any]]) -> None:
    file = Path(path)
    with _LOCK:
        file.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "updated_at": now_iso(), "accounts": accounts}
        tmp = file.with_suffix(file.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except Exception:
            pass
        os.replace(tmp, file)
        try:
            file.chmod(0o600)
        except Exception:
            pass


def upsert(path: str | Path, account: dict[str, Any], **fields: Any) -> None:
    email = str(account.get("email") or "").strip().lower()
    if not email:
        return
    with _LOCK:
        accounts = load(path)
        current = dict(accounts.get(email) or {})
        current.update({key: value for key, value in account.items() if value not in (None, "")})
        current.update(fields)
        current["email"] = email
        accounts[email] = current
        save(path, accounts)


def list_accounts(path: str | Path) -> list[dict[str, Any]]:
    accounts = load(path)
    items = list(accounts.values())
    items.sort(key=lambda item: str(item.get("last_attempt_at") or item.get("last_login_at") or ""), reverse=True)
    return items


def record_result(path: str | Path, account: dict[str, Any], result: Any) -> None:
    """Persist a finished AccountResult without importing poolpilot (avoids cycles)."""
    email = str(account.get("email") or "").strip().lower()
    if not email:
        return
    fields = {
        "last_status": getattr(result, "status", ""),
        "last_error": getattr(result, "error", ""),
        "last_plan": getattr(result, "plan_type", ""),
        "last_login_at": now_iso(),
        "last_account_id": getattr(result, "account_id", None),
        "last_workspace_name": (getattr(result, "workspace", {}) or {}).get("name", ""),
    }
    upsert(path, account, **fields)
