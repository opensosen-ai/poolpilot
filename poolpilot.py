#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
poolpilot — 把 ChatGPT 账号（邮箱 + 密码 + 2FA 密钥）批量转换为
sub2api 的 OpenAI OAuth 账号，并可直接写进号池。

输入格式（每行一个账号）：
    email----password----2FA密钥[----代理]
也支持用 | 分隔；2FA 可以是 base32 密钥或 otpauth:// URI。
密码里如果包含连续 4 个以上短横线，请改用 | 分隔。

用法示例：
    python poolpilot.py -f accounts.txt --site http://127.0.0.1:8080 \
        --admin-key admin-xxx --group-name gpt-free --proxy http://user:pass@host:port

只生成 sub2api 导入 JSON、不直接入库：
    python poolpilot.py -f accounts.txt --no-import --json-out sub2api-import.json
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import random
import re
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

try:  # Windows 控制台/重定向统一 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import requests  # noqa: E402

from protocol.chatgpt_client import ChatGPTClient  # noqa: E402
from protocol.oauth_client import OAuthClient  # noqa: E402
from protocol.utils import generate_pkce  # noqa: E402
import apikey_vault  # noqa: E402
import vault as account_vault  # noqa: E402

if os.environ.get("POOLPILOT_TEST_SENTINEL"):
    # 仅用于本地 mock 测试：跳过真实 sentinel.openai.com 的 PoW 请求。
    import protocol.oauth_client as _oauth_module

    _oauth_module.build_sentinel_token = lambda *args, **kwargs: '{"flow":"test"}'

OAUTH_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
OAUTH_REDIRECT_URI = "http://localhost:1455/auth/callback"
OAUTH_SCOPE = "openid profile email offline_access"
IMPERSONATE_POOL = ["chrome136", "chrome133a", "chrome131", "chrome124", "chrome120"]

EMAIL_RE = re.compile(r"^[^\s@|]+@[^\s@|]+\.[^\s@|]+$")
TOTP_BASE32_RE = re.compile(r"^[A-Z2-7]{8,128}$")
FIELD_SPLIT_RE = re.compile(r"\s*(?:-{4,}|\|)\s*")
PRINT_LOCK = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def log(message: str) -> None:
    with PRINT_LOCK:
        print(message, flush=True)


# ---------------------------------------------------------------------------
# 账号行解析
# ---------------------------------------------------------------------------


