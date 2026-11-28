#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local web console for poolpilot (optional, stdlib only)."""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import poolpilot as core
import vault as account_vault
import web_settings as settings_store

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
SCAN_LOCK = threading.Lock()
SCAN_STATE: dict = {
    "enabled": False,
    "interval_minutes": 10,
    "last_scan_at": "",
    "last_job_id": "",
    "last_count": 0,
    "last_error": "",
}

INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PoolPilot 控制台</title>
<style>
  :root { color-scheme: dark; --bg:#0b1020; --card:#121a2e; --line:#24304d; --text:#e7ecf7; --muted:#93a4c4; --accent:#4f8cff; --ok:#36d399; --bad:#ff6b6b; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; background: radial-gradient(circle at top, #162247 0, var(--bg) 45%); color:var(--text); }
  .wrap { max-width: 1180px; margin: 0 auto; padding: 28px 18px 60px; }
  h1 { font-size: 22px; margin: 0 0 6px; }
  .sub { color: var(--muted); font-size: 13px; margin-bottom: 20px; }
  .grid { display:grid; grid-template-columns: 1.2fr .8fr; gap: 18px; }
  @media (max-width: 900px) { .grid { grid-template-columns: 1fr; } }
  .card { background: rgba(18,26,46,.9); border:1px solid var(--line); border-radius: 14px; padding: 16px; box-shadow: 0 10px 30px rgba(0,0,0,.25); }
  label { display:block; font-size:12px; color:var(--muted); margin: 12px 0 6px; }
  input, textarea, select { width:100%; background:#0c1426; color:var(--text); border:1px solid var(--line); border-radius:9px; padding:10px 11px; font: inherit; }
  textarea { min-height: 280px; resize: vertical; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 13px; line-height: 1.55; }
  .row { display:grid; grid-template-columns: 1fr 1fr; gap: 12px; }
  button { margin-top: 16px; width:100%; padding: 12px 16px; border:0; border-radius:10px; background: linear-gradient(135deg,#4f8cff,#7b61ff); color:white; font-weight: 700; font-size: 14px; cursor:pointer; }
  button:disabled { opacity:.55; cursor:not-allowed; }
  .hint { color:var(--muted); font-size:12px; margin-top:10px; line-height:1.6; }
  .status { font-size:13px; color:var(--muted); margin: 8px 0 12px; }
  .summary { display:flex; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
  .pill { padding: 6px 10px; border-radius: 999px; background:#0c1426; border:1px solid var(--line); font-size:12px; }
  .pill.ok { color: var(--ok); }
  .pill.bad { color: var(--bad); }
  table { width:100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { text-align:left; padding: 8px 8px; border-bottom:1px solid var(--line); vertical-align: top; }
  th { color:var(--muted); font-weight:600; }
  .ok { color: var(--ok); }
  .bad { color: var(--bad); }
  .skip { color: #f6c453; }
  pre { background:#0c1426; border:1px solid var(--line); border-radius:10px; padding:12px; overflow:auto; font-size:12px; }
  .multi-select { position:relative; flex:1; }
  .multi-trigger { width:100%; margin-top:0; padding:10px 11px; text-align:left; background:#0c1426; border:1px solid var(--line); color:var(--text); border-radius:9px; font-weight:500; }
  .multi-panel { position:absolute; z-index:20; left:0; right:0; top:calc(100% + 5px); background:#0c1426; border:1px solid var(--line); border-radius:10px; max-height:240px; overflow:auto; padding:6px; box-shadow:0 14px 30px rgba(0,0,0,.35); }
  .multi-option { display:flex; align-items:center; gap:9px; padding:8px; border-radius:7px; color:var(--text); font-size:13px; cursor:pointer; }
  .multi-option:hover { background:#16203a; }
  .multi-option input { width:auto; accent-color:#4f8cff; }
  .multi-hint { color:var(--muted); font-size:11px; margin-top:5px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>PoolPilot 控制台</h1>
  <div class="sub">邮箱----密码----2FA 批量转换 OpenAI OAuth 并写入 sub2api 号池</div>
  <div class="grid">
    <div class="card">
      <label>账号列表（每行：邮箱----密码----2FA密钥[----代理]）</label>
      <textarea id="accounts" spellcheck="false" autocomplete="off"></textarea>
      <div class="hint">每行一个账号，格式：邮箱----密码----2FA长期密钥。2FA 不是 6 位动态码；密码含连续 4 个短横线时请用 | 分隔。输入内容会持久化到服务器本地；导入成功的行会自动从输入框移除，失败的行保留以便重试。</div>
    </div>
    <div class="card">
      <label>sub2api 地址</label>
      <input id="site" placeholder="http://127.0.0.1:8080">
      <label>管理员 API Key（x-api-key，可留空）</label>
      <input id="admin_key" type="password" autocomplete="new-password" placeholder="admin-...">
      <div class="row">
        <div><label>管理员邮箱（无 API Key 时使用）</label><input id="admin_email" autocomplete="off" placeholder="admin@example.com"></div>
        <div><label>管理员密码</label><input id="admin_password" type="password" autocomplete="new-password" placeholder="留空沿用已保存密码"></div>
      </div>
      <div class="row">
        <div>
          <label>导入分组</label>
          <div style="display:flex;gap:8px;align-items:center">
            <div class="multi-select" id="group_multiselect">
              <button id="group_trigger" type="button" class="multi-trigger">请选择分组</button>
              <div id="group_panel" class="multi-panel" hidden>
                <div id="group_options"></div>
              </div>
            </div>
            <button id="load_groups" type="button" style="width:auto;margin-top:0;padding:9px 10px;white-space:nowrap">获取分组</button>
          </div>
          <div class="multi-hint">下拉多选，最多同时选择 2 个分组</div>
        </div>
        <div><label>并发</label><input id="concurrency" type="number" min="1" max="10" value="2"></div>
      </div>
      <label>全局代理（可选）</label>
      <input id="proxy" placeholder="http://user:pass@host:port">
      <label style="display:flex;align-items:center;gap:8px;margin-top:12px">
        <input id="update_existing" type="checkbox" style="width:auto"> 已存在同邮箱时更新原账号
      </label>
      <label style="display:flex;align-items:center;gap:8px;margin-top:8px">
        <input id="all_workspaces" type="checkbox" style="width:auto"> Team 账号导入所有空间
      </label>
      <label style="display:flex;align-items:center;gap:8px;margin-top:8px">
        <input id="skip_personal" type="checkbox" style="width:auto"> 只导入空间账号（跳过个人空间）
      </label>
      <button id="save_settings" type="button" style="background:linear-gradient(135deg,#2d7d5f,#36b37e);margin-top:10px">保存配置到本地</button>
      <button id="start">开始导入</button>
      <div class="hint">站点、密钥、分组等配置会保存到服务器本地 `data/web-settings.json`；下次打开自动恢复。管理员密码不会回显到页面。</div>
    </div>
  </div>
  <div class="card" style="margin-top:18px">
    <div class="status" id="status">等待任务…</div>
    <div class="summary" id="summary"></div>
    <div id="results"></div>
  </div>
  <div class="card" style="margin-top:18px">
    <div class="status">已登录账号（本地账号库，勾选后一键重新登录）</div>
    <div id="vault"></div>
    <button id="relogin" style="margin-top:12px">重新登录选中账号</button>
  </div>
  <div class="card" style="margin-top:18px">
    <div class="status">sub2api 当前 OpenAI OAuth 账号 <button id="refresh_accounts" type="button" style="width:auto;margin-top:0;padding:6px 10px;float:right">刷新列表</button></div>
    <div id="accounts"></div>
    <div class="status" id="scan_status" style="margin-top:14px">401 扫描：未运行</div>
    <button id="scan401">扫描并重登 401 账号</button>
    <label style="display:flex;align-items:center;gap:8px;margin-top:12px">
      <input id="auto_scan" type="checkbox" style="width:auto"> 定期扫描，每
      <input id="scan_interval" type="number" min="1" max="1440" value="10" style="width:70px"> 分钟
    </label>
  </div>
</div>
<script>
let jobId = null;
let savedSettings = {};
const $ = (id) => document.getElementById(id);
let groupChoices = [];
function selectedGroupIds() {
  return Array.from(document.querySelectorAll('.group-checkbox:checked')).map((item) => String(item.value));
}
function updateGroupTrigger() {
  const ids = selectedGroupIds();
  const names = ids.map((id) => {
    const group = groupChoices.find((item) => String(item.id) === id);
    return group ? group.name : id;
  });
  $('group_trigger').textContent = names.length ? names.join(' + ') : '请选择分组';
}
function formConfig() {
  const ids = selectedGroupIds();
  const first = groupChoices.find((item) => String(item.id) === (ids[0] || ''));
  return {
    site: $('site').value.trim(),
    admin_key: $('admin_key').value.trim(),
    admin_email: $('admin_email').value.trim(),
    admin_password: $('admin_password').value,
    group_id: ids[0] || '',
    group_ids: ids,
    group_name: first ? first.name : '',
    proxy: $('proxy').value.trim(),
    concurrency: Number($('concurrency').value || 1),
  };
}
async function saveSettings() {
  const payload = { ...formConfig(), accounts_text: $('accounts').value };
  const resp = await fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload)});
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || '保存配置失败');
  savedSettings = data.settings || {};
  return data.settings;
}
async function loadSettings() {
  try {
    const resp = await fetch('/api/settings');
    const data = await resp.json();
    savedSettings = data.settings || {};
    $('accounts').value = savedSettings.accounts_text || '';
    $('site').value = savedSettings.site || '';
    $('admin_email').value = savedSettings.admin_email || '';
    $('admin_key').placeholder = savedSettings.admin_key_set ? '已保存，留空沿用' : 'admin-...';
    $('admin_password').placeholder = savedSettings.admin_password_set ? '已保存，留空沿用' : '管理员密码';
    $('proxy').value = savedSettings.proxy || '';
    $('concurrency').value = savedSettings.concurrency || 1;
  } catch (err) {}
}
$('start').addEventListener('click', async () => {
  const payload = {
    ...formConfig(),
    accounts_text: $('accounts').value,
    update_existing: $('update_existing').checked,
    all_workspaces: $('all_workspaces').checked,
    skip_personal: $('skip_personal').checked,
  };
  if (!payload.accounts_text.trim()) { alert('请先粘贴账号'); return; }
  $('start').disabled = true;
  $('status').textContent = '正在提交…';
  try {
    const resp = await fetch('/api/jobs', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload)});
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || '提交失败');
    jobId = data.job_id;
    poll();
  } catch (err) {
    $('status').textContent = '错误: ' + err.message;
    $('start').disabled = false;
  }
});
async function poll() {
  if (!jobId) return;
  const resp = await fetch('/api/jobs/' + jobId);
  const data = await resp.json();
  $('status').textContent = data.status_text || data.status;
  const s = data.summary || {};
  $('summary').innerHTML = `<span class="pill">总计 ${s.total ?? 0}</span><span class="pill ok">成功 ${s.success ?? 0}</span><span class="pill bad">失败 ${s.failed ?? 0}</span>`;
  const rows = (data.items || []).map((item, i) => {
    const cls = item.status === 'failed' || item.status === 'import_failed' ? 'bad' : (item.status === 'skipped' ? 'skip' : 'ok');
    return `<tr><td>${i+1}</td><td>${escapeHtml(item.email)}</td><td class="${cls}">${escapeHtml(item.status_text || item.status)}</td><td>${escapeHtml(item.plan_type || '')}</td><td>${item.account_id || ''}</td><td>${escapeHtml(item.error || '')}</td></tr>`;
  }).join('');
  $('results').innerHTML = `<table><thead><tr><th>#</th><th>邮箱</th><th>状态</th><th>套餐</th><th>账号ID</th><th>错误</th></tr></thead><tbody>${rows}</tbody></table>`;
  if (data.status === 'running') setTimeout(poll, 1000);
  else {
    $('start').disabled = false;
    if (data.has_accounts_text && data.remaining_accounts_text !== undefined) {
      $('accounts').value = data.remaining_accounts_text;
    }
    loadVault();
  }
}
async function loadVault() {
  try {
    const resp = await fetch('/api/vault');
    const data = await resp.json();
    const rows = (data.items || []).map((item) => `<tr><td><input class="vault-check" type="checkbox" value="${escapeHtml(item.email)}" style="width:auto"></td><td>${escapeHtml(item.email)}</td><td>${escapeHtml(item.last_status || '')}</td><td>${escapeHtml(item.last_plan || '')}</td><td>${escapeHtml(item.last_login_at || '')}</td><td>${escapeHtml(item.last_workspace_name || '')}</td></tr>`).join('');
    $('vault').innerHTML = `<table><thead><tr><th></th><th>邮箱</th><th>上次状态</th><th>套餐</th><th>上次登录</th><th>空间</th></tr></thead><tbody>${rows}</tbody></table>`;
  } catch (err) { $('vault').textContent = '读取账号库失败: ' + err.message; }
}
async function loadGroups() {
  try {
    const resp = await fetch('/api/groups', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(formConfig())
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || '获取分组失败');
    groupChoices = Array.isArray(data.items) ? data.items : [];
    let wanted = Array.isArray(savedSettings.group_ids) ? savedSettings.group_ids.map(String) : [];
    if (!wanted.length && data.selected_ids) wanted = data.selected_ids.map(String);
    if (!wanted.length && data.selected_id) wanted = [String(data.selected_id)];
    wanted = wanted.slice(0, 2);
    $('group_options').innerHTML = groupChoices.map((item) => `<label class="multi-option"><input class="group-checkbox" type="checkbox" value="${item.id}" ${wanted.includes(String(item.id)) ? 'checked' : ''}><span>${escapeHtml(item.name)}${item.platform ? ' [' + escapeHtml(item.platform) + ']' : ''}</span></label>`).join('');
    updateGroupTrigger();
  } catch (err) { $('status').textContent = err.message; }
}
async function loadAccounts() {
  try {
    const resp = await fetch('/api/accounts', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(formConfig())
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || '获取账号列表失败');
    const rows = (data.items || []).map((item) => `<tr><td>${item.id}</td><td>${escapeHtml(item.email)}</td><td>${escapeHtml(item.name)}</td><td>${escapeHtml(item.status)}</td><td class="${item.is_401 ? 'bad' : 'ok'}">${item.is_401 ? '401' : ''}</td><td>${escapeHtml(item.error_message || '')}</td></tr>`).join('');
    $('accounts').innerHTML = `<table><thead><tr><th>ID</th><th>邮箱</th><th>名称</th><th>状态</th><th>401</th><th>错误</th></tr></thead><tbody>${rows}</tbody></table>`;
    $('scan_status').textContent = `401 扫描：当前 ${data['401'] || 0} 个 401 账号`;
  } catch (err) { $('accounts').textContent = '读取账号列表失败: ' + err.message; }
}
async function loadScanState() {
  try {
    const resp = await fetch('/api/scan401/schedule');
    const data = await resp.json();
    const state = data.state || {};
    $('auto_scan').checked = !!state.enabled;
    $('scan_interval').value = state.interval_minutes || 10;
    if (state.last_scan_at) $('scan_status').textContent = `401 扫描：上次 ${state.last_scan_at}，发现 ${state.last_count || 0} 个`;
  } catch (err) {}
}
async function updateScanSchedule() {
  await fetch('/api/scan401/schedule', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({enabled: $('auto_scan').checked, interval_minutes: Number($('scan_interval').value || 10)})
  });
}
$('load_groups').addEventListener('click', loadGroups);
$('refresh_accounts').addEventListener('click', loadAccounts);
$('group_trigger').addEventListener('click', (event) => {
  event.stopPropagation();
  $('group_panel').hidden = !$('group_panel').hidden;
});
$('group_panel').addEventListener('click', (event) => event.stopPropagation());
$('group_options').addEventListener('change', (event) => {
  if (!event.target.classList.contains('group-checkbox')) return;
  const checked = Array.from(document.querySelectorAll('.group-checkbox:checked'));
  if (checked.length > 2) {
    event.target.checked = false;
    alert('最多同时选择 2 个分组');
    return;
  }
  updateGroupTrigger();
});
document.addEventListener('click', () => { $('group_panel').hidden = true; });
$('save_settings').addEventListener('click', async () => {
  try { await saveSettings(); $('status').textContent = '配置已保存到服务器本地'; }
  catch (err) { $('status').textContent = '保存失败: ' + err.message; }
});
let draftTimer = null;
$('accounts').addEventListener('input', () => {
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => { saveSettings().catch(() => {}); }, 700);
});
$('auto_scan').addEventListener('change', updateScanSchedule);
$('scan_interval').addEventListener('change', updateScanSchedule);
$('scan401').addEventListener('click', async () => {
  $('scan_status').textContent = '401 扫描中…';
  try {
    await saveSettings();
    const resp = await fetch('/api/scan401', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...formConfig(), all_workspaces: $('all_workspaces').checked, skip_personal: $('skip_personal').checked, concurrency: 1})
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || '扫描失败');
    $('scan_status').textContent = `401 扫描：发现 ${data['401_count'] || 0} 个，提交 ${data.count || 0} 个${data.missing && data.missing.length ? '，账号库缺少 ' + data.missing.length + ' 个' : ''}`;
    if (data.job_id) { jobId = data.job_id; poll(); }
  } catch (err) { $('scan_status').textContent = '401 扫描失败: ' + err.message; }
});
$('relogin').addEventListener('click', async () => {
  const emails = Array.from(document.querySelectorAll('.vault-check:checked')).map((item) => item.value);
  if (!emails.length) { alert('请先勾选要重新登录的账号'); return; }
  $('relogin').disabled = true;
  $('status').textContent = '正在重新登录 ' + emails.length + ' 个账号…';
  try {
    const resp = await fetch('/api/vault/relogin', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        ...formConfig(),
        emails,
        update_existing: $('update_existing').checked,
        all_workspaces: $('all_workspaces').checked,
        skip_personal: $('skip_personal').checked,
        concurrency: Number($('concurrency').value || 1),
      }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || '提交失败');
    jobId = data.job_id;
    poll();
  } catch (err) {
    $('status').textContent = '错误: ' + err.message;
  } finally { $('relogin').disabled = false; }
});
async function initConsole() {
  await loadSettings();
  await loadGroups();
  await loadAccounts();
  loadVault();
  loadScanState();
}
initConsole();
function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
}
</script>
</body>
</html>
"""


def _group_id_string(payload: dict, cfg: dict) -> str:
    raw = payload.get("group_ids")
    if isinstance(raw, list):
        values = [str(item).strip() for item in raw if str(item).strip()]
        if values:
            return ",".join(values)
    if payload.get("group_id") not in (None, ""):
        return str(payload.get("group_id"))
    cfg_ids = cfg.get("group_ids")
    if isinstance(cfg_ids, list) and cfg_ids:
        return ",".join(str(item) for item in cfg_ids)
    return str(cfg.get("group_id") or "")


def _build_args(payload: dict, base_args, cfg: dict) -> SimpleNamespace:
    return SimpleNamespace(
        site=payload.get("site") or cfg.get("site", "") or base_args.site,
        admin_key=payload.get("admin_key") or cfg.get("admin_key", "") or base_args.admin_key,
        admin_email=payload.get("admin_email") or cfg.get("admin_email", ""),
        admin_password=payload.get("admin_password") or cfg.get("admin_password", ""),
        group_id=_group_id_string(payload, cfg),
        group_name=payload.get("group_name") or cfg.get("group_name", ""),
        proxy=payload.get("proxy") if payload.get("proxy") is not None else cfg.get("proxy", ""),
        proxy_file="",
        concurrency=int(payload.get("concurrency") or cfg.get("concurrency", 2)),
        delay=float(cfg.get("delay", 1.0)),
        timeout=420,
        retries=int(cfg.get("retries", 0)),
        priority=int(cfg.get("priority", 1)),
        rate_multiplier=cfg.get("rate_multiplier"),
        account_concurrency=int(cfg.get("account_concurrency", 10)),
        name_template="",
        json_out="",
        report_out="",
        no_import=False,
        skip_existing=True,
        update_existing=bool(payload.get("update_existing") or cfg.get("update_existing", False)),
        all_workspaces=bool(payload.get("all_workspaces") or cfg.get("all_workspaces", False)),
        skip_personal=bool(payload.get("skip_personal") or cfg.get("skip_personal", False)),
        only_existing=bool(payload.get("only_existing") or cfg.get("only_existing", False)),
        vault_path=cfg.get("vault_path") or core.default_vault_path(),
        no_vault=False,
        dry_run=False,
        verbose=False,
    )


def _admin_from_cfg(cfg: dict) -> core.Sub2APIAdmin:
    return core.Sub2APIAdmin(
        cfg.get("site", ""),
        cfg.get("admin_key", ""),
        cfg.get("admin_email", ""),
        cfg.get("admin_password", ""),
    )


def _admin_from_values(payload: dict, cfg: dict) -> core.Sub2APIAdmin:
    return core.Sub2APIAdmin(
        payload.get("site") or cfg.get("site", ""),
        payload.get("admin_key") or cfg.get("admin_key", ""),
        payload.get("admin_email") or cfg.get("admin_email", ""),
        payload.get("admin_password") or cfg.get("admin_password", ""),
    )


def _persist_settings(cfg: dict, payload: dict) -> None:
    keys = ("site", "admin_key", "admin_email", "admin_password", "group_id", "group_ids", "group_name", "proxy", "concurrency")
    updates = {}
    for key in keys:
        if key not in payload:
            continue
        value = payload[key]
        if key in ("group_id", "group_ids", "group_name") and value in ("", [], None):
            continue
        updates[key] = value
    if updates:
        settings_store.save(cfg, updates)


def _vault_path(cfg: dict) -> str:
    return cfg.get("vault_path") or core.default_vault_path()


def _create_job(accounts: list[core.AccountLine], payload: dict, base_args, cfg: dict) -> str:
    _persist_settings(cfg, payload)
    has_accounts_text = "accounts_text" in payload
    if has_accounts_text:
        settings_store.save_draft(cfg, payload.get("accounts_text", ""))
    job_id = uuid.uuid4().hex
    args = _build_args(payload, base_args, cfg)
    job = {
        "id": job_id,
        "status": "running",
        "status_text": f"正在处理 {len(accounts)} 个账号…",
        "created_at": time.time(),
        "items": [],
        "has_accounts_text": has_accounts_text,
        "summary": {"total": len(accounts), "success": 0, "failed": 0},
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
    thread = threading.Thread(target=_run_job, args=(job_id, accounts, args, cfg), daemon=True)
    job["thread"] = thread
    thread.start()
    return job_id


def _scan_plan(cfg: dict, limit: int = 0, payload: dict | None = None) -> dict:
    admin = _admin_from_values(payload or {}, cfg)
    return core.build_401_relogin_plan(admin, _vault_path(cfg), limit)


def _scan_loop(server):
    while True:
        time.sleep(5)
        with SCAN_LOCK:
            enabled = bool(SCAN_STATE["enabled"])
            interval = max(1, int(SCAN_STATE["interval_minutes"] or 10))
            last_job_id = str(SCAN_STATE.get("last_job_id") or "")
        if not enabled:
            continue
        if last_job_id:
            with JOBS_LOCK:
                job = JOBS.get(last_job_id)
                if job and job.get("status") == "running":
                    continue
        try:
            plan = _scan_plan(server.cfg)
            with SCAN_LOCK:
                SCAN_STATE["last_scan_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                SCAN_STATE["last_count"] = plan.get("401_count", 0)
            if plan.get("accounts"):
                payload = {
                    "update_existing": True,
                    "only_existing": True,
                    "all_workspaces": bool(server.cfg.get("all_workspaces", False)),
                    "skip_personal": bool(server.cfg.get("skip_personal", False)),
                    "concurrency": 1,
                }
                job_id = _create_job(plan["accounts"], payload, server.base_args, server.cfg)
                with SCAN_LOCK:
                    SCAN_STATE["last_job_id"] = job_id
                    SCAN_STATE["last_error"] = ""
        except Exception as exc:  # noqa: BLE001
            with SCAN_LOCK:
                SCAN_STATE["last_error"] = str(exc)
        # simple fixed interval sleep; next loop re-checks enabled
        time.sleep(interval * 60)


def _run_job(job_id: str, accounts: list[core.AccountLine], args: SimpleNamespace, cfg: dict):
    job = JOBS[job_id]
    try:
        results = core.run_batch(args, cfg, accounts)
        items = []
        for result in results:
            status_text = {
                "success": "登录成功",
                "imported": "已入库",
                "updated": "已更新原账号",
                "skipped": "已存在跳过",
                "failed": "登录失败",
                "import_failed": "入库失败",
                "pending": "未处理",
            }.get(result.status, result.status)
            items.append(
                {
                    "email": result.email,
                    "status": result.status,
                    "status_text": status_text,
                    "account_id": result.account_id,
                    "plan_type": result.plan_type,
                    "error": result.error,
                    "duration_seconds": round(result.duration, 2),
                }
            )
        remaining_text = ""
        if job.get("has_accounts_text"):
            bad_emails = {
                str(item["email"]).lower()
                for item in items
                if item["status"] in ("failed", "import_failed")
            }
            remaining_text = "\n".join(
                account.raw for account in accounts
                if account.email.lower() in bad_emails and account.raw
            )
            settings_store.save_draft(cfg, remaining_text)
        with JOBS_LOCK:
            job["status"] = "done"
            job["status_text"] = "任务完成"
            job["items"] = items
            if job.get("has_accounts_text"):
                job["remaining_accounts_text"] = remaining_text
            job["summary"] = {
                "total": len(items),
                "success": sum(1 for x in items if x["status"] in ("success", "imported", "updated", "skipped")),
                "failed": sum(1 for x in items if x["status"] in ("failed", "import_failed")),
            }
    except Exception as exc:  # noqa: BLE001
        with JOBS_LOCK:
            job["status"] = "error"
            job["status_text"] = f"任务出错：{exc}"
            job["error"] = str(exc)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: bytes, content_type: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict):
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def _start_job(self, accounts: list[core.AccountLine], payload: dict) -> str:
        return _create_job(accounts, payload, self.server.base_args, self.server.cfg)  # type: ignore[attr-defined]

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/settings":
            settings = settings_store.safe_view(self.server.cfg)  # type: ignore[attr-defined]
            settings["accounts_text"] = settings_store.load_draft(self.server.cfg)  # type: ignore[attr-defined]
            self._json(200, {"settings": settings})
            return
        if path == "/api/vault":
            records = account_vault.list_accounts(_vault_path(self.server.cfg))  # type: ignore[attr-defined]
            items = [
                {
                    "email": record.get("email", ""),
                    "last_status": record.get("last_status", ""),
                    "last_plan": record.get("last_plan", ""),
                    "last_error": record.get("last_error", ""),
                    "last_login_at": record.get("last_attempt_at") or record.get("last_login_at") or "",
                    "last_workspace_name": record.get("last_workspace_name", ""),
                }
                for record in records
            ]
            self._json(200, {"items": items})
            return
        if path == "/api/groups":
            try:
                groups = _admin_from_cfg(self.server.cfg).list_groups()  # type: ignore[attr-defined]
                selected_id = None
                selected_name = str(self.server.cfg.get("group_name") or "").strip().lower()  # type: ignore[attr-defined]
                for group in groups:
                    if selected_name and str(group.get("name") or "").strip().lower() == selected_name:
                        selected_id = group.get("id")
                        break
                if selected_id is None:
                    for group in groups:
                        if str(group.get("name") or "").strip().lower() == "gpt-free":
                            selected_id = group.get("id")
                            break
                if selected_id is None and groups:
                    openai_groups = [g for g in groups if str(g.get("platform") or "").lower() == "openai"]
                    selected_id = (openai_groups or groups)[0].get("id")
                self._json(200, {"items": [
                    {"id": group.get("id"), "name": group.get("name", ""), "platform": group.get("platform", "")}
                    for group in groups
                ], "selected_id": selected_id})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return
        if path == "/api/scan401/schedule":
            with SCAN_LOCK:
                self._json(200, {"state": dict(SCAN_STATE)})
            return
        if path == "/api/accounts":
            try:
                accounts = _admin_from_cfg(self.server.cfg).list_accounts()  # type: ignore[attr-defined]
                items = [
                    {
                        "id": account.get("id"),
                        "name": account.get("name", ""),
                        "email": core.account_email(account),
                        "status": account.get("status", ""),
                        "error_message": account.get("error_message", ""),
                        "plan_type": (account.get("credentials") or {}).get("plan_type", ""),
                        "is_401": core.is_401_account(account),
                    }
                    for account in accounts
                ]
                self._json(200, {"items": items, "total": len(items), "401": sum(1 for item in items if item["is_401"])})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return
        if path.startswith("/api/jobs/"):
            job_id = path.rsplit("/", 1)[-1]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                if not job:
                    self._json(404, {"error": "job not found"})
                    return
                data = {key: value for key, value in job.items() if key != "thread"}
            self._json(200, data)
            return
        self._json(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0") or 0)
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception:
            self._json(400, {"error": "invalid json"})
            return

        if path == "/api/settings":
            setting_payload = {key: value for key, value in payload.items() if key != "accounts_text"}
            settings_store.save(self.server.cfg, setting_payload)  # type: ignore[attr-defined]
            if "accounts_text" in payload:
                settings_store.save_draft(self.server.cfg, payload.get("accounts_text", ""))  # type: ignore[attr-defined]
            settings = settings_store.safe_view(self.server.cfg)  # type: ignore[attr-defined]
            settings["accounts_text"] = settings_store.load_draft(self.server.cfg)  # type: ignore[attr-defined]
            self._json(200, {"settings": settings})
            return

        if path == "/api/groups":
            try:
                _persist_settings(self.server.cfg, payload)  # type: ignore[attr-defined]
                groups = _admin_from_values(payload, self.server.cfg).list_groups()  # type: ignore[attr-defined]
                raw_selected = payload.get("group_ids")
                if not isinstance(raw_selected, list) or not raw_selected:
                    raw_selected = self.server.cfg.get("group_ids") or []  # type: ignore[attr-defined]
                selected_ids = []
                for value in raw_selected:
                    try:
                        selected_ids.append(int(value))
                    except (TypeError, ValueError):
                        continue
                selected_name = str(self.server.cfg.get("group_name") or "").strip().lower()  # type: ignore[attr-defined]
                if not selected_ids and selected_name:
                    for group in groups:
                        if str(group.get("name") or "").strip().lower() == selected_name:
                            selected_ids = [group.get("id")]
                            break
                if not selected_ids:
                    for group in groups:
                        if str(group.get("name") or "").strip().lower() == "gpt-free":
                            selected_ids = [group.get("id")]
                            break
                if not selected_ids and groups:
                    selected_ids = [groups[0].get("id")]
                self._json(200, {"items": [
                    {"id": group.get("id"), "name": group.get("name", ""), "platform": group.get("platform", "")}
                    for group in groups
                ], "selected_id": selected_ids[0] if selected_ids else None, "selected_ids": selected_ids})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return

        if path == "/api/accounts":
            try:
                _persist_settings(self.server.cfg, payload)  # type: ignore[attr-defined]
                accounts = _admin_from_values(payload, self.server.cfg).list_accounts()  # type: ignore[attr-defined]
                items = [
                    {
                        "id": account.get("id"),
                        "name": account.get("name", ""),
                        "email": core.account_email(account),
                        "status": account.get("status", ""),
                        "error_message": account.get("error_message", ""),
                        "plan_type": (account.get("credentials") or {}).get("plan_type", ""),
                        "is_401": core.is_401_account(account),
                    }
                    for account in accounts
                ]
                self._json(200, {"items": items, "total": len(items), "401": sum(1 for item in items if item["is_401"])})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return

        if path == "/api/scan401":
            try:
                plan = _scan_plan(self.server.cfg, int(payload.get("limit") or 0), payload)  # type: ignore[attr-defined]
                if not plan.get("accounts"):
                    self._json(200, {"job_id": "", "count": 0, "401_count": plan.get("401_count", 0), "missing": plan.get("missing", [])})
                    return
                scan_payload = dict(payload)
                scan_payload.update({"update_existing": True, "only_existing": True})
                job_id = _create_job(plan["accounts"], scan_payload, self.server.base_args, self.server.cfg)  # type: ignore[attr-defined]
                self._json(200, {"job_id": job_id, "count": len(plan["accounts"]), "401_count": plan.get("401_count", 0), "missing": plan.get("missing", [])})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return

        if path == "/api/scan401/schedule":
            with SCAN_LOCK:
                SCAN_STATE["enabled"] = bool(payload.get("enabled"))
                SCAN_STATE["interval_minutes"] = max(1, int(payload.get("interval_minutes") or 10))
            self._json(200, {"state": dict(SCAN_STATE)})
            return

        if path == "/api/vault/relogin":
            emails = {str(item).strip().lower() for item in (payload.get("emails") or []) if str(item).strip()}
            records = account_vault.load(self.server.cfg.get("vault_path") or core.default_vault_path())  # type: ignore[attr-defined]
            accounts = []
            for email in emails:
                record = records.get(email)
                if record and record.get("password") and (record.get("totp_secret") or record.get("totp_code")):
                    accounts.append(core.account_from_record(record))
            if not accounts:
                self._json(400, {"error": "选中账号在账号库中没有可用凭据"})
                return
            job_id = self._start_job(accounts, payload)
            self._json(200, {"job_id": job_id, "count": len(accounts)})
            return

        if path != "/api/jobs":
            self._json(404, {"error": "not found"})
            return
        accounts = []
        errors = []
        seen = set()
        for index, line in enumerate(str(payload.get("accounts_text") or "").splitlines(), start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                account = core.parse_account_line(line, index)
            except ValueError as exc:
                errors.append(f"第 {index} 行：{exc}")
                continue
            if account.email in seen:
                errors.append(f"第 {index} 行：重复邮箱 {account.email}")
                continue
            seen.add(account.email)
            accounts.append(account)
        if not accounts:
            self._json(400, {"error": "没有有效账号：" + "；".join(errors[:3])})
            return
        job_id = self._start_job(accounts, payload)
        self._json(200, {"job_id": job_id, "count": len(accounts), "warnings": errors})


def serve(args, cfg: dict) -> int:
    port = int(args.port or cfg.get("web_port", 8899))
    host = os.environ.get("POOLPILOT_WEB_HOST") or str(cfg.get("web_host", "127.0.0.1"))
    cfg.update(settings_store.load(cfg))
    server = ThreadingHTTPServer((host, port), Handler)
    server.base_args = args  # type: ignore[attr-defined]
    server.cfg = cfg  # type: ignore[attr-defined]
    threading.Thread(target=_scan_loop, args=(server,), daemon=True).start()
    print(f"poolpilot 控制台: http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
