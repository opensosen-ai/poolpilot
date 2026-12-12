#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Persistent web settings for PoolPilot.

The web console is the primary configuration surface. Settings are stored next
to the local vault so they survive page reloads and container restarts.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()


def settings_path(cfg: dict[str, Any]) -> Path:
    explicit = cfg.get("web_settings_path") or os.environ.get("POOLPILOT_SETTINGS_PATH")
    if explicit:
        return Path(explicit)
    vault = cfg.get("vault_path")
    if vault:
        return Path(vault).parent / "web-settings.json"
    # 与 poolpilot.default_vault_path() 保持一致：数据落在 data/ 子目录。
    return Path(__file__).resolve().parent / "data" / "web-settings.json"


def load(cfg: dict[str, Any]) -> dict[str, Any]:
    file = settings_path(cfg)
    with _LOCK:
        if not file.exists():
            return {}
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}


def save(cfg: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    file = settings_path(cfg)
    with _LOCK:
        current = load(cfg)
        for key, value in updates.items():
            if value is None:
                continue
            if key in ("admin_key", "admin_password") and str(value).strip() == "":
                continue
            if key in ("group_id", "group_ids", "group_name") and value in ("", [], None):
                continue
            current[key] = value
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(file.suffix + ".tmp")
        tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except Exception:
            pass
        os.replace(tmp, file)
        try:
            file.chmod(0o600)
        except Exception:
            pass
        cfg.update(current)
        return current


def draft_path(cfg: dict[str, Any]) -> Path:
    return settings_path(cfg).parent / "accounts-draft.txt"


def load_draft(cfg: dict[str, Any]) -> str:
    file = draft_path(cfg)
    with _LOCK:
        if not file.exists():
            return ""
        try:
            return file.read_text(encoding="utf-8")
        except Exception:
            return ""


def _write_private(file: Path, text: str) -> None:
    with _LOCK:
        file.parent.mkdir(parents=True, exist_ok=True)
        tmp = file.with_suffix(file.suffix + ".tmp")
        tmp.write_text(str(text or ""), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except Exception:
            pass
        os.replace(tmp, file)
        try:
            file.chmod(0o600)
        except Exception:
            pass


def save_draft(cfg: dict[str, Any], text: str) -> None:
    _write_private(draft_path(cfg), text)


def api_key_draft_path(cfg: dict[str, Any]) -> Path:
    return settings_path(cfg).parent / "apikeys-draft.txt"


def load_api_key_draft(cfg: dict[str, Any]) -> str:
    file = api_key_draft_path(cfg)
    with _LOCK:
        if not file.exists():
            return ""
        try:
            return file.read_text(encoding="utf-8")
        except Exception:
            return ""


def save_api_key_draft(cfg: dict[str, Any], text: str) -> None:
    _write_private(api_key_draft_path(cfg), str(text or ""))


def safe_view(cfg: dict[str, Any]) -> dict[str, Any]:
    raw_group_ids = cfg.get("group_ids")
    if not isinstance(raw_group_ids, list):
        raw_group_ids = [cfg.get("group_id")] if cfg.get("group_id") not in (None, "") else []
    group_ids = []
    for value in raw_group_ids:
        try:
            group_ids.append(int(value))
        except (TypeError, ValueError):
            continue
    return {
        "site": cfg.get("site", ""),
        "admin_email": cfg.get("admin_email", ""),
        "admin_key_set": bool(str(cfg.get("admin_key") or "").strip()),
        "admin_password_set": bool(str(cfg.get("admin_password") or "").strip()),
        "group_id": group_ids[0] if group_ids else "",
        "group_ids": group_ids,
        "group_name": cfg.get("group_name", ""),
        "proxy": cfg.get("proxy", ""),
        "concurrency": cfg.get("concurrency", 1),
        "model_mapping": cfg.get("model_mapping", ""),
        "api_key_base_url": cfg.get("api_key_base_url", ""),
        "api_key_platform": cfg.get("api_key_platform", "openai"),
        "api_key_group_id": cfg.get("api_key_group_id", ""),
        "api_key_prefix": cfg.get("api_key_prefix", ""),
    }