def normalize_totp_secret(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("缺少 2FA 密钥")
    if text.lower().startswith(("otpauth://", "otpauth:")):
        parsed = urlparse(text)
        query = parse_qs(parsed.query)
        text = unquote((query.get("secret") or [""])[0]).strip()
    normalized = re.sub(r"[\s\-_=]", "", text).upper()
    if not TOTP_BASE32_RE.fullmatch(normalized):
        raise ValueError("2FA 密钥不是有效的 base32（请填长期密钥，不是 6 位动态码）")
    return normalized


@dataclass
class AccountLine:
    email: str
    password: str
    totp_secret: str = ""
    totp_code: str = ""
    proxy: str = ""
    raw: str = ""
    line_no: int = 0


def default_vault_path() -> str:
    # 数据统一放在 data/ 子目录：与 Docker 卷、systemd 的 ReadWritePaths
    # 以及 .gitignore 的约定一致，避免凭据落在仓库根目录。
    return str(ROOT / "data" / "accounts-vault.json")


def account_to_record(account: AccountLine) -> dict[str, Any]:
    return {
        "email": account.email,
        "password": account.password,
        "totp_secret": account.totp_secret,
        "totp_code": account.totp_code,
        "proxy": account.proxy,
    }


def account_from_record(record: dict[str, Any]) -> AccountLine:
    return AccountLine(
        email=str(record.get("email") or "").strip().lower(),
        password=str(record.get("password") or ""),
        totp_secret=str(record.get("totp_secret") or ""),
        totp_code=str(record.get("totp_code") or ""),
        proxy=str(record.get("proxy") or ""),
    )


def parse_account_line(raw: str, line_no: int = 0) -> AccountLine:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("空行")
    parts = [part.strip() for part in FIELD_SPLIT_RE.split(text)]
    parts = [part for part in parts if part]
    if len(parts) < 3:
        raise ValueError("格式应为 邮箱----密码----2FA（用 ---- 或 | 分隔）")
    email, password, secret = parts[0], parts[1], parts[2]
    if not EMAIL_RE.fullmatch(email):
        raise ValueError(f"邮箱不合法：{email}")
    if not password:
        raise ValueError("缺少密码")

    proxy = ""
    if len(parts) >= 4:
        candidate = parts[3]
        # 第 4 列若像代理就使用；否则忽略（兼容尾部带其它列的导出行）
        if "://" in candidate or re.match(r"^[^@\s]+:\d{2,5}(?::[^@\s]+){0,2}$", candidate):
            proxy = candidate

    account = AccountLine(email=email.lower(), password=password, raw=text, line_no=line_no, proxy=proxy)
    if re.fullmatch(r"\d{6}", secret.strip()):
        # 允许一次性 6 位验证码（只对本次导入有效）
        account.totp_code = secret.strip()
    else:
        account.totp_secret = normalize_totp_secret(secret)
    return account


def parse_model_mapping(text: str) -> dict[str, str]:
    """解析 `请求模型=上游模型` 列表，返回 sub2api 的 credentials.model_mapping。

    每行一条，支持 `=` 或 `:` 分隔；空行与 `#` 开头的注释会被忽略。
    写入 sub2api 后作用于导入的 OpenAI OAuth 账号：客户端请求左边的模型名，
    转发到上游时替换成右边的模型名。
    """
    mapping: dict[str, str] = {}
    for index, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        separator = "=" if "=" in line else (":" if ":" in line else "")
        if not separator:
            raise ValueError(f"第 {index} 行缺少分隔符（应为 请求模型=上游模型）：{line}")
        source, _, target = line.partition(separator)
        source, target = source.strip(), target.strip()
        if not source or not target:
            raise ValueError(f"第 {index} 行映射不完整（应为 请求模型=上游模型）：{line}")
        mapping[source] = target
    return mapping


def parse_account_file(path: str) -> tuple[list[AccountLine], list[str]]:
    text = Path(path).read_text(encoding="utf-8-sig")
    lines = [line.strip() for line in text.splitlines()]
    accounts: list[AccountLine] = []
    errors: list[str] = []
    seen: set[str] = set()
    for index, line in enumerate(lines, start=1):
        if not line or line.startswith("#"):
            continue
        try:
            account = parse_account_line(line, index)
        except ValueError as exc:
            errors.append(f"第 {index} 行：{exc}")
            continue
        if account.email in seen:
            errors.append(f"第 {index} 行：重复邮箱 {account.email}，已跳过")
            continue
        seen.add(account.email)
        accounts.append(account)
    return accounts, errors


# ---------------------------------------------------------------------------
# TOTP
# ---------------------------------------------------------------------------


class TotpMfaClient:
    """给协议客户端用的 2FA 提供者。"""

    def __init__(self, secret: str, *, period: int = 30, max_attempts: int = 3):
        self.secret = str(secret or "").strip()
        self.period = max(10, int(period or 30))
        self.max_attempts = max(1, int(max_attempts or 3))

    def get_mfa_code(self, timeout: float = 90, exclude_codes=None):
        excluded = {str(value).strip() for value in (exclude_codes or set()) if str(value).strip()}
        deadline = time.monotonic() + max(5.0, float(timeout or 90))
        while time.monotonic() < deadline:
            code, remaining = totp_code(self.secret, period=self.period)
            if code not in excluded and remaining > 4:
                return code
            time.sleep(min(0.5, max(0.05, deadline - time.monotonic())))
        return None


class StaticMfaClient:
    """一次性 6 位验证码。"""

    max_attempts = 1

    def __init__(self, code: str):
        self.code = str(code or "").strip()

    def get_mfa_code(self, timeout: float = 0, exclude_codes=None):
        return self.code


def _decode_secret(secret: str) -> bytes:
    normalized = str(secret or "").strip().upper().replace(" ", "")
    padding = "=" * (-len(normalized) % 8)
    try:
        return base64.b32decode(normalized + padding, casefold=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("2FA 密钥解析失败") from exc


def totp_code(secret: str, *, at_time: float | None = None, period: int = 30, digits: int = 6) -> tuple[str, int]:
    import hashlib
    import hmac
    import struct

    key = _decode_secret(secret)
    now = float(at_time if at_time is not None else time.time())
    step = max(1, int(period or 30))
    counter = int(now // step)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    truncated = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    code = str(truncated % (10 ** int(digits))).zfill(int(digits))
    remaining = step - int(now % step)
    return code, remaining


# ---------------------------------------------------------------------------
# 协议登录
# ---------------------------------------------------------------------------


def build_authorize_url(code_challenge: str, state: str) -> str:
    issuer = os.environ.get("POOLPILOT_AUTH_BASE", "https://auth.openai.com").rstrip("/")
    params = {
        "response_type": "code",
        "client_id": OAUTH_CLIENT_ID,
        "redirect_uri": OAUTH_REDIRECT_URI,
        "scope": OAUTH_SCOPE,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    return f"{issuer}/oauth/authorize?{urlencode(params)}"


def decode_jwt_payload(token: str) -> dict[str, Any]:
    text = str(token or "")
    parts = text.split(".")
    if len(parts) < 2:
        return {}
    payload = parts[1]
    payload += "=" * (-len(payload) % 4)
    try:
        data = base64.urlsafe_b64decode(payload.encode("ascii"))
        value = json.loads(data.decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def extract_identity(tokens: dict[str, Any], fallback_email: str) -> dict[str, str]:
    id_claims = decode_jwt_payload(str(tokens.get("id_token") or ""))
    at_claims = decode_jwt_payload(str(tokens.get("access_token") or ""))
    auth = {}
    for claims in (id_claims, at_claims):
        value = claims.get("https://api.openai.com/auth")
        if isinstance(value, dict):
            auth.update(value)
    profile = id_claims.get("https://api.openai.com/profile")
    if not isinstance(profile, dict):
        profile = {}

    def first(*values: Any) -> str:
        for value in values:
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    email = first(id_claims.get("email"), profile.get("email"), at_claims.get("email"), fallback_email)
    account_id = first(
        auth.get("chatgpt_account_id"),
        id_claims.get("chatgpt_account_id"),
        at_claims.get("chatgpt_account_id"),
    )
    user_id = first(
        auth.get("chatgpt_user_id"),
        auth.get("user_id"),
        id_claims.get("chatgpt_user_id"),
        id_claims.get("sub"),
    )
    plan_type = first(
        auth.get("chatgpt_plan_type"),
        id_claims.get("chatgpt_plan_type"),
        at_claims.get("chatgpt_plan_type"),
    )
    organization_id = first(auth.get("poid"), auth.get("organization_id"))
    return {
        "email": email or fallback_email,
        "chatgpt_account_id": account_id,
        "chatgpt_user_id": user_id,
        "plan_type": plan_type,
        "organization_id": organization_id,
    }


def humanize_oauth_error(result: dict[str, Any]) -> str:
    raw = str(result.get("error") or "").strip()
    protocol = result.get("oauth_protocol") or {}
    page = str(protocol.get("last_page_type") or "").strip()
    status = str(protocol.get("last_http_status") or protocol.get("last_status") or "").strip()
    text = f"{raw} {page}".lower()
    if status == "403":
        return "出口 IP 被 Cloudflare/OpenAI 拒绝（HTTP 403），请换代理"
    if status == "429":
        return "OpenAI 登录限流（HTTP 429），稍后重试或换代理"
    if "oauth_callback_not_found" in text and page in ("start", ""):
        return "无法打开 OpenAI 授权页（可能被 Cloudflare 拦截），请检查代理"
    if "mfa_totp_secret_required" in text:
        return "账号需要 2FA 密钥，但这一行没有填"
    if "mfa_totp_factor_not_available" in text:
        return "账号没有可用的 TOTP 验证器"
    if "mfa_totp_code_unavailable" in text or "mfa_totp_rejected" in text:
        return "2FA 动态码未通过（检查密钥是否正确）"
    if "mfa_primary_factor_required" in text:
        return "账号要求主验证方式，无法自动通过"
    if "email_otp" in text or "email-verification" in text or "email-otp" in text:
        return "账号要求邮箱验证码（当前只支持密码 + 2FA，不接邮箱收码）"
    if "invalid_username_or_password" in text or "invalid_password" in text:
        return "邮箱或密码错误"
    if any(word in text for word in ("add_phone", "add-phone", "phone_required", "phone_verification")):
        return "账号要求手机号验证（需要接码，无法纯 2FA 登录）"
    if "rate_limit" in text or "too many" in text:
        return "OpenAI 登录限流，稍后重试"
    if "just a moment" in text or "cloudflare" in text or "cf-chl" in text:
        return "代理被 Cloudflare 拦截，换代理重试"
    if "oauth_callback_timeout" in text:
        return "授权流程超时，未拿到 callback code"
    parts = [part for part in (raw, page) if part]
    if status:
        parts.append(f"HTTP {status}")
    return " / ".join(parts) or "授权未完成"


def is_retryable_error(message: str) -> bool:
    lowered = message.lower()
    return any(
        marker in lowered
        for marker in ("限流", "超时", "cloudflare", "connection", "timeout", "tls", "eof", "reset")
    )


@dataclass
class AccountResult:
    email: str
    status: str = "pending"  # success / failed / skipped / imported / import_failed
    error: str = ""
    account_id: int | None = None
    plan_type: str = ""
    duration: float = 0.0
    payload: dict[str, Any] | None = None
    workspaces: list[dict[str, Any]] = field(default_factory=list)
    workspace: dict[str, Any] = field(default_factory=dict)


def login_one(
    account: AccountLine,
    proxy: str,
    verbose: bool = False,
    workspace_id: str = "",
    preferred_workspace_kind: str = "",
) -> AccountResult:
    started = time.time()
    result = AccountResult(email=account.email)
    try:
        impersonate = random.choice(IMPERSONATE_POOL)
        chatgpt_base = os.environ.get("POOLPILOT_CHATGPT_BASE", "https://chatgpt.com").rstrip("/")
        auth_base = os.environ.get("POOLPILOT_AUTH_BASE", "https://auth.openai.com").rstrip("/")

        chatgpt_client = ChatGPTClient(proxy=proxy, verbose=verbose, impersonate=impersonate)
        chatgpt_client.BASE = chatgpt_base
        chatgpt_client.AUTH = auth_base
        chatgpt_client.current_email = account.email

        oauth_config = {
            "oauth_phone_strategy": "reauthorize",
            "sub2api_oauth_max_hops": 20,
            "sub2api_oauth_impersonates": ",".join(IMPERSONATE_POOL),
            "sub2api_redirect_uri": OAUTH_REDIRECT_URI,
            "oauth_email_otp_max_attempts": 1,
        }
        oauth_client = OAuthClient(oauth_config, proxy=proxy, verbose=verbose)
        oauth_client.oauth_issuer = auth_base
        oauth_client.workspace_override_id = workspace_id
        oauth_client.preferred_workspace_kind = preferred_workspace_kind
        oauth_client.session = chatgpt_client.session

        code_verifier, code_challenge = generate_pkce()
        state = secrets.token_urlsafe(32)
        authorize_url = build_authorize_url(code_challenge, state)

        mfa_client = TotpMfaClient(account.totp_secret) if account.totp_secret else StaticMfaClient(account.totp_code)
        result_flow = oauth_client.authorize_external_oauth_url(
            authorize_url,
            chatgpt_client,
            expected_state=state,
            user_agent=getattr(chatgpt_client, "ua", "") or None,
            impersonate=getattr(chatgpt_client, "impersonate", "") or None,
            email=account.email,
            password=account.password,
            mfa_client=mfa_client,
        )
        if not isinstance(result_flow, dict) or not result_flow.get("ok"):
            raise RuntimeError(humanize_oauth_error(result_flow if isinstance(result_flow, dict) else {}))
        code = str(result_flow.get("code") or "").strip()
        callback_state = str(result_flow.get("state") or "").strip()
        if not code:
            raise RuntimeError("授权失败：没有拿到 callback code")
        if callback_state and callback_state != state:
            raise RuntimeError("授权失败：state 校验不通过")

        tokens = oauth_client._exchange_code_for_tokens(  # noqa: SLF001
            code,
            code_verifier,
            getattr(chatgpt_client, "ua", "") or None,
            getattr(chatgpt_client, "impersonate", "") or None,
        )
        if not isinstance(tokens, dict) or not tokens.get("access_token"):
            raise RuntimeError("token 交换失败：没有拿到 access_token")
        if not tokens.get("refresh_token"):
            raise RuntimeError("没有拿到 refresh_token，本次结果不可用")

        identity = extract_identity(tokens, account.email)
        expires_in = int(tokens.get("expires_in") or 3600)
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat(timespec="seconds").replace("+00:00", "Z")

        credentials = {
            "access_token": tokens.get("access_token"),
            "refresh_token": tokens.get("refresh_token"),
            "id_token": tokens.get("id_token") or "",
            "email": identity["email"],
            "chatgpt_account_id": identity["chatgpt_account_id"],
            "chatgpt_user_id": identity["chatgpt_user_id"],
            "plan_type": identity["plan_type"],
            "chatgpt_plan_type": identity["plan_type"],
            "expires_at": expires_at,
            "expires_in": expires_in,
            "client_id": OAUTH_CLIENT_ID,
        }
        if identity["organization_id"]:
            credentials["organization_id"] = identity["organization_id"]
        credentials = {key: value for key, value in credentials.items() if value not in (None, "")}

        payload = {
            "name": account.email,
            "notes": f"poolpilot import {now_iso()}",
            "platform": "openai",
            "type": "oauth",
            "credentials": credentials,
            "extra": {
                "email": identity["email"],
                "email_key": re.sub(r"[^a-z0-9._+-]+", "_", identity["email"].lower()).strip("_"),
                "import_source": "poolpilot",
                "last_refresh": now_iso(),
            },
            "concurrency": 10,
            "priority": 1,
            "auto_pause_on_expired": True,
            "confirm_mixed_channel_risk": True,
        }
        result.status = "success"
        result.plan_type = identity["plan_type"]
        result.payload = payload
        result.workspaces = list(getattr(oauth_client, "last_workspaces", []) or [])
        selected_workspace_id = str(getattr(oauth_client, "last_selected_workspace_id", "") or "")
        for workspace in result.workspaces:
            if str(workspace.get("id") or "") == selected_workspace_id:
                result.workspace = dict(workspace)
                break
        if not result.workspace and result.workspaces:
            result.workspace = dict(result.workspaces[0])
    except Exception as exc:  # noqa: BLE001
        result.status = "failed"
        result.error = str(exc)
    finally:
        result.duration = time.time() - started
    return result


def workspace_name(workspace: dict[str, Any], index: int = 0) -> str:
    for key in ("name", "title", "workspace_name", "organization_name", "display_name", "slug"):
        value = workspace.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    kind = str(workspace.get("kind") or workspace.get("type") or "").strip().lower()
    if kind == "personal":
        return "个人空间"
    if kind in ("organization", "team", "business"):
        return "团队空间"
    return f"空间{index + 1}"


def is_personal_workspace(workspace: dict[str, Any]) -> bool:
    kind = str(workspace.get("kind") or workspace.get("type") or "").strip().lower()
    if kind in ("personal", "individual", "personal_workspace"):
        return True
    name = workspace_name(workspace).strip().lower()
    return name in ("personal", "personal workspace", "个人", "个人空间")


def login_all_workspaces(
    account: AccountLine,
    proxy: str,
    verbose: bool = False,
    skip_personal: bool = False,
) -> list[AccountResult]:
    """登录一次拿到 workspace 列表，再逐个空间登录并返回每个空间的账号结果。"""
    first = login_one(
        account,
        proxy,
        verbose=verbose,
        preferred_workspace_kind="team" if skip_personal else "",
    )
    if first.status != "success":
        return [first]
    if first.workspaces and not first.workspace:
        first.workspace = dict(first.workspaces[0])

    workspaces = list(first.workspaces)
    if skip_personal:
        workspaces = [workspace for workspace in workspaces if not is_personal_workspace(workspace)]

    if not workspaces:
        return [AccountResult(email=account.email, status="skipped", error="没有可导入的空间（仅个人空间）")]

    results: list[AccountResult] = []
    first_workspace_id = str((first.workspace or {}).get("id") or "")
    if not skip_personal or (first.workspace and not is_personal_workspace(first.workspace)):
        results.append(first)
    for workspace in workspaces:
        workspace_id = str(workspace.get("id") or "").strip()
        if not workspace_id:
            continue
        if results and workspace_id == str((results[0].workspace or {}).get("id") or ""):
            continue
        if workspace_id == first_workspace_id and not skip_personal:
            continue
        extra = login_one(account, proxy, verbose=verbose, workspace_id=workspace_id)
        extra.workspace = dict(workspace)
        results.append(extra)
    return results


# ---------------------------------------------------------------------------
# sub2api 管理 API
# ---------------------------------------------------------------------------


class Sub2APIError(RuntimeError):
    pass


class Sub2APIAdmin:
    def __init__(
        self,
        base_url: str,
        admin_key: str = "",
        admin_email: str = "",
        admin_password: str = "",
        timeout: int = 40,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "poolpilot/1.0",
            }
        )
        if admin_key:
            self.session.headers["x-api-key"] = admin_key
        elif admin_email and admin_password:
            self._login_admin(admin_email, admin_password)
        else:
            raise Sub2APIError("缺少 sub2api 管理员 API Key（或管理员邮箱+密码）")

    def _login_admin(self, email: str, password: str) -> None:
        try:
            response = self.session.post(
                self.base_url + "/api/v1/auth/login",
                json={"email": email, "password": password},
                timeout=self.timeout,
            )
            body = response.json()
        except Exception as exc:  # noqa: BLE001
            raise Sub2APIError(f"sub2api 管理员登录失败：{exc}") from exc
        data = body.get("data") if isinstance(body, dict) else {}
        token = (data or {}).get("access_token") or (body or {}).get("access_token")
        if response.status_code >= 400 or not token:
            message = (body or {}).get("message") if isinstance(body, dict) else ""
            raise Sub2APIError(f"sub2api 管理员登录失败：{message or response.text[:200]}")
        self.session.headers["Authorization"] = f"Bearer {token}"

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        url = self.base_url + path
        try:
            response = self.session.request(method, url, json=payload, timeout=self.timeout)
        except requests.RequestException as exc:
            raise Sub2APIError(f"连接 sub2api 失败：{exc}") from exc
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 400:
            message = body.get("message") or body.get("error") or response.text[:300]
            raise Sub2APIError(f"HTTP {response.status_code}: {message}")
        if isinstance(body, dict) and body.get("code") not in (0, 200, None):
            raise Sub2APIError(str(body.get("message") or body.get("error") or body))
        if isinstance(body, dict) and "data" in body:
            return body["data"]
        return body

    def list_groups(self, platform: str | None = None) -> list[dict[str, Any]]:
        path = "/api/v1/admin/groups/all"
        if platform:
            path += f"?platform={platform}"
        data = self._request("GET", path)
        return data if isinstance(data, list) else []

    def list_accounts(self, platform: str = "openai", account_type: str = "oauth", sort_by: str = "", sort_order: str = "") -> list[dict[str, Any]]:
        accounts: list[dict[str, Any]] = []
        page = 1
        while True:
            query = f"/api/v1/admin/accounts?page={page}&page_size=500"
            if platform:
                query += f"&platform={platform}"
            if account_type:
                query += f"&type={account_type}"
            if sort_by:
                query += f"&sort_by={sort_by}&sort_order={sort_order or 'asc'}"
            query += "&lite=1"
            data = self._request("GET", query)
            if not isinstance(data, dict):
                break
            items = data.get("items") or []
            accounts.extend(item for item in items if isinstance(item, dict))
            total = int(data.get("total") or 0)
            if page * 500 >= total or not items:
                break
            page += 1
        return accounts

    def list_existing_map(self, platform: str = "openai", account_type: str = "oauth") -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        page = 1
        while True:
            data = self._request(
                "GET",
                f"/api/v1/admin/accounts?page={page}&page_size=500&platform={platform}&type={account_type}&lite=1",
            )
            if not isinstance(data, dict):
                break
            items = data.get("items") or []
            for item in items:
                keys: list[str] = []
                name = str(item.get("name") or "").strip().lower()
                name_is_email = bool(name and EMAIL_RE.fullmatch(name))
                if name:
                    keys.append(name)
                credentials = item.get("credentials") or {}
                extra = item.get("extra") or {}
                for email in (credentials.get("email"), extra.get("email")):
                    if not isinstance(email, str) or not email.strip():
                        continue
                    email = email.strip().lower()
                    # If the display name is an email and differs from the
                    # credential email, this record is inconsistent (usually
                    # from an older update bug). Trust the display name and do
                    # not let the credential email hijack another account.
                    if name_is_email and email != name:
                        continue
                    keys.append(email)
                account_id = credentials.get("chatgpt_account_id")
                user_id = credentials.get("chatgpt_user_id")
                if isinstance(account_id, str) and account_id.strip() and isinstance(user_id, str) and user_id.strip():
                    # Workspace ID alone is not unique: multiple users can
                    # belong to the same Team workspace. Include the user ID.
                    keys.append(f"{account_id.strip().lower()}|{user_id.strip().lower()}")
                for key in keys:
                    found.setdefault(key, item)
            total = int(data.get("total") or 0)
            if page * 500 >= total or not items:
                break
            page += 1
        return found

    def create_batch(self, accounts: list[dict[str, Any]]) -> dict[str, Any]:
        try:
            data = self._request("POST", "/api/v1/admin/accounts/batch", {"accounts": accounts})
            return data if isinstance(data, dict) else {}
        except Sub2APIError as exc:
            # 老版本 sub2api 没有 /accounts/batch 时退化为逐条创建
            if "404" not in str(exc):
                raise
            results: list[dict[str, Any]] = []
            for item in accounts:
                try:
                    created = self._request("POST", "/api/v1/admin/accounts", item)
                    results.append({"name": item.get("name"), "id": created.get("id"), "success": True})
                except Exception as create_exc:  # noqa: BLE001
                    results.append({"name": item.get("name"), "success": False, "error": str(create_exc)})
            return {"total": len(accounts), "success": sum(1 for x in results if x.get("success")), "failed": sum(1 for x in results if not x.get("success")), "results": results}

    def update_account(self, account_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request("PUT", f"/api/v1/admin/accounts/{account_id}", payload)
        return data if isinstance(data, dict) else {}

    def delete_account(self, account_id: int) -> None:
        self._request("DELETE", f"/api/v1/admin/accounts/{account_id}")

    def export_api_key_accounts(self, sort_by: str = "", sort_order: str = "") -> list[dict[str, Any]]:
        """导出全部 apikey 账号（含明文 credentials.api_key）。

        sub2api 的列表接口会脱敏剔除 api_key，只有 /admin/accounts/data（导出）
        会带完整凭据。用于把「上线指纹方案之前导入」的旧账号的明文 key 补回
        本地密钥库（有 fingerprint / 余额查询 / 去重都需要它）。
        导出接口没有账号 id 字段，但它和列表接口支持同一套 sort_by/sort_order
        （例如 sort_by=id&sort_order=asc），两者按同序返回即可逐位配对得到 id。
        该接口在 sub2api 开启了 step-up 二次验证时会拒绝 admin API Key，
        此时抛出 Sub2APIError，由调用方决定如何提示。
        """
        query = "/api/v1/admin/accounts/data?type=apikey&include_proxies=0"
        if sort_by:
            query += f"&sort_by={sort_by}&sort_order={sort_order or 'asc'}"
        data = self._request("GET", query)
        if not isinstance(data, dict):
            return []
        accounts = data.get("accounts") or []
        return [item for item in accounts if isinstance(item, dict)]

    def import_api_key_accounts(self, payloads: list[dict[str, Any]]) -> dict[str, Any]:
        """批量导入 apikey 账号（type=apikey，凭据为 base_url + api_key）。"""
        if not payloads:
            return {"total": 0, "success": 0, "failed": 0, "results": []}
        return self.create_batch(payloads)

    def list_api_key_accounts(self, sort_by: str = "", sort_order: str = "") -> list[dict[str, Any]]:
        """列出已存在的 apikey 账号（用于按 base_url + api_key 去重）。"""
        return self.list_accounts(platform="", account_type="apikey", sort_by=sort_by, sort_order=sort_order)

    @staticmethod
    def _api_key_identity(credentials: dict[str, Any], extra: dict[str, Any] | None = None) -> tuple[str, str] | None:
        """返回 (base_url, key 指纹) 作为账号唯一标识。

        优先用 extra 里保存的指纹——sub2api 列表接口会把 credentials.api_key 脱敏剔除，
        拿不到明文 key；没有指纹时（mock / 未脱敏响应 / 旧数据）再从 api_key 现算。
        """
        base_url = str(credentials.get("base_url") or "").strip().rstrip("/").lower()
        fingerprint = str((extra or {}).get(API_KEY_HASH_EXTRA_KEY) or "").strip().lower()
        if not fingerprint:
            api_key = str(credentials.get("api_key") or "").strip()
            if api_key:
                fingerprint = api_key_fingerprint(api_key)
        if not fingerprint:
            return None
        return base_url, fingerprint

    def import_api_key_accounts_dedup(
        self,
        payloads: list[dict[str, Any]],
        existing: list[dict[str, Any]] | None = None,
        legacy_account_ids: dict[str, list[int]] | dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """导入 apikey 账号：base_url + key 指纹已存在时只更新，不重复创建。

        legacy_account_ids: {key_hash: [account_id, ...]}，来自本地 apikey 密钥库，
        用于关联「上线指纹方案之前导入」的旧账号（其 extra 里没有指纹）。
        一把 key 可能对应多个重复账号，所以命中后更新全部对应账号，并把指纹
        写进它们的 extra，之后就能直接按指纹匹配。
        兼容旧的 {key_hash: account_id} 单值形式。

        返回 {"total","success","failed","created","updated","skipped","results"}，
        results 每项带 action = created / updated / skipped / failed 和 key_hash。
        """
        if not payloads:
            return {"total": 0, "success": 0, "failed": 0, "created": 0, "updated": 0, "skipped": 0, "results": []}

        pool = list(existing) if existing is not None else self.list_api_key_accounts()
        by_identity: dict[tuple[str, str], list[dict[str, Any]]] = {}
        by_account_id: dict[int, dict[str, Any]] = {}
        for account in pool:
            try:
                by_account_id[int(account.get("id"))] = account
            except (TypeError, ValueError):
                pass
            identity = self._api_key_identity(account.get("credentials") or {}, account.get("extra") or {})
            if identity:
                bucket = by_identity.setdefault(identity, [])
                if account not in bucket:
                    bucket.append(account)

        def legacy_ids_for(key_hash: str) -> list[int]:
            if not key_hash or not legacy_account_ids:
                return []
            raw = legacy_account_ids.get(key_hash)
            if raw is None:
                return []
            values = raw if isinstance(raw, (list, tuple, set)) else [raw]
            ids: list[int] = []
            for value in values:
                try:
                    aid = int(value)
                except (TypeError, ValueError):
                    continue
                if aid not in ids:
                    ids.append(aid)
            return ids

        to_create: list[dict[str, Any]] = []
        results: list[dict[str, Any]] = []
        counts = {"created": 0, "updated": 0, "skipped": 0, "failed": 0}

        for payload in payloads:
            credentials = payload.get("credentials") or {}
            identity = self._api_key_identity(credentials, payload.get("extra") or {})
            key_hash = identity[1] if identity else ""
            name = str(payload.get("name") or "")
            targets: list[dict[str, Any]] = list(by_identity.get(identity, [])) if identity else []
            if key_hash:
                # 同一把 key 可能对应多个账号（重复账号）：只要指纹匹配，全部更新；
                # 本地密钥库里记录的旧账号也一并纳入（旧账号 extra 还没写指纹）。
                for aid in legacy_ids_for(key_hash):
                    candidate = by_account_id.get(aid)
                    if candidate is not None and candidate not in targets:
                        targets.append(candidate)
            if not targets:
                to_create.append(payload)
                continue
            for target in targets:
                account_id = target.get("id")
                # 已有记录：保留原名称/备注，用新凭据、分组、并发等覆盖可更新字段
                update_payload: dict[str, Any] = {
                    "name": target.get("name") or name,
                    "type": "apikey",
                    "credentials": credentials,
                    "extra": {**(target.get("extra") or {}), **(payload.get("extra") or {})},
                    "rate_multiplier": target.get("rate_multiplier"),
                    "auto_pause_on_expired": target.get("auto_pause_on_expired", True),
                    "confirm_mixed_channel_risk": True,
                }
                if payload.get("group_ids") is not None:
                    update_payload["group_ids"] = payload.get("group_ids")
                elif target.get("group_ids") is not None:
                    update_payload["group_ids"] = target.get("group_ids")
                if payload.get("concurrency") is not None:
                    update_payload["concurrency"] = payload.get("concurrency")
                if payload.get("priority") is not None:
                    update_payload["priority"] = payload.get("priority")
                if target.get("notes"):
                    update_payload["notes"] = target.get("notes")
                elif payload.get("notes"):
                    update_payload["notes"] = payload.get("notes")
                try:
                    updated = self.update_account(int(account_id), update_payload)
                    counts["updated"] += 1
                    results.append({
                        "name": update_payload["name"],
                        "success": True,
                        "action": "updated",
                        "account_id": int(updated.get("id") or account_id),
                        "error": "",
                        "key_hash": key_hash,
                    })
                except Exception as exc:  # noqa: BLE001
                    counts["failed"] += 1
                    results.append({
                        "name": name,
                        "success": False,
                        "action": "failed",
                        "account_id": account_id,
                        "error": f"更新已有账号失败：{exc}",
                        "key_hash": key_hash,
                    })

        if to_create:
            response = self.create_batch(to_create)
            by_name = {str(item.get("name") or ""): item for item in (response.get("results") or [])}
            for payload in to_create:
                item = by_name.get(str(payload.get("name") or ""))
                ok = bool(item and item.get("success"))
                identity = self._api_key_identity(payload.get("credentials") or {}, payload.get("extra") or {})
                if ok:
                    counts["created"] += 1
                else:
                    counts["failed"] += 1
                results.append({
                    "name": payload.get("name", ""),
                    "success": ok,
                    "action": "created" if ok else "failed",
                    "account_id": (item or {}).get("id"),
                    "error": "" if ok else str((item or {}).get("error") or response.get("error") or "批量创建失败"),
                    "key_hash": identity[1] if identity else "",
                })

        return {
            "total": len(payloads),
            "success": counts["created"] + counts["updated"],
            "failed": counts["failed"],
            "created": counts["created"],
            "updated": counts["updated"],
            "skipped": counts["skipped"],
            "results": results,
        }


def is_401_account(account: dict[str, Any]) -> bool:
    error = str(account.get("error_message") or "").lower()
    if not error:
        return False
    return any(marker in error for marker in ("401", "unauthorized", "invalid_token", "token_invalidated", "token_expired"))


def account_email(account: dict[str, Any]) -> str:
    credentials = account.get("credentials") or {}
    return str(credentials.get("email") or account.get("email") or account.get("name") or "").strip().lower()


def build_401_relogin_plan(admin: Sub2APIAdmin, vault_path: str, limit: int = 0) -> dict[str, Any]:
    """扫描 sub2api 的 401 OpenAI 账号，映射到本地账号库里的可用凭据。"""
    all_accounts = admin.list_accounts()
    bad_accounts = [account for account in all_accounts if is_401_account(account)]
    if limit > 0:
        bad_accounts = bad_accounts[:limit]
    records = account_vault.load(vault_path)
    accounts: list[AccountLine] = []
    missing: list[str] = []
    seen: set[str] = set()
    for account in bad_accounts:
        email = account_email(account)
        if not email:
            continue
        record = records.get(email)
        if not record or not record.get("password") or not (record.get("totp_secret") or record.get("totp_code")):
            if email not in missing:
                missing.append(email)
            continue
        if email in seen:
            continue
        seen.add(email)
        accounts.append(account_from_record(record))
    return {
        "total_accounts": len(all_accounts),
        "401_count": len(bad_accounts),
        "queued": len(accounts),
        "missing": missing,
        "accounts": accounts,
        "bad_accounts": bad_accounts,
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def load_config(path: str) -> dict[str, Any]:
    if not path:
        return {}
    file = Path(path)
    if not file.exists() and not file.is_absolute():
        file = ROOT / path
    if not file.exists():
        return {}
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        raise SystemExit(f"读取配置文件失败：{exc}")


def resolve_group_ids(admin: Sub2APIAdmin, group_ids: list[int], group_name: str) -> list[int]:
    if group_ids:
        return group_ids
    groups = admin.list_groups()
    if group_name:
        for group in groups:
            if str(group.get("name") or "").strip().lower() == group_name.strip().lower():
                return [int(group["id"])]
        names = ", ".join(f"{g.get('id')}:{g.get('name')}" for g in groups)
        raise SystemExit(f"找不到分组 {group_name!r}。现有 openai 分组：{names}")
    # 自动选择：gpt-free / openai-default / 唯一分组
    for preferred in ("gpt-free", "openai-default", "default"):
        for group in groups:
            if str(group.get("name") or "").strip().lower() == preferred:
                return [int(group["id"])]
    if len(groups) == 1:
        return [int(groups[0]["id"])]
    names = ", ".join(f"{g.get('id')}:{g.get('name')}" for g in groups)
    raise SystemExit(f"无法自动确定分组，请用 --group-id 或 --group-name 指定。现有 openai 分组：{names}")


def print_summary(results: list[AccountResult]) -> None:
    total = len(results)
    ok = sum(1 for r in results if r.status in ("success", "imported", "updated", "skipped"))
    failed = sum(1 for r in results if r.status in ("failed", "import_failed"))
    print()
    print("=" * 72)
    print(f"总计: {total}  成功: {ok}  失败: {failed}")
    for index, result in enumerate(results, start=1):
        status = {
            "success": "登录成功",
            "imported": "已入库",
            "updated": "已更新原账号",
            "skipped": "已存在跳过",
            "failed": "登录失败",
            "import_failed": "入库失败",
            "pending": "未处理",
        }.get(result.status, result.status)
        extra = f" id={result.account_id}" if result.account_id else ""
        plan = f" 套餐={result.plan_type}" if result.plan_type else ""
        error = f" 原因={result.error}" if result.error else ""
        print(f"{index:>3}. {result.email}  [{status}]{plan}{extra}{error}")
    print("=" * 72)


API_KEY_HASH_EXTRA_KEY = "poolpilot_key_hash"


def api_key_fingerprint(api_key: str) -> str:
    """API Key 的 SHA256 指纹。

    sub2api 的账号列表接口会把 credentials.api_key 脱敏剔除，无法直接拿 key 比对，
    因此在账号 extra 里存一份指纹用于去重（extra 会原样返回）。
    """
    return hashlib.sha256(str(api_key or "").strip().encode("utf-8")).hexdigest()


def _extract_api_key(line: str) -> str:
    """从一行输入里取出 API Key（去掉可选的 Bearer 前缀和首尾引号）。"""
    parts = [item.strip() for item in FIELD_SPLIT_RE.split(line)]
    key = parts[0].strip().strip('"').strip("'")
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


def remaining_api_key_text(text: str, failed_hashes: set[str]) -> str:
    """导入完成后保留「导入失败」的 key 的原始行，成功的行从输入框清除。"""
    remaining: list[str] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key = _extract_api_key(line)
        if key and api_key_fingerprint(key) in failed_hashes:
            remaining.append(raw)
    return "\n".join(remaining)


def parse_api_key_lines(text: str) -> tuple[list[str], list[str]]:
    """解析一行一个 API Key 的输入，返回 (keys, errors)。

    忽略空行与 `#` 注释；去掉可能的 `Bearer ` 前缀与首尾引号。
    支持每行附带一个可选名称（用 `----` 或 `|` 分隔）：key----名称。
    """
    keys: list[str] = []
    errors: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(str(text or "").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key = _extract_api_key(line)
        if not key:
            errors.append(f"第 {index} 行：缺少 API Key")
            continue
        if key in seen:
            errors.append(f"第 {index} 行：重复 API Key，已跳过")
            continue
        seen.add(key)
        keys.append(key)
    return keys, errors


API_KEY_RESPONSES_MODES = ("auto", "force_responses", "force_chat_completions")


def normalize_api_key_responses_mode(value: Any, default: str = "force_chat_completions") -> str:
    """归一化 apikey 账号的 Responses API 路由模式（写入 extra.openai_responses_mode）。

    - auto（自适应）：跟随 sub2api 自动探测结果，上游支持 /v1/responses 就走 Responses，
      不支持则回退 Chat Completions
    - force_responses：强制 Responses
    - force_chat_completions：强制 Chat Completions（默认，兼容旧行为）
    """
    mode = str(value or "").strip().lower()
    if mode in API_KEY_RESPONSES_MODES:
        return mode
    return default


def build_api_key_accounts(
    keys: list[str],
    base_url: str,
    platform: str = "openai",
    name_prefix: str = "",
    group_ids: list[int] | None = None,
    model_mapping: dict[str, str] | None = None,
    priority: int = 1,
    concurrency: int = 10,
    responses_mode: str = "force_chat_completions",
) -> list[dict[str, Any]]:
    """把 API Key 列表构建成 sub2api 的 apikey 账号 payload。

    sub2api 的 apikey 账号凭据是 {base_url, api_key[, model_mapping]}，
    platform 决定上游协议族（openai / anthropic / gemini / grok ...）。
    responses_mode 写入 extra.openai_responses_mode：默认强制
    /v1/chat/completions，传 "auto" 时自适应（跟随自动探测结果）。
    """
    host = urlparse(base_url).hostname or "relay"
    prefix = re.sub(r"[^A-Za-z0-9._-]+", "-", str(name_prefix or "").strip()).strip("-") or host
    mapping = dict(model_mapping or {})
    mode = normalize_api_key_responses_mode(responses_mode)
    payloads: list[dict[str, Any]] = []
    for index, key in enumerate(keys, start=1):
        credentials: dict[str, Any] = {"base_url": base_url, "api_key": key}
        if mapping:
            credentials["model_mapping"] = dict(mapping)
        payload: dict[str, Any] = {
            "name": f"{prefix}-{index}",
            "notes": f"poolpilot apikey import {now_iso()}",
            "platform": platform,
            "type": "apikey",
            "credentials": credentials,
            "extra": {
                "import_source": "poolpilot",
                "last_refresh": now_iso(),
                # 列表接口不返回 api_key，用指纹做去重标识
                API_KEY_HASH_EXTRA_KEY: api_key_fingerprint(key),
                # 默认强制走 /v1/chat/completions；"auto" 表示自适应（自动探测 Responses）
                "openai_responses_mode": mode,
            },
            "concurrency": concurrency,
            "priority": priority,
            "auto_pause_on_expired": True,
            "confirm_mixed_channel_risk": True,
        }
        if group_ids:
            payload["group_ids"] = group_ids
        payloads.append(payload)
    return payloads


def build_models_url(base_url: str) -> str:
    """从 base_url 推出 OpenAI 兼容的 /models 地址。

    与 sub2api 的 buildV1ModelsURL 保持一致：
    已带 /v1 就补 /models，已带 /models 原样返回，否则补 /v1/models。
    """
    normalized = str(base_url or "").strip().rstrip("/")
    if not normalized:
        return ""
    if normalized.endswith("/models"):
        return normalized
    if normalized.endswith("/v1"):
        return normalized + "/models"
    return normalized + "/v1/models"


def fetch_supported_models(
    base_url: str,
    api_key: str = "",
    proxy: str = "",
    timeout: int = 25,
    max_pages: int = 10,
) -> dict[str, Any]:
    """查询上游网关 `GET /models`，返回支持的模型列表。

    返回 {"ok": True, "models": [{id, name, protocols}], "url": ...}，
    失败时 ok=False 并带 error。
    """
    url = build_models_url(base_url)
    result: dict[str, Any] = {"ok": False, "models": [], "url": url, "error": ""}
    if not url:
        result["error"] = "缺少 base_url"
        return result
    headers = {"Accept": "application/json"}
    token = str(api_key or "").strip()
    if token:
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        headers["Authorization"] = f"Bearer {token}"
    proxies = {"http": proxy, "https": proxy} if proxy else None

    models: list[dict[str, Any]] = []
    seen: set[str] = set()
    next_url = url
    for _ in range(max(1, max_pages)):
        try:
            response = requests.get(next_url, headers=headers, timeout=timeout, proxies=proxies)
        except requests.RequestException as exc:
            result["error"] = f"请求失败：{exc}"
            return result
        try:
            body = response.json()
        except ValueError:
            body = None
        if response.status_code >= 400:
            message = ""
            if isinstance(body, dict):
                message = str(body.get("error") or body.get("message") or "")
                if isinstance(body.get("error"), dict):
                    message = str(body["error"].get("message") or message)
            if response.status_code in (401, 403):
                message = message or "密钥无效或无权访问"
            result["error"] = f"HTTP {response.status_code}: {message or response.text[:160]}"
            return result
        if isinstance(body, dict):
            raw_items = body.get("data")
            if not isinstance(raw_items, list):
                raw_items = body.get("models")
        elif isinstance(body, list):
            raw_items = body
        else:
            raw_items = []
        for raw in raw_items or []:
            if isinstance(raw, str):
                model_id, display_name, protocols = raw, "", []
            elif isinstance(raw, dict):
                model_id = str(raw.get("id") or raw.get("model") or raw.get("name") or "").strip()
                display_name = str(raw.get("display_name") or raw.get("name") or "").strip()
                raw_protocols = raw.get("protocols") or raw.get("supported_protocols") or []
                protocols = [str(p) for p in raw_protocols if str(p).strip()] if isinstance(raw_protocols, list) else []
            else:
                continue
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            models.append({"id": model_id, "name": display_name, "protocols": protocols})
        # 兼容分页（例如 Bohrium 的 has_more / last_id）
        has_more = bool(body.get("has_more")) if isinstance(body, dict) else False
        last_id = body.get("last_id") if isinstance(body, dict) else None
        if not has_more or not last_id:
            break
        separator = "&" if "?" in url else "?"
        next_url = f"{url}{separator}after={last_id}"
    result["ok"] = True
    result["models"] = models
    return result


HUGGINGFACE_CREDITS_URL = "https://huggingface.co/api/settings/billing/credits"
BOHRIUM_BALANCE_PATH = "/billing/balance"
BOHRIUM_DEFAULT_BASE_URL = "https://open.bohrium.com/openapi/model-gateway/v1"


def _extract_api_error(body: Any, fallback: str = "") -> str:
    """从上游错误响应里取出可读的错误信息（兼容 {"error": {"message": ...}}）。"""
    message = ""
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            message = str(err.get("message") or err.get("code") or "")
        elif err:
            message = str(err)
        if not message:
            message = str(body.get("message") or "")
    return message or fallback


def query_huggingface_credit(key: str, proxy: str = "", timeout: int = 20) -> dict[str, Any]:
    """查询单个 HuggingFace API Key 的余额。

    GET https://huggingface.co/api/settings/billing/credits
    Authorization: Bearer hf_xxx

    实际响应示例（新版）：
      {"balanceUsd": 9.408, "billingMode": "prepaid",
       "balances": [{"name": "...", "type": "granted", "balanceUsd": 9.408,
                     "expiresAt": "2027-01-09T13:00:00.000Z"}]}
    为统一展示，把 balanceUsd 归一化到 result["balance"]，currency 记为 USD。
    """
    token = str(key or "").strip()
    result: dict[str, Any] = {"key": token, "ok": False, "error": "", "kind": "hf"}
    proxies = {"http": proxy, "https": proxy} if proxy else None
    try:
        response = requests.get(
            HUGGINGFACE_CREDITS_URL,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=timeout,
            proxies=proxies,
        )
    except requests.RequestException as exc:
        result["error"] = f"请求失败：{exc}"
        return result
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code >= 400:
        message = _extract_api_error(body, response.text[:160])
        if response.status_code == 401:
            message = message or "密钥无效或已过期"
        result["error"] = f"HTTP {response.status_code}: {message}"
        return result
    result["ok"] = True
    if isinstance(body, dict):
        # 兼容不同的字段命名，尽量把额度信息透传出去。
        for field in ("credits", "credit", "balance", "amount", "total", "remaining", "currency"):
            if field in body:
                result[field] = body[field]
        # 新版 HF 接口用 camelCase 的 balanceUsd + balances 数组
        if "balance" not in result:
            for field in ("balanceUsd", "balance_usd"):
                if field in body:
                    result["balance"] = body[field]
                    break
        if "currency" not in result:
            result["currency"] = "USD"
        balances = body.get("balances")
        if isinstance(balances, list):
            result["balance_items"] = [
                {
                    "name": str(item.get("name") or ""),
                    "type": str(item.get("type") or ""),
                    "balanceUsd": item.get("balanceUsd"),
                    "expiresAt": item.get("expiresAt"),
                }
                for item in balances
                if isinstance(item, dict)
            ]
        result["raw"] = body
    else:
        result["raw"] = body
    return result


def build_bohrium_balance_url(base_url: str = "") -> str:
    """从 Bohrium 的 base_url 推出余额地址：{base}/billing/balance。"""
    normalized = str(base_url or "").strip().rstrip("/") or BOHRIUM_DEFAULT_BASE_URL
    if normalized.endswith(BOHRIUM_BALANCE_PATH):
        return normalized
    return normalized + BOHRIUM_BALANCE_PATH


def query_bohrium_balance(
    key: str,
    base_url: str = "",
    proxy: str = "",
    timeout: int = 20,
) -> dict[str, Any]:
    """查询单个 Bohrium API Key 的余额。

    GET {base_url}/billing/balance
    Authorization: Bearer cpa_xxx
    响应示例：{"balance":"0.00","balance_cny":"0.00","currency":"CNY","photon":3965,"user_id":4807681}
    """
    token = str(key or "").strip()
    url = build_bohrium_balance_url(base_url)
    result: dict[str, Any] = {"key": token, "ok": False, "error": "", "kind": "boh", "url": url}
    proxies = {"http": proxy, "https": proxy} if proxy else None
    try:
        response = requests.get(
            url,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=timeout,
            proxies=proxies,
        )
    except requests.RequestException as exc:
        result["error"] = f"请求失败：{exc}"
        return result
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code >= 400:
        message = _extract_api_error(body, response.text[:160])
        if response.status_code == 401:
            message = message or "密钥无效或已过期"
        result["error"] = f"HTTP {response.status_code}: {message}"
        return result
    result["ok"] = True
    if isinstance(body, dict):
        for field in ("balance", "balance_cny", "currency", "photon", "user_id"):
            if field in body:
                result[field] = body[field]
    result["raw"] = body
    return result


def query_api_key_balance(
    kind: str,
    key: str,
    base_url: str = "",
    proxy: str = "",
    timeout: int = 20,
) -> dict[str, Any]:
    """按供应商类型查询单个 key 的余额。kind: hf / boh。"""
    if str(kind or "").strip().lower() == "boh":
        return query_bohrium_balance(key, base_url=base_url, proxy=proxy, timeout=timeout)
    return query_huggingface_credit(key, proxy=proxy, timeout=timeout)


BOHRIUM_PHOTON_CNY = 0.01  # Bohrium：1 光子 = ¥0.01
DEFAULT_MIN_BALANCE = 0.01


def provider_of_base_url(base_url: str) -> str:
    """根据 base_url 判断属于哪个供应商：boh / hf / cql / freepi / orcarouter / ''。"""
    raw = str(base_url or "").strip()
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    if "bohrium" in host or "/model-gateway" in path:
        return "boh"
    if "huggingface" in host:
        return "hf"
    if host == "api.cql.ca" or host.endswith(".cql.ca") or "cql.ca" in host:
        return "cql"
    if "freepi.ai" in host:
        return "freepi"
    if host == "api.orcarouter.ai" or host.endswith(".orcarouter.ai") or "orcarouter.ai" in host:
        return "orcarouter"
    return ""


def _to_float(value: Any, default: float | None = None) -> float | None:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def api_key_balance_amount(kind: str, item: dict[str, Any]) -> float | None:
    """把余额响应折算成一个可比较的数值（CNY 口径）。

    Bohrium 返回 balance/balance_cny/photon，按 1 光子 = ¥0.01 合并折算；
    HF 尽力从 raw 里取一个数值（balance/remaining/amount/credits）。
    无法解析时返回 None。
    """
    if not item.get("ok"):
        return None
    if str(kind or "").lower() == "boh":
        money = _to_float(item.get("balance_cny"))
        if money is None:
            money = _to_float(item.get("balance"))
        photon = _to_float(item.get("photon"), 0.0)
        if money is None and photon is None:
            return None
        return (money or 0.0) + (photon or 0.0) * BOHRIUM_PHOTON_CNY
    raw = item.get("raw")
    if isinstance(raw, dict):
        for field in ("balanceUsd", "balance_usd", "balance", "remaining", "amount"):
            value = _to_float(raw.get(field))
            if value is not None:
                return value
        credits = raw.get("credits")
        if isinstance(credits, (int, float)):
            return float(credits)
        if isinstance(credits, dict):
            for field in ("amount", "balance", "remaining"):
                value = _to_float(credits.get(field))
                if value is not None:
                    return value
        balances = raw.get("balances")
        if isinstance(balances, list) and balances:
            # 新版 HF：balances 是各笔 grant 的列表，汇总它们的 balanceUsd
            total = 0.0
            found = False
            for entry in balances:
                if not isinstance(entry, dict):
                    continue
                value = _to_float(entry.get("balanceUsd", entry.get("balance")))
                if value is not None:
                    total += value
                    found = True
            if found:
                return total
    for field in ("balance", "remaining", "amount"):
        value = _to_float(item.get(field))
        if value is not None:
            return value
    return None


def classify_balance(kind: str, item: dict[str, Any], min_balance: float = DEFAULT_MIN_BALANCE) -> tuple[str, float | None]:
    """返回 (status, amount)。

    status:
      usable  - 折算余额 >= min_balance
      low     - 有余额但低于 min_balance（不足以再调用一次）
      empty   - 余额 <= 0
      error   - 查询失败
      unknown - 查询成功但无法解析余额数值
    """
    if not item.get("ok"):
        return "error", None
    amount = api_key_balance_amount(kind, item)
    if amount is None:
        return "unknown", None
    if amount <= 0:
        return "empty", amount
    if amount < float(min_balance or 0):
        return "low", amount
    return "usable", amount


def mask_api_key(api_key: str) -> str:
    token = str(api_key or "").strip()
    if len(token) <= 14:
        return token[:4] + "…" if token else ""
    return token[:10] + "…" + token[-4:]


def sync_api_key_store(admin: Sub2APIAdmin, store_path: str | Path) -> dict[str, Any]:
    """把 sub2api 里 apikey 账号的明文 key 同步进本地密钥库。

    导出接口（/admin/accounts/data?type=apikey）有明文 credentials.api_key 但没有
    账号 id；列表接口有 id 但 api_key 被脱敏。两个接口支持同一套排序参数，
    这里都用 sort_by=id&sort_order=asc 拉取并逐位配对（同时校验 name/base_url
    是否一致，不一致时按名字+base_url 兜底匹配），得到每条 key 对应的全部账号 id。

    同名组里可能存在多把不同 key，旧的「按名字匹配」会把它们错配到同一个账号，
    因此按位置配对并累计一把 key 的多个 account_id（account_ids 数组）。
    导出接口在 sub2api 开启了 step-up 二次验证时会拒绝 admin API Key，
    此时返回 ok=False 和警告，不影响已存入本地库的 key。
    """
    try:
        exported = admin.export_api_key_accounts(sort_by="id", sort_order="asc")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "exported": 0, "linked": 0, "warnings": [f"导出 apikey 账号失败：{exc}"]}

    listed = admin.list_api_key_accounts(sort_by="id", sort_order="asc")

    def _norm_base(value: Any) -> str:
        return str(value or "").strip().rstrip("/").lower()

    # 按「位置」配对：两个接口都按 id 升序返回，顺序应一致
    aligned = len(listed) == len(exported) and len(listed) > 0
    pair_warnings: list[str] = []
    if aligned:
        for index, (account, item) in enumerate(zip(listed, exported)):
            if str(account.get("name") or "") != str(item.get("name") or ""):
                aligned = False
                pair_warnings.append(f"第 {index + 1} 个账号名称不一致（列表/导出），改用兜底匹配")
                break
            acct_base = _norm_base((account.get("credentials") or {}).get("base_url"))
            exp_base = _norm_base((item.get("credentials") or {}).get("base_url"))
            if acct_base and exp_base and acct_base != exp_base:
                aligned = False
                pair_warnings.append(f"第 {index + 1} 个账号 base_url 不一致（列表/导出），改用兜底匹配")
                break

    if aligned:
        pairs = list(zip(listed, exported))
    else:
        # 兜底：按 (name, base_url) 分组，组内按 id 升序与导出顺序一一对应
        by_name_base: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for account in listed:
            key = (str(account.get("name") or ""), _norm_base((account.get("credentials") or {}).get("base_url")))
            by_name_base.setdefault(key, []).append(account)
        pairs = []
        for item in exported:
            key = (str(item.get("name") or ""), _norm_base((item.get("credentials") or {}).get("base_url")))
            bucket = by_name_base.get(key) or []
            if bucket:
                pairs.append((bucket.pop(0), item))
            else:
                # 最后兜底：按名字任意取一个未用过的
                fallback = None
                for name_key, accounts in by_name_base.items():
                    if name_key[0] == key[0] and accounts:
                        fallback = accounts.pop(0)
                        break
                pairs.append((fallback, item))

    # 按 key 汇总：一把 key 可能对应多个账号（重复账号共用同一把 key）
    by_hash_entries: dict[str, dict[str, Any]] = {}
    account_groups: dict[str, list[int]] = {}
    linked = 0
    for account, item in pairs:
        if str(item.get("type") or "apikey") != "apikey":
            continue
        credentials = item.get("credentials") or {}
        api_key = str(credentials.get("api_key") or "").strip()
        if not api_key:
            continue
        key_hash = api_key_fingerprint(api_key)
        bucket = by_hash_entries.get(key_hash)
        if bucket is None:
            bucket = {
                "api_key": api_key,
                "base_url": credentials.get("base_url") or "",
                "name": item.get("name") or (account or {}).get("name") or "",
            }
            by_hash_entries[key_hash] = bucket
        if account is not None and account.get("id") is not None:
            try:
                aid = int(account["id"])
            except (TypeError, ValueError):
                aid = None
            if aid is not None:
                ids = account_groups.setdefault(key_hash, [])
                if aid not in ids:
                    ids.append(aid)
                linked += 1

    entries: list[dict[str, Any]] = []
    for key_hash, base in by_hash_entries.items():
        ids = account_groups.get(key_hash) or []
        entry = dict(base)
        if ids:
            entry["account_ids"] = ids
            entry["account_id"] = ids[0]
        entries.append(entry)
    if entries:
        apikey_vault.upsert(store_path, entries)
        # 对已知 account_ids 做精确校准（防止旧数据残留错误的单个 account_id）。
        # 一次批量写入：逐个 set_account_ids 会对整个 JSON 文件做 N 次读写（O(n^2)），
        # 2000+ 账号时耗时 ~90s，会触发 Cloudflare 超时。
        apikey_vault.set_account_ids_batch(store_path, account_groups)
    warnings = list(pair_warnings)
    if entries and linked == 0 and listed:
        warnings.append("已同步明文 key，但未能关联到账号 ID；请重新导入一次对应 key 以建立关联")
    return {"ok": True, "exported": len(entries), "linked": linked, "warnings": warnings}


def build_imported_key_inventory(
    admin: Sub2APIAdmin,
    store_path: str | Path,
) -> dict[str, Any]:
    """列出已入库的 apikey 账号 + 本地密钥库里已知的明文 key，供余额查询使用。

    返回 {"items": [{account_id, name, platform, base_url, has_key, key_hash,
                    masked_key, base_url_provider, status, error}], "warnings": [...]}
    """
    warnings: list[str] = []
    accounts = admin.list_api_key_accounts()
    keys = apikey_vault.load(store_path)
    by_account_id: dict[int, tuple[str, dict[str, Any]]] = {}
    for key_hash, entry in keys.items():
        ids = entry.get("account_ids") or ([entry.get("account_id")] if entry.get("account_id") is not None else [])
        for value in ids:
            try:
                aid = int(value)
            except (TypeError, ValueError):
                continue
            by_account_id.setdefault(aid, (key_hash, entry))

    items: list[dict[str, Any]] = []
    missing = 0
    for account in accounts:
        credentials = account.get("credentials") or {}
        extra = account.get("extra") or {}
        aid = account.get("id")
        try:
            aid_int = int(aid)
        except (TypeError, ValueError):
            aid_int = None
        key_hash = str(extra.get(API_KEY_HASH_EXTRA_KEY) or "").strip().lower()
        entry = by_account_id.get(aid_int) if aid_int is not None else None
        api_key = entry[1].get("api_key") if entry else ""
        if not api_key and key_hash:
            stored = keys.get(key_hash)
            api_key = stored.get("api_key") if stored else ""
        base_url = credentials.get("base_url") or (entry[1].get("base_url") if entry else "") or ""
        if not api_key:
            missing += 1
        items.append({
            "account_id": aid,
            "name": account.get("name") or "",
            "platform": account.get("platform") or "",
            "base_url": base_url,
            "base_url_provider": provider_of_base_url(base_url),
            "has_key": bool(api_key),
            "key_hash": key_hash or (entry[0] if entry else ""),
            "api_key": api_key,
            "masked_key": mask_api_key(api_key) if api_key else "",
            "status": account.get("status") or "",
            "error": account.get("error_message") or "",
        })
    if missing:
        warnings.append(f"{missing} 个已入库账号在本地没有明文 key（旧数据），可点「同步明文 Key」或重新导入一次")
    return {"items": items, "warnings": warnings}


def build_imported_key_balance_entry(item: dict[str, Any]) -> dict[str, Any]:
    """为 /api/imported-keys/balance 组装单条结果的公共字段（不含余额）。"""
    return {
        "account_id": item.get("account_id"),
        "name": item.get("name", ""),
        "base_url": item.get("base_url", ""),
        "has_key": item.get("has_key", False),
        "masked_key": item.get("masked_key", ""),
        "key_hash": item.get("key_hash", ""),
        "kind": item.get("base_url_provider") or "",
    }


def query_imported_key_balance(
    item: dict[str, Any],
    proxy: str = "",
    min_balance: float = DEFAULT_MIN_BALANCE,
    timeout: int = 20,
) -> dict[str, Any]:
    """查询单个已入库 key 的余额并分类，返回可直接下发给前端的 dict。"""
    entry = build_imported_key_balance_entry(item)
    if not item.get("has_key"):
        entry.update({"ok": False, "status": "no_key", "error": "本地没有该账号的明文 key"})
        return entry
    kind = item.get("base_url_provider") or ""
    if kind in ("cql", "freepi", "orcarouter"):
        entry.update({"ok": False, "status": "no_balance", "error": "该供应商没有公开的余额查询接口"})
        return entry
    if kind not in ("hf", "boh"):
        entry.update({"ok": False, "status": "unknown_provider", "error": "无法识别该 base_url 的供应商"})
        return entry
    balance = query_api_key_balance(kind, item.get("api_key", ""), base_url=item.get("base_url", ""), proxy=proxy, timeout=timeout)
    status, amount = classify_balance(kind, balance, min_balance=min_balance)
    entry.update({
        "ok": bool(balance.get("ok")),
        "status": status,
        "amount": amount,
        "error": balance.get("error", ""),
        "balance": balance.get("balance"),
        "balance_cny": balance.get("balance_cny"),
        "currency": balance.get("currency"),
        "photon": balance.get("photon"),
        "raw": balance.get("raw"),
    })
    return entry


def query_imported_key_balances(
    items: list[dict[str, Any]],
    proxy: str = "",
    min_balance: float = DEFAULT_MIN_BALANCE,
    workers: int = 16,
    timeout: int = 20,
    progress: Any = None,
) -> list[dict[str, Any]]:
    """并发查询一批已入库 key 的余额，保持输入顺序返回结果。

    progress(done, total) 可选：每完成一条回调一次，用于后台任务进度。
    """
    results: list[dict[str, Any] | None] = [None] * len(items)
    total = len(items)
    if total == 0:
        return []
    lock = threading.Lock()
    done = {"count": 0}

    def work(index: int, item: dict[str, Any]):
        try:
            entry = query_imported_key_balance(item, proxy=proxy, min_balance=min_balance, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            entry = build_imported_key_balance_entry(item)
            entry.update({"ok": False, "status": "error", "error": str(exc)})
        with lock:
            results[index] = entry
            done["count"] += 1
            if progress is not None:
                try:
                    progress(done["count"], total)
                except Exception:  # noqa: BLE001
                    pass

    with ThreadPoolExecutor(max_workers=max(1, min(int(workers or 16), 32))) as pool:
        futures = [pool.submit(work, i, item) for i, item in enumerate(items)]
        for future in as_completed(futures):
            future.result()
    return [entry for entry in results if entry is not None]


def batch_delete_api_key_accounts(
    admin: Sub2APIAdmin,
    account_ids: list[int],
    store_path: str | Path | None = None,
) -> dict[str, Any]:
    """批量删除 apikey 账号：优先用 sub2api 的 /accounts/batch-delete，失败回退逐条删除。

    返回 {"deleted": [...], "failed": [{"account_id", "error"}]}。
    """
    ids = [int(x) for x in account_ids]
    deleted: list[int] = []
    failed: list[dict[str, Any]] = []
    chunk_size = 200
    if ids:
        for start in range(0, len(ids), chunk_size):
            chunk = ids[start : start + chunk_size]
            try:
                data = admin._request("POST", "/api/v1/admin/accounts/batch-delete", {"account_ids": chunk})  # noqa: SLF001
                success_ids = [int(x) for x in (data.get("success_ids") or [])] if isinstance(data, dict) else []
                failed_ids = [int(x) for x in (data.get("failed_ids") or [])] if isinstance(data, dict) else []
                errors = {
                    int(err.get("account_id")): str(err.get("error") or "")
                    for err in ((data.get("errors") or []) if isinstance(data, dict) else [])
                    if isinstance(err, dict) and err.get("account_id") is not None
                }
                if not success_ids and not failed_ids:
                    raise RuntimeError("unexpected batch-delete response")
                deleted.extend(success_ids)
                for aid in failed_ids:
                    failed.append({"account_id": aid, "error": errors.get(aid, "删除失败")})
            except Exception:  # noqa: BLE001
                # 老版本 sub2api 没有 batch-delete，回退逐条删除
                for aid in chunk:
                    try:
                        admin.delete_account(aid)
                        deleted.append(aid)
                    except Exception as exc:  # noqa: BLE001
                        failed.append({"account_id": aid, "error": str(exc)})
    if store_path is not None and deleted:
        apikey_vault.remove(store_path, account_ids=deleted)
    return {"deleted": deleted, "failed": failed}


def delete_api_key_accounts(
    admin: Sub2APIAdmin,
    account_ids: list[int],
    store_path: str | Path | None = None,
) -> dict[str, Any]:
    """按账号 ID 批量删除 sub2api apikey 账号，并从本地密钥库移除对应条目。"""
    return batch_delete_api_key_accounts(admin, account_ids, store_path=store_path)


def import_api_key_accounts_cli(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    """命令行入口：把一行一个 API Key 导入为 sub2api 的 apikey 账号。"""
    site = args.site or cfg.get("site") or ""
    admin_key = args.admin_key or cfg.get("admin_key") or os.environ.get("SUB2API_ADMIN_KEY", "")
    admin_email = getattr(args, "admin_email", "") or cfg.get("admin_email", "")
    admin_password = getattr(args, "admin_password", "") or cfg.get("admin_password", "")
    base_url = (args.api_key_base_url or cfg.get("api_key_base_url", "")).strip()
    if not base_url:
        print("缺少 --api-key-base-url（API Key 账号共用的 base_url）", file=sys.stderr)
        return 2

    raw = args.api_key_text or ""
    if not raw and args.api_key_file:
        raw = Path(args.api_key_file).read_text(encoding="utf-8-sig")
    keys, errors = parse_api_key_lines(raw)
    for error in errors:
        print(f"[输入警告] {error}", file=sys.stderr)
    if not keys:
        print("没有可导入的 API Key。", file=sys.stderr)
        return 2

    group_ids: list[int] = []
    raw_group = args.group_id or (",".join(str(x) for x in cfg.get("group_ids", [])) if cfg.get("group_ids") else "")
    if raw_group:
        group_ids = [int(x.strip()) for x in str(raw_group).split(",") if str(x).strip()]
    model_mapping = parse_model_mapping(getattr(args, "model_mapping", "") or cfg.get("model_mapping", ""))

    payloads = build_api_key_accounts(
        keys,
        base_url,
        platform=args.api_key_platform or cfg.get("api_key_platform", "openai"),
        name_prefix=args.api_key_prefix or cfg.get("api_key_prefix", ""),
        group_ids=group_ids,
        model_mapping=model_mapping,
        priority=int(getattr(args, "priority", None) or cfg.get("priority", 1) or 1),
        concurrency=int(getattr(args, "account_concurrency", None) or cfg.get("account_concurrency", 10) or 10),
        responses_mode=normalize_api_key_responses_mode(
            getattr(args, "api_key_responses_mode", "") or cfg.get("api_key_responses_mode", "")
        ),
    )

    if not site or not (admin_key or (admin_email and admin_password)):
        out = Path(args.json_out or f"sub2api-apikey-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
        out.write_text(
            json.dumps({"type": "sub2api-data", "version": 1, "exported_at": now_iso(), "proxies": [], "accounts": payloads}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"未提供 site/admin-key，已写出导入 JSON: {out} ({len(payloads)} 个账号)")
        return 0

    admin = Sub2APIAdmin(site, admin_key, admin_email, admin_password)
    if not group_ids:
        group_ids = resolve_group_ids(admin, group_ids, args.group_name or cfg.get("group_name", ""))
        for payload in payloads:
            payload["group_ids"] = group_ids
    vault_path = getattr(args, "vault_path", "") or cfg.get("vault_path") or default_vault_path()
    store_path = apikey_vault.path_for(vault_path)
    legacy_ids = apikey_vault.account_ids_map(store_path)
    response = admin.import_api_key_accounts_dedup(payloads, legacy_account_ids=legacy_ids)
    # 保存成功导入的明文 key 到本地私密库（用于后续余额查询与去重）
    # 一把 key 可能对应多个账号（重复账号），这里收集全部 account_id
    ids_by_hash: dict[str, list[int]] = {}
    name_by_hash: dict[str, str] = {}
    for item in response.get("results") or []:
        if not item.get("success"):
            continue
        key_hash = str(item.get("key_hash") or "")
        if not key_hash:
            continue
        aids = ids_by_hash.setdefault(key_hash, [])
        aid = item.get("account_id")
        if aid is not None:
            try:
                aid_int = int(aid)
                if aid_int not in aids:
                    aids.append(aid_int)
            except (TypeError, ValueError):
                pass
        if item.get("name"):
            name_by_hash.setdefault(key_hash, str(item.get("name")))
    entries = []
    for payload in payloads:
        credentials = payload.get("credentials") or {}
        api_key = str(credentials.get("api_key") or "")
        key_hash = api_key_fingerprint(api_key)
        if key_hash not in ids_by_hash:
            continue
        ids = ids_by_hash[key_hash]
        entry: dict[str, Any] = {
            "api_key": api_key,
            "base_url": credentials.get("base_url") or "",
            "name": name_by_hash.get(key_hash) or payload.get("name") or "",
        }
        if ids:
            entry["account_ids"] = ids
            entry["account_id"] = ids[0]
        entries.append(entry)
    if entries:
        apikey_vault.upsert(store_path, entries)
    print(f"sub2api: {site}")
    print(f"目标分组: {group_ids}")
    print(
        f"导入 API Key 账号：新建 {response.get('created', 0)}，"
        f"更新已有 {response.get('updated', 0)}，失败 {response.get('failed', 0)}"
    )
    for item in response.get("results") or []:
        if not item.get("success"):
            print(f"  ✗ {item.get('name')}: {item.get('error')}", file=sys.stderr)
    return 0 if not response.get("failed") else 1


def run_batch(args: argparse.Namespace, cfg: dict[str, Any], accounts: list[AccountLine]) -> list[AccountResult]:
    site = args.site or cfg.get("site") or ""
    admin_key = args.admin_key or cfg.get("admin_key") or os.environ.get("SUB2API_ADMIN_KEY", "")
    admin_email = getattr(args, "admin_email", "") or cfg.get("admin_email", "")
    admin_password = getattr(args, "admin_password", "") or cfg.get("admin_password", "")
    update_existing = bool(getattr(args, "update_existing", False) or cfg.get("update_existing", False))
    group_ids: list[int] = []
    if args.group_id:
        group_ids = [int(x.strip()) for x in str(args.group_id).split(",") if x.strip()]
    elif cfg.get("group_ids"):
        group_ids = [int(x) for x in cfg["group_ids"]]
    group_name = args.group_name or cfg.get("group_name") or ""
    proxy = args.proxy if args.proxy is not None else cfg.get("proxy", "")
    proxy_list = []
    if args.proxy_file:
        proxy_list = [line.strip() for line in Path(args.proxy_file).read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    concurrency = int(args.concurrency if args.concurrency is not None else cfg.get("concurrency", 1))
    delay = float(args.delay if args.delay is not None else cfg.get("delay", 1.0))
    retries = int(args.retries if args.retries is not None else cfg.get("retries", 0))
    priority = int(args.priority if args.priority is not None else cfg.get("priority", 1))
    account_concurrency = int(args.account_concurrency if args.account_concurrency is not None else cfg.get("account_concurrency", 10))
    rate_multiplier = args.rate_multiplier if getattr(args, "rate_multiplier", None) is not None else cfg.get("rate_multiplier")
    name_template = args.name_template or cfg.get("name_template") or "{email}"
    all_workspaces = bool(getattr(args, "all_workspaces", False) or cfg.get("all_workspaces", False))
    skip_personal = bool(getattr(args, "skip_personal", False) or cfg.get("skip_personal", False))
    only_existing = bool(getattr(args, "only_existing", False) or cfg.get("only_existing", False))
    vault_path = getattr(args, "vault_path", "") or cfg.get("vault_path") or default_vault_path()
    vault_enabled = not bool(getattr(args, "no_vault", False)) and not os.environ.get("POOLPILOT_NO_VAULT")
    model_mapping = parse_model_mapping(getattr(args, "model_mapping", "") or cfg.get("model_mapping", ""))

    admin: Sub2APIAdmin | None = None
    existing: dict[str, dict[str, Any]] = {}
    if site and (admin_key or (admin_email and admin_password)) and not args.no_import:
        admin = Sub2APIAdmin(site, admin_key, admin_email, admin_password)
        group_ids = resolve_group_ids(admin, group_ids, group_name)
        try:
            existing = admin.list_existing_map()
        except Exception as exc:  # noqa: BLE001
            print(f"[警告] 读取已有账号失败，将不跳过重复账号：{exc}", file=sys.stderr)
        groups = admin.list_groups()
        selected = [g for g in groups if int(g.get("id")) in group_ids]
        group_desc = ", ".join(f"{g.get('id')}:{g.get('name')}" for g in selected)
        print(f"sub2api: {site}")
        print(f"目标分组: {group_desc or group_ids}")
        print(f"已有 OpenAI OAuth 账号: {len(existing)} 个标识")
    elif args.no_import:
        print("模式: 只生成 sub2api 导入 JSON（不直接入库）")
    else:
        print("模式: 未提供 site/admin-key，只生成 sub2api 导入 JSON")

    if args.dry_run:
        print("dry-run: 只校验账号与配置，不执行登录。")
        return [AccountResult(email=a.email, status="success") for a in accounts]

    if vault_enabled:
        for account in accounts:
            account_vault.upsert(
                vault_path,
                account_to_record(account),
                last_attempt_at=now_iso(),
                last_status="pending",
            )

    results: list[AccountResult] = []
    lock = threading.Lock()
    counters = {"done": 0}

    def decorate(result: AccountResult, position: int = 0, workspace_total: int = 0):
        if result.status != "success" or not result.payload:
            return
        base_name = name_template.format(email=result.email)
        workspace_label = ""
        if all_workspaces and result.workspace:
            workspace_label = workspace_name(result.workspace, position)
            if workspace_total > 1:
                base_name = f"{base_name} [{workspace_label}]"
        result.payload["name"] = base_name
        result.payload["priority"] = priority
        result.payload["concurrency"] = account_concurrency
        if rate_multiplier is not None:
            result.payload["rate_multiplier"] = float(rate_multiplier)
        if group_ids:
            result.payload["group_ids"] = group_ids
        if model_mapping:
            # sub2api 的模型映射存在账号 credentials.model_mapping，
            # 左键=客户端请求的模型，右键=实际发往上游的模型。
            credentials = result.payload.setdefault("credentials", {})
            credentials["model_mapping"] = dict(model_mapping)
        if result.workspace:
            extra = result.payload.setdefault("extra", {})
            extra["workspace_id"] = str(result.workspace.get("id") or "")
            extra["workspace_name"] = workspace_label or workspace_name(result.workspace)
            extra["workspace_kind"] = str(result.workspace.get("kind") or result.workspace.get("type") or "")

    def worker(index: int, account: AccountLine) -> list[AccountResult]:
        if delay > 0 and index > 0:
            time.sleep(delay)
        account_proxy = account.proxy or (proxy_list[index % len(proxy_list)] if proxy_list else proxy)
        attempts = retries + 1
        last_results: list[AccountResult] = []
        for attempt in range(1, attempts + 1):
            if attempt > 1:
                log(f"    ↻ 重试 {account.email} ({attempt}/{attempts})")
            if all_workspaces:
                batch_results = login_all_workspaces(
                    account,
                    account_proxy,
                    verbose=args.verbose,
                    skip_personal=skip_personal,
                )
                for pos, result in enumerate(batch_results):
                    decorate(result, pos, len(batch_results))
                last_results = batch_results
                if any(result.status == "success" for result in batch_results):
                    break
            else:
                result = login_one(
                    account,
                    account_proxy,
                    verbose=args.verbose,
                    preferred_workspace_kind="team" if skip_personal else "",
                )
                if result.status == "success" and skip_personal and result.workspace and is_personal_workspace(result.workspace):
                    result.status = "skipped"
                    result.error = "仅个人空间，已按设置跳过"
                if result.status == "success":
                    decorate(result)
                    last_results = [result]
                    break
                last_results = [result]
            if not last_results or not is_retryable_error(last_results[0].error):
                break
            time.sleep(min(10, 2 * attempt))
        return last_results or [AccountResult(email=account.email, status="failed", error="未知错误")]

    total = len(accounts)
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = {}
        for index, account in enumerate(accounts):
            if args.skip_existing and not all_workspaces and account.email.lower() in existing and not update_existing:
                result = AccountResult(email=account.email, status="skipped")
                results.append(result)
                log(f"[{len(results)}/{total}] ⏭  {account.email} 已存在，跳过")
                continue
            futures[pool.submit(worker, index, account)] = (index, account)
        for future in as_completed(futures):
            index, account = futures[future]
            try:
                batch_results = future.result()
            except Exception as exc:  # noqa: BLE001
                batch_results = [AccountResult(email=account.email, status="failed", error=str(exc))]
            with lock:
                counters["done"] += 1
                results.extend(batch_results)
                done = counters["done"]
            for result in batch_results:
                icon = "✅" if result.status == "success" else "❌"
                detail = f" 套餐={result.plan_type}" if result.plan_type else ""
                if result.workspace:
                    detail += f" 空间={workspace_name(result.workspace)}"
                if result.error:
                    detail += f" 原因={result.error}"
                log(f"[{done}/{total}] {icon} {account.email} ({result.duration:.1f}s){detail}")

    # 按输入顺序整理结果
    order = {account.email: index for index, account in enumerate(accounts)}
    results.sort(key=lambda item: order.get(item.email, 999999))

    # 直接入库
    if admin is not None:
        successful = [r for r in results if r.status == "success" and r.payload]
        create_queue: list[AccountResult] = []

        # 先处理已存在账号：--update-existing 时用新 token 覆盖原账号凭据
        for result in successful:
            credentials = (result.payload or {}).get("credentials") or {}
            account_id = str(credentials.get("chatgpt_account_id") or "").strip().lower()
            user_id = str(credentials.get("chatgpt_user_id") or "").strip().lower()
            existing_item = existing.get(result.email.lower())
            if not existing_item and account_id and user_id:
                candidate = existing.get(f"{account_id}|{user_id}")
                candidate_name = str((candidate or {}).get("name") or "").strip().lower()
                # Never let a composite workspace/user key overwrite an
                # account whose display name is a different email address.
                if candidate and not (EMAIL_RE.fullmatch(candidate_name) and candidate_name != result.email.lower()):
                    existing_item = candidate
            if existing_item and args.skip_existing and not update_existing:
                result.status = "skipped"
                log(f"    ⏭  {result.email}{(' [' + workspace_name(result.workspace) + ']') if result.workspace else ''} 已存在，跳过")
                continue
            if not existing_item:
                if only_existing:
                    result.status = "skipped"
                    result.error = "sub2api 中没有对应账号，跳过"
                    continue
                create_queue.append(result)
                continue
            try:
                status = admin.update_account(
                    int(existing_item["id"]),
                    {
                        "name": existing_item.get("name") or (result.payload or {}).get("name"),
                        "notes": existing_item.get("notes") or (result.payload or {}).get("notes"),
                        "type": "oauth",
                        "credentials": (result.payload or {}).get("credentials"),
                        "extra": (result.payload or {}).get("extra"),
                        "group_ids": existing_item.get("group_ids") or group_ids,
                        "concurrency": existing_item.get("concurrency") or account_concurrency,
                        "priority": existing_item.get("priority") or priority,
                        "rate_multiplier": rate_multiplier if rate_multiplier is not None else existing_item.get("rate_multiplier"),
                        "auto_pause_on_expired": existing_item.get("auto_pause_on_expired", True),
                        "confirm_mixed_channel_risk": True,
                    },
                )
                result.status = "updated"
                result.account_id = int(status.get("id") or existing_item["id"])
            except Exception as exc:  # noqa: BLE001
                result.status = "import_failed"
                result.error = f"更新原账号失败：{exc}"

        import_batch_size = int(cfg.get("import_batch_size", 10))
        for start in range(0, len(create_queue), max(1, import_batch_size)):
            chunk = create_queue[start : start + max(1, import_batch_size)]
            try:
                response = admin.create_batch([r.payload for r in chunk if r.payload])
                result_items = response.get("results") or []
                by_name = {str(item.get("name") or ""): item for item in result_items}
                for result in chunk:
                    item = by_name.get(str((result.payload or {}).get("name") or ""))
                    if item and item.get("success"):
                        result.status = "imported"
                        result.account_id = item.get("id")
                    else:
                        result.status = "import_failed"
                        result.error = str((item or {}).get("error") or response.get("error") or "批量创建失败")
            except Exception as exc:  # noqa: BLE001
                for result in chunk:
                    result.status = "import_failed"
                    result.error = str(exc)

    if vault_enabled:
        for result in results:
            account_vault.record_result(vault_path, {"email": result.email}, result)

    # 生成导入 JSON
    json_out = args.json_out or cfg.get("json_out") or ""
    if not json_out and (args.no_import or not (site and admin_key)):
        json_out = f"sub2api-import-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    if json_out:
        payload_accounts = []
        for result in results:
            if result.payload:
                item = dict(result.payload)
                # 导入文件不需要 group_ids（sub2api 导入接口会使用默认分组）
                item.pop("group_ids", None)
                payload_accounts.append(item)
        document = {
            "type": "sub2api-data",
            "version": 1,
            "exported_at": now_iso(),
            "proxies": [],
            "accounts": payload_accounts,
        }
        out_path = Path(json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写出 sub2api 导入 JSON: {out_path} ({len(payload_accounts)} 个账号)")

    # 报告
    report_out = args.report_out or cfg.get("report_out") or f"poolpilot-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    if report_out:
        report = {
            "generated_at": now_iso(),
            "site": site,
            "group_ids": group_ids,
            "total": len(results),
            "success": sum(1 for r in results if r.status in ("success", "imported", "updated", "skipped")),
            "failed": sum(1 for r in results if r.status in ("failed", "import_failed")),
            "items": [
                {
                    "email": r.email,
                    "status": r.status,
                    "account_id": r.account_id,
                    "plan_type": r.plan_type,
                    "duration_seconds": round(r.duration, 2),
                    "error": r.error,
                }
                for r in results
            ],
        }
        Path(report_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写出导入报告: {report_out}")

    return results


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="ChatGPT 账号（邮箱/密码/2FA）批量导入 sub2api 号池",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--config", default="config.json", help="配置文件路径（默认 config.json）")
    parser.add_argument("--file", "-f", default="", help="账号文件；不填则从 stdin 读取")
    parser.add_argument("--from-vault", action="store_true", help="从本地账号库读取账号重新登录")
    parser.add_argument("--vault-email", default="", help="只重新登录账号库中的指定邮箱（可逗号分隔）")
    parser.add_argument("--vault-path", default="", help="账号库路径（默认 accounts-vault.json）")
    parser.add_argument("--no-vault", action="store_true", help="不保存账号到本地账号库")
    parser.add_argument("--scan-401", action="store_true", help="扫描 sub2api 中 401 的 OpenAI 账号并尝试从账号库重登")
    parser.add_argument("--scan-limit", type=int, default=0, help="401 扫描最多处理几个账号（0 不限制）")
    parser.add_argument("--site", default="", help="sub2api 地址，如 http://127.0.0.1:8080")
    parser.add_argument("--admin-key", default="", help="sub2api 管理员 API Key（x-api-key）")
    parser.add_argument("--admin-email", default="", help="sub2api 管理员邮箱（没有 API Key 时使用）")
    parser.add_argument("--admin-password", default="", help="sub2api 管理员密码（没有 API Key 时使用）")
    parser.add_argument("--group-id", default="", help="目标分组 ID，多个用逗号分隔")
    parser.add_argument("--group-name", default="", help="目标分组名称（如 gpt-free）")
    parser.add_argument("--proxy", default=None, help="全局代理：http://user:pass@host:port 或 host:port:user:pass")
    parser.add_argument("--proxy-file", default="", help="代理列表文件，每行一个，按账号轮换")
    parser.add_argument("--concurrency", type=int, default=None, help="并发登录线程数（默认 1）")
    parser.add_argument("--delay", type=float, default=None, help="每个账号启动前的间隔秒数（默认 1.0）")
    parser.add_argument("--timeout", type=float, default=420, help="单账号超时（秒，预留参数）")
    parser.add_argument("--retries", type=int, default=None, help="可重试错误的重试次数（默认 0）")
    parser.add_argument("--priority", type=int, default=None, help="sub2api 账号优先级（默认 1）")
    parser.add_argument("--rate-multiplier", type=float, default=None, help="sub2api 账号倍率（默认由服务端决定）")
    parser.add_argument("--account-concurrency", type=int, default=None, help="sub2api 账号并发数（默认 10）")
    parser.add_argument("--name-template", default="", help="账号名称模板，默认 {email}")
    parser.add_argument("--model-mapping", default="", help="模型映射，每行一条 请求模型=上游模型（如 gpt-5.5=gpt-5.1-codex）")
    parser.add_argument("--api-key-file", default="", help="API Key 账号文件，每行一个 key（与 --file 二选一）")
    parser.add_argument("--api-key-text", default="", help="直接给出 API Key 文本，每行一个 key")
    parser.add_argument("--api-key-base-url", default="", help="API Key 账号共用的 base_url，如 https://relay.example.com/v1")
    parser.add_argument("--api-key-platform", default="openai", help="API Key 账号平台（openai/anthropic/gemini/grok，默认 openai）")
    parser.add_argument("--api-key-prefix", default="", help="API Key 账号名称前缀（默认取 base_url 主机名）")
    parser.add_argument("--api-key-responses-mode", default="", help="apikey 账号 Responses 模式：auto（自适应）/ force_responses / force_chat_completions（默认）")
    parser.add_argument("--json-out", default="", help="写出 sub2api-data 导入 JSON 的路径")
    parser.add_argument("--report-out", default="", help="写出 JSON 报告的路径")
    parser.add_argument("--no-import", action="store_true", help="只生成 JSON，不直接写入 sub2api")
    parser.add_argument("--skip-existing", dest="skip_existing", action="store_true", default=True, help="跳过已存在的 OpenAI OAuth 账号（默认开启）")
    parser.add_argument("--no-skip-existing", dest="skip_existing", action="store_false", help="不跳过已存在账号")
    parser.add_argument("--update-existing", action="store_true", default=False, help="已存在同邮箱账号时，用新 token 更新原账号（而不是跳过）")
    parser.add_argument("--all-workspaces", action="store_true", default=False, help="Team 账号：导入该账号下所有空间（个人/Team）各一条账号记录")
    parser.add_argument("--skip-personal", action="store_true", default=False, help="不导入个人空间，只导入 Team/组织空间")
    parser.add_argument("--dry-run", action="store_true", help="只校验输入与配置")
    parser.add_argument("--verbose", "-v", action="store_true", help="输出协议调试日志（不会打印密码/令牌）")
    parser.add_argument("--serve", action="store_true", help="启动本地 Web 控制台")
    parser.add_argument("--port", type=int, default=8899, help="Web 控制台端口（默认 8899）")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cfg = load_config(args.config) if args.config else {}

    if args.serve:
        from webui import serve

        return serve(args, cfg)

    vault_path = args.vault_path or cfg.get("vault_path") or default_vault_path()
    args.vault_path = vault_path

    if args.api_key_file or args.api_key_text:
        return import_api_key_accounts_cli(args, cfg)

    if args.scan_401:
        site = args.site or cfg.get("site") or ""
        admin_key = args.admin_key or cfg.get("admin_key") or os.environ.get("SUB2API_ADMIN_KEY", "")
        admin_email = args.admin_email or cfg.get("admin_email", "")
        admin_password = args.admin_password or cfg.get("admin_password", "")
        admin = Sub2APIAdmin(site, admin_key, admin_email, admin_password)
        plan = build_401_relogin_plan(admin, vault_path, args.scan_limit)
        print(f"扫描完成：OpenAI OAuth 账号 {plan['total_accounts']} 个，401 账号 {plan['401_count']} 个，"
              f"账号库可用 {plan['queued']} 个")
        if plan["missing"]:
            print("账号库缺少凭据：" + ", ".join(plan["missing"][:20]), file=sys.stderr)
        if not plan["accounts"]:
            return 0
        args.update_existing = True
        args.only_existing = True
        args.no_import = False
        results = run_batch(args, cfg, plan["accounts"])
        print_summary(results)
        return 0 if all(result.status in ("success", "imported", "updated", "skipped") for result in results) else 1

    if args.from_vault:
        records = account_vault.list_accounts(vault_path)
        wanted = {item.strip().lower() for item in str(args.vault_email or "").split(",") if item.strip()}
        if wanted:
            records = [record for record in records if str(record.get("email") or "").strip().lower() in wanted]
        accounts = []
        errors = []
        for record in records:
            email = str(record.get("email") or "").strip().lower()
            if not email or not record.get("password") or not (record.get("totp_secret") or record.get("totp_code")):
                errors.append(f"账号库记录不完整：{email or '<空>'}")
                continue
            accounts.append(account_from_record(record))
        print(f"从账号库读取到 {len(accounts)} 个可重新登录账号。")
    elif args.file:
        accounts, errors = parse_account_file(args.file)
    else:
        raw = sys.stdin.read()
        lines = [line.strip() for line in raw.splitlines()]
        accounts = []
        errors = []
        seen: set[str] = set()
        for index, line in enumerate(lines, start=1):
            if not line or line.startswith("#"):
                continue
            try:
                account = parse_account_line(line, index)
            except ValueError as exc:
                errors.append(f"第 {index} 行：{exc}")
                continue
            if account.email in seen:
                errors.append(f"第 {index} 行：重复邮箱 {account.email}，已跳过")
                continue
            seen.add(account.email)
            accounts.append(account)

    for error in errors:
        print(f"[输入警告] {error}", file=sys.stderr)
    if not accounts:
        print("没有可处理的账号。", file=sys.stderr)
        return 2

    print(f"读取到 {len(accounts)} 个有效账号。")
    results = run_batch(args, cfg, accounts)
    print_summary(results)
    return 0 if all(r.status in ("success", "imported", "updated", "skipped") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
