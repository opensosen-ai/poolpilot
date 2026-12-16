#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local API key vault for poolpilot.

sub2api's admin list API redacts ``credentials.api_key`` (only leaves
``credentials_status.has_api_key = true``), so PoolPilot cannot read the
plaintext key back from sub2api. This file stores the plaintext keys that
PoolPilot has seen (on import / balance query / model fetch), plus entries
supplemented from the sub2api database for accounts imported before this
vault existed, so that:

* already-imported keys can be balance-queried and cleaned up,
* re-importing an existing key updates the account instead of creating one.

File format (mode 600):

    {"version": 1, "updated_at": "...",
     "keys": {"<sha256(api_key)>": {"api_key": "...", "base_url": "...",
                                    "name": "...", "account_id": 123,
                                    "updated_at": "..."}}}

For convenience the loader also accepts {"entries": [...]} or a list of
entries; the key hash is always recomputed from ``api_key`` on load.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_LOCK = threading.RLock()
_ROOT = Path(__file__).resolve().parent


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def fingerprint(api_key: str) -> str:
    return hashlib.sha256(str(api_key or "").strip().encode("utf-8")).hexdigest()


def path_for(vault_path: str | Path | None) -> Path:
    """Locate apikey-keys.json next to the account vault."""
    explicit = os.environ.get("POOLPILOT_APIKEY_VAULT_PATH")
    if explicit:
        return Path(explicit)
    if vault_path:
        p = Path(vault_path)
        if not p.is_absolute():
            p = _ROOT / p
        return p.parent / "apikey-keys.json"
    return _ROOT / "data" / "apikey-keys.json"


def _normalize_entry(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, str):
        raw = {"api_key": raw}
    if not isinstance(raw, dict):
        return None
    api_key = str(raw.get("api_key") or "").strip()
    if not api_key:
        return None
    entry: dict[str, Any] = {"api_key": api_key}
    for field in ("base_url", "name"):
        value = raw.get(field)
        if value not in (None, ""):
            entry[field] = str(value)
    ids: list[int] = []
    raw_ids = raw.get("account_ids")
    if isinstance(raw_ids, (list, tuple)):
        for value in raw_ids:
            try:
                aid = int(value)
            except (TypeError, ValueError):
                continue
            if aid not in ids:
                ids.append(aid)
    account_id = raw.get("account_id")
    if account_id not in (None, ""):
        try:
            aid = int(account_id)
            if aid not in ids:
                ids.append(aid)
        except (TypeError, ValueError):
            pass
    if ids:
        entry["account_ids"] = ids
        entry["account_id"] = ids[0]
    if raw.get("updated_at"):
        entry["updated_at"] = str(raw.get("updated_at"))
    return entry


def load(path: str | Path) -> dict[str, dict[str, Any]]:
    """Load entries keyed by sha256(api_key). Accepts dict or list formats."""
    file = Path(path)
    with _LOCK:
        if not file.exists():
            return {}
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except Exception:
            return {}
    out: dict[str, dict[str, Any]] = {}
    candidates: list[Any] = []
    if isinstance(data, list):
        candidates.extend(data)
    elif isinstance(data, dict):
        keys = data.get("keys")
        if isinstance(keys, dict):
            candidates.extend(keys.values())
        elif isinstance(keys, list):
            candidates.extend(keys)
        entries = data.get("entries")
        if isinstance(entries, list):
            candidates.extend(entries)
    for raw in candidates:
        entry = _normalize_entry(raw)
        if entry:
            out[fingerprint(entry["api_key"])] = entry
    return out


def save(path: str | Path, keys: dict[str, dict[str, Any]]) -> None:
    file = Path(path)
    with _LOCK:
        file.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "updated_at": now_iso(), "keys": keys}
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


