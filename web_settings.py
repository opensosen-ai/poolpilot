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


def hf_api_key_draft_path(cfg: dict[str, Any]) -> Path:
    return settings_path(cfg).parent / "hf-apikeys-draft.txt"


def _load_text(file: Path) -> str:
    with _LOCK:
        if not file.exists():
            return ""
        try:
            return file.read_text(encoding="utf-8")
        except Exception:
            return ""


def load_hf_draft(cfg: dict[str, Any]) -> str:
    return _load_text(hf_api_key_draft_path(cfg))


def save_hf_draft(cfg: dict[str, Any], text: str) -> None:
    _write_private(hf_api_key_draft_path(cfg), str(text or ""))


def boh_api_key_draft_path(cfg: dict[str, Any]) -> Path:
    return settings_path(cfg).parent / "boh-apikeys-draft.txt"


def load_boh_draft(cfg: dict[str, Any]) -> str:
    return _load_text(boh_api_key_draft_path(cfg))


def save_boh_draft(cfg: dict[str, Any], text: str) -> None:
    _write_private(boh_api_key_draft_path(cfg), str(text or ""))


def cql_api_key_draft_path(cfg: dict[str, Any]) -> Path:
    return settings_path(cfg).parent / "cql-apikeys-draft.txt"


def load_cql_draft(cfg: dict[str, Any]) -> str:
    return _load_text(cql_api_key_draft_path(cfg))


def save_cql_draft(cfg: dict[str, Any], text: str) -> None:
    _write_private(cql_api_key_draft_path(cfg), str(text or ""))


def freepi_api_key_draft_path(cfg: dict[str, Any]) -> Path:
    return settings_path(cfg).parent / "freepi-apikeys-draft.txt"


def load_freepi_draft(cfg: dict[str, Any]) -> str:
    return _load_text(freepi_api_key_draft_path(cfg))


def save_freepi_draft(cfg: dict[str, Any], text: str) -> None:
    _write_private(freepi_api_key_draft_path(cfg), str(text or ""))


def orcarouter_api_key_draft_path(cfg: dict[str, Any]) -> Path:
    return settings_path(cfg).parent / "orcarouter-apikeys-draft.txt"


def load_orcarouter_draft(cfg: dict[str, Any]) -> str:
    return _load_text(orcarouter_api_key_draft_path(cfg))


def save_orcarouter_draft(cfg: dict[str, Any], text: str) -> None:
    _write_private(orcarouter_api_key_draft_path(cfg), str(text or ""))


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
        # 新版按页签分别保存 HF / BOH 的配置；缺失时用 None 让前端套用默认值。
        "hf_base_url": cfg.get("hf_base_url"),
        "hf_prefix": cfg.get("hf_prefix"),
        "hf_model_mapping": cfg.get("hf_model_mapping"),
        "hf_group_id": cfg.get("hf_group_id", ""),
        # 兼容旧版单份 api_key_* 配置：首次打开时迁移为 BOH 的默认值。
        "boh_base_url": cfg.get("boh_base_url", cfg.get("api_key_base_url")),
        "boh_prefix": cfg.get("boh_prefix", cfg.get("api_key_prefix")),
        "boh_model_mapping": cfg.get("boh_model_mapping"),
        "boh_group_id": cfg.get("boh_group_id", cfg.get("api_key_group_id", "")),
        "cql_base_url": cfg.get("cql_base_url"),
        "cql_prefix": cfg.get("cql_prefix"),
        "cql_model_mapping": cfg.get("cql_model_mapping"),
        "cql_group_id": cfg.get("cql_group_id", ""),
        "freepi_base_url": cfg.get("freepi_base_url"),
        "freepi_prefix": cfg.get("freepi_prefix"),
        "freepi_model_mapping": cfg.get("freepi_model_mapping"),
        "freepi_group_id": cfg.get("freepi_group_id", ""),
        # freepi 页签的 Responses 模式：auto（自适应）/ force_responses / force_chat_completions
        "freepi_responses_mode": cfg.get("freepi_responses_mode"),
        "orcarouter_base_url": cfg.get("orcarouter_base_url"),
        "orcarouter_prefix": cfg.get("orcarouter_prefix"),
        "orcarouter_model_mapping": cfg.get("orcarouter_model_mapping"),
        "orcarouter_group_id": cfg.get("orcarouter_group_id", ""),
    }