def upsert(path: str | Path, entries: list[dict[str, Any]] | dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Insert or update entries; fields not provided keep their existing values.

    `account_ids` (list[int]) is merged with any existing ids in the entry;
    `account_id` is kept as the first id for backward compatibility.
    """
    if isinstance(entries, dict):
        entries = [entries]
    with _LOCK:
        keys = load(path)
        changed = False
        for raw in entries:
            entry = _normalize_entry(raw)
            if not entry:
                continue
            key_hash = fingerprint(entry["api_key"])
            current = dict(keys.get(key_hash) or {})
            existing_ids = list(current.get("account_ids") or [])
            if not existing_ids and current.get("account_id") is not None:
                try:
                    existing_ids = [int(current["account_id"])]
                except (TypeError, ValueError):
                    existing_ids = []
            incoming_ids = list(entry.get("account_ids") or [])
            merged_ids = list(existing_ids)
            for aid in incoming_ids:
                if aid not in merged_ids:
                    merged_ids.append(aid)
            for field in ("api_key", "base_url", "name"):
                value = entry.get(field)
                if value not in (None, ""):
                    current[field] = value
            if merged_ids:
                current["account_ids"] = merged_ids
                current["account_id"] = merged_ids[0]
            current["updated_at"] = now_iso()
            keys[key_hash] = current
            changed = True
        if changed:
            save(path, keys)
        return keys


def set_account_ids(path: str | Path, key_hash: str, account_ids: list[int]) -> bool:
    """Replace the account ids of an entry (exact set, no merge)."""
    return set_account_ids_batch(path, {key_hash: account_ids}) > 0


def set_account_ids_batch(path: str | Path, mapping: dict[str, list[int]]) -> int:
    """Replace account ids for many entries with a single load/save.

    Returns the number of entries updated. One read + one write for the whole
    batch (previously each entry rewrote the entire JSON file, which made a
    full sync O(n^2) — ~90s for 2000 accounts, exceeding proxy timeouts).
    """
    if not mapping:
        return 0
    cleaned: dict[str, list[int]] = {}
    for key_hash, account_ids in mapping.items():
        wanted: list[int] = []
        for value in account_ids or []:
            try:
                aid = int(value)
            except (TypeError, ValueError):
                continue
            if aid not in wanted:
                wanted.append(aid)
        cleaned[str(key_hash).strip().lower()] = wanted
    with _LOCK:
        keys = load(path)
        updated = 0
        now = now_iso()
        for key_hash, wanted in cleaned.items():
            entry = keys.get(key_hash)
            if not entry:
                continue
            if wanted:
                entry["account_ids"] = wanted
                entry["account_id"] = wanted[0]
            else:
                entry.pop("account_ids", None)
                entry.pop("account_id", None)
            entry["updated_at"] = now
            updated += 1
        if updated:
            save(path, keys)
        return updated


def remove(
    path: str | Path,
    hashes: list[str] | set[str] | None = None,
    account_ids: list[int] | set[int] | None = None,
) -> list[str]:
    """Delete entries matching key hashes and/or sub2api account ids.

    When only account ids are given, those ids are removed from each entry's
    account_ids; the entry itself is deleted only when no ids remain.
    """
    wanted_hashes = {str(item).strip().lower() for item in (hashes or []) if str(item).strip()}
    wanted_ids: set[int] = set()
    for item in account_ids or []:
        try:
            wanted_ids.add(int(item))
        except (TypeError, ValueError):
            continue
    with _LOCK:
        keys = load(path)
        removed: list[str] = []
        changed = False
        for key_hash, entry in list(keys.items()):
            if key_hash in wanted_hashes:
                keys.pop(key_hash, None)
                removed.append(key_hash)
                changed = True
                continue
            if not wanted_ids:
                continue
            ids = list(entry.get("account_ids") or [])
            if not ids and entry.get("account_id") is not None:
                try:
                    ids = [int(entry["account_id"])]
                except (TypeError, ValueError):
                    ids = []
            if not (wanted_ids & set(ids)):
                continue
            remaining = [aid for aid in ids if aid not in wanted_ids]
            changed = True
            if remaining:
                entry["account_ids"] = remaining
                entry["account_id"] = remaining[0]
                entry["updated_at"] = now_iso()
            else:
                keys.pop(key_hash, None)
                removed.append(key_hash)
        if changed:
            save(path, keys)
        return removed


def account_id_map(path: str | Path) -> dict[str, int]:
    """Return {key_hash: first account_id} for entries that carry account ids."""
    result: dict[str, int] = {}
    for key_hash, entry in load(path).items():
        ids = entry.get("account_ids") or ([entry.get("account_id")] if entry.get("account_id") is not None else [])
        if ids:
            try:
                result[key_hash] = int(ids[0])
            except (TypeError, ValueError):
                continue
    return result


def account_ids_map(path: str | Path) -> dict[str, list[int]]:
    """Return {key_hash: [account_id, ...]} for all entries that carry account ids."""
    result: dict[str, list[int]] = {}
    for key_hash, entry in load(path).items():
        ids = entry.get("account_ids") or ([entry.get("account_id")] if entry.get("account_id") is not None else [])
        cleaned: list[int] = []
        for value in ids:
            try:
                aid = int(value)
            except (TypeError, ValueError):
                continue
            if aid not in cleaned:
                cleaned.append(aid)
        if cleaned:
            result[key_hash] = cleaned
    return result


def lookup_by_account_id(path: str | Path, account_id: int) -> tuple[str, dict[str, Any]] | None:
    try:
        wanted = int(account_id)
    except (TypeError, ValueError):
        return None
    for key_hash, entry in load(path).items():
        ids = entry.get("account_ids") or ([entry.get("account_id")] if entry.get("account_id") is not None else [])
        if wanted in [int(x) for x in ids if str(x).lstrip("-").isdigit()]:
            return key_hash, entry
    return None


def key_hash_for_account(path: str | Path, account_id: int) -> str:
    """Return the key hash associated with an account id, or ''."""
    found = lookup_by_account_id(path, account_id)
    return found[0] if found else ""
