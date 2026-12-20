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

import apikey_vault
import poolpilot as core
import vault as account_vault
import web_settings as settings_store

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
BALANCE_JOBS: dict[str, dict] = {}
BALANCE_JOBS_LOCK = threading.Lock()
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
  :root, :root[data-theme="dark"] {
    color-scheme: dark;
    --bg:#070b16; --sidebar:#0a1020; --sidebar-line:#18223a;
    --card:#0f172b; --field:#0a1324; --field-hover:#0d172c; --panel:#0c1526;
    --line:#1d2a47; --line-soft:#16203a;
    --text:#e9eefb; --muted:#8a9ab9; --faint:#5a6a8a;
    --accent:#4f8cff; --accent2:#7b61ff; --accent-soft:rgba(79,140,255,.16);
    --ok:#36d399; --bad:#ff6b6b; --warn:#f6c453;
    --shadow:0 16px 40px rgba(0,0,0,.38);
  }
  :root[data-theme="light"] {
    color-scheme: light;
    --bg:#f2f5fb; --sidebar:#ffffff; --sidebar-line:#e4e9f3;
    --card:#ffffff; --field:#f5f8fd; --field-hover:#eef3fb; --panel:#f7f9fd;
    --line:#e1e7f2; --line-soft:#eef2f9;
    --text:#131a2c; --muted:#5b6883; --faint:#95a1b8;
    --accent:#3b76f6; --accent2:#6d4ff0; --accent-soft:rgba(59,118,246,.13);
    --ok:#0d9b60; --bad:#dd4a4a; --warn:#a86f16;
    --shadow:0 12px 30px rgba(20,35,70,.08);
  }
  * { box-sizing: border-box; }
  html, body { min-height: 100%; }
  body {
    margin:0; font-size:14px; line-height:1.5; color:var(--text);
    font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    background-image: radial-gradient(1100px 520px at 60% -10%, var(--accent-soft), transparent 70%);
    background-attachment: fixed;
    transition: background-color .25s ease, color .25s ease;
  }
  [hidden] { display:none !important; }
  button { font:inherit; cursor:pointer; }
  code { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size:12px; background:var(--field); border:1px solid var(--line-soft); padding:1px 5px; border-radius:5px; }

  /* ---------- shell ---------- */
  .shell { display:grid; grid-template-columns: 236px minmax(0,1fr); min-height:100vh; }
  .sidebar {
    position:sticky; top:0; height:100vh; display:flex; flex-direction:column; gap:16px;
    padding:20px 14px 16px; background:var(--sidebar); border-right:1px solid var(--sidebar-line);
    transition: background-color .25s ease, border-color .25s ease;
  }
  .brand { display:flex; align-items:center; gap:11px; padding:2px 6px; }
  .logo {
    width:38px; height:38px; border-radius:11px; display:grid; place-items:center; flex:none;
    background:linear-gradient(135deg, var(--accent), var(--accent2));
    color:#fff; font-weight:800; font-size:18px; box-shadow:0 6px 16px rgba(79,140,255,.32);
  }
  .brand h1 { font-size:16px; line-height:1.2; margin:0; font-weight:700; letter-spacing:.2px; }
  .brand span { font-size:11.5px; color:var(--muted); }

  .nav { display:flex; flex-direction:column; gap:4px; flex:1; }
  .nav-item {
    display:flex; align-items:center; gap:10px; width:100%; padding:10px 11px;
    border:0; border-radius:10px; background:transparent; color:var(--muted);
    font-weight:600; font-size:13.5px; text-align:left;
    transition: background .16s ease, color .16s ease;
  }
  .nav-item:hover { background:var(--panel); color:var(--text); }
  .nav-item.active {
    background:linear-gradient(135deg, var(--accent), var(--accent2));
    color:#fff; box-shadow:0 6px 16px rgba(79,140,255,.28);
  }
  .nav-ico {
    width:22px; height:22px; border-radius:7px; display:grid; place-items:center; flex:none;
    background:var(--field); border:1px solid var(--line);
    font-size:8.5px; font-weight:800; letter-spacing:.2px; color:var(--muted);
  }
  .nav-ico svg { width:13px; height:13px; }
  .nav-item.active .nav-ico { background:rgba(255,255,255,.2); border-color:rgba(255,255,255,.26); color:#fff; }
  .nav-text { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }

  .sidebar-foot { display:flex; align-items:center; gap:8px; }
  .site-chip {
    flex:1; min-width:0; font-size:11.5px; color:var(--muted); background:var(--field);
    border:1px solid var(--line); border-radius:9px; padding:8px 10px;
    white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
  }

  /* ---------- main ---------- */
  .main { min-width:0; padding:26px 30px 64px; }
  .main-inner { max-width:1160px; margin:0 auto; }
  .page-head { margin-bottom:18px; }
  .page-head h2 { margin:0 0 4px; font-size:20px; font-weight:700; letter-spacing:.2px; }
  .page-head p { margin:0; color:var(--muted); font-size:13px; }

  .panel > * + * { margin-top:16px; }
  .grid { display:grid; grid-template-columns:minmax(0,1.12fr) minmax(0,.88fr); gap:16px; align-items:start; }
  .grid.even { grid-template-columns:minmax(0,1fr) minmax(0,1fr); }
  @media (max-width:1050px) { .grid, .grid.even { grid-template-columns:1fr; } }
  .stack { display:grid; grid-template-columns:1fr 1fr; gap:16px; align-items:start; }
  @media (max-width:1050px) { .stack { grid-template-columns:1fr; } }

  /* ---------- cards ---------- */
  .card {
    background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px;
    box-shadow:var(--shadow); transition: background-color .25s ease, border-color .25s ease;
  }
  .card-title { display:flex; align-items:center; justify-content:space-between; gap:12px; font-size:13.5px; font-weight:700; margin:0 0 14px; }
  .card-title .count { color:var(--muted); font-weight:500; font-size:12px; }
  .section-label { display:flex; align-items:center; gap:8px; font-size:11px; font-weight:700; letter-spacing:.9px; text-transform:uppercase; color:var(--faint); margin:0 0 12px; }
  .section-label::after { content:""; flex:1; height:1px; background:var(--line-soft); }

  /* ---------- form ---------- */
  label { display:block; font-size:12px; color:var(--muted); margin:14px 0 6px; font-weight:500; }
  label:first-child { margin-top:0; }
  input, textarea, select {
    width:100%; background:var(--field); color:var(--text);
    border:1px solid var(--line); border-radius:10px; padding:10px 12px; font:inherit; font-size:13.5px;
    transition: border-color .15s ease, box-shadow .15s ease, background-color .15s ease;
  }
  input:hover, textarea:hover, select:hover { border-color:var(--faint); }
  input:focus, textarea:focus, select:focus { outline:0; border-color:var(--accent); box-shadow:0 0 0 3px var(--accent-soft); background:var(--field-hover); }
  input::placeholder, textarea::placeholder { color:var(--faint); }
  textarea { min-height:180px; resize:vertical; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size:13px; line-height:1.6; }
  textarea.tall { min-height: clamp(260px, 46vh, 520px); }
  textarea.short { min-height:100px; }
  .row { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
  @media (max-width:560px) { .row { grid-template-columns:1fr; } }
  .readonly-pill {
    display:flex; align-items:center; height:41px; padding:0 12px;
    background:var(--panel); border:1px solid var(--line-soft); border-radius:10px;
    color:var(--muted); font-size:13px;
  }

  /* ---------- buttons ---------- */
  .btn {
    display:inline-flex; align-items:center; justify-content:center; gap:7px;
    width:100%; margin-top:16px; padding:11px 16px; border:0; border-radius:10px;
    background:linear-gradient(135deg, var(--accent), var(--accent2));
    color:#fff; font-weight:700; font-size:14px;
    transition: filter .15s ease, transform .05s ease, opacity .15s ease, border-color .15s ease, color .15s ease;
  }
  .btn:hover:not(:disabled) { filter:brightness(1.08); }
  .btn:active:not(:disabled) { transform:translateY(1px); }
  .btn:disabled { opacity:.5; cursor:not-allowed; }
  .btn.ghost { background:var(--field); color:var(--text); border:1px solid var(--line); font-weight:600; }
  .btn.ghost:hover:not(:disabled) { border-color:var(--accent); color:var(--accent); filter:none; }
  .btn.ok { background:linear-gradient(135deg,#2d7d5f,#36b37e); }
  .btn.danger { background:linear-gradient(135deg,#b23b4a,#e05a5a); }
  .btn-sm { width:auto; margin:0; padding:7px 12px; font-size:12.5px; border-radius:9px; }
  .btn-row { display:flex; gap:10px; margin-top:12px; flex-wrap:wrap; }
  .btn-row .btn { margin-top:0; flex:1; min-width:120px; }
  .icon-btn {
    width:36px; height:36px; display:grid; place-items:center; padding:0; flex:none;
    background:var(--field); border:1px solid var(--line); border-radius:10px;
    color:var(--muted); font-size:15px; transition:color .15s, border-color .15s;
  }
  .icon-btn:hover { color:var(--text); border-color:var(--accent); }

  /* ---------- group dropdown ---------- */
  .dd-wrap { display:flex; gap:8px; align-items:center; }
  .dd { position:relative; flex:1; min-width:0; }
  .dd-trigger {
    display:flex; align-items:center; justify-content:space-between; gap:8px;
    width:100%; padding:10px 12px; border-radius:10px;
    background:var(--field); border:1px solid var(--line); color:var(--text);
    font-size:13.5px; font-weight:500; text-align:left;
    transition:border-color .15s ease;
  }
  .dd-trigger:hover { border-color:var(--accent); }
  .dd-label { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .dd-label.placeholder { color:var(--faint); }
  .dd-caret {
    width:6px; height:6px; flex:none;
    border-right:1.6px solid var(--muted); border-bottom:1.6px solid var(--muted);
    transform:rotate(45deg) translateY(-2px); transition:transform .15s ease;
  }
  .dd-trigger[aria-expanded="true"] .dd-caret { transform:rotate(-135deg) translateY(-2px); }
  .dd-panel {
    position:absolute; z-index:30; left:0; right:0; top:calc(100% + 6px);
    background:var(--card); border:1px solid var(--line); border-radius:11px;
    box-shadow:var(--shadow); padding:6px;
  }
  .dd-search { margin:0 0 4px; padding:8px 10px; font-size:12.5px; }
  .dd-options { max-height:230px; overflow:auto; }
  .dd-option { display:flex; align-items:center; gap:9px; padding:8px 9px; border-radius:8px; font-size:13px; color:var(--text); cursor:pointer; }
  .dd-option:hover { background:var(--panel); }
  .dd-option input { width:auto; accent-color:var(--accent); margin:0; }
  .dd-name { flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .dd-tag { font-size:10.5px; color:var(--muted); background:var(--field); border:1px solid var(--line-soft); padding:1px 6px; border-radius:6px; flex:none; }
  .dd-empty { color:var(--faint); font-size:12.5px; padding:10px; text-align:center; }
  .multi-hint { color:var(--faint); font-size:11px; margin-top:6px; }

  /* ---------- checkbox rows ---------- */
  .check { display:flex; align-items:center; gap:9px; margin:10px 0 0; font-size:13px; color:var(--text); cursor:pointer; font-weight:500; }
  .check input { width:auto; accent-color:var(--accent); margin:0; }
  .check span { color:var(--text); }

  /* ---------- misc ---------- */
  .hint { color:var(--muted); font-size:12px; margin-top:10px; line-height:1.65; }
  .status { font-size:13px; color:var(--muted); margin:0 0 12px; }
  .summary { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:14px; }
  .pill { padding:5px 11px; border-radius:999px; background:var(--field); border:1px solid var(--line); font-size:12px; font-weight:600; }
  .pill.ok { color:var(--ok); border-color:color-mix(in srgb, var(--ok) 40%, var(--line)); }
  .pill.bad { color:var(--bad); border-color:color-mix(in srgb, var(--bad) 40%, var(--line)); }
  .ok { color:var(--ok); }
  .bad { color:var(--bad); }
  .skip { color:var(--warn); }
  .table-wrap { overflow-x:auto; }
  table { width:100%; border-collapse:collapse; font-size:12.5px; }
  th, td { text-align:left; padding:9px 10px; border-bottom:1px solid var(--line-soft); vertical-align:top; }
  th { color:var(--faint); font-weight:600; font-size:11px; letter-spacing:.5px; text-transform:uppercase; white-space:nowrap; }
  tbody tr:last-child td { border-bottom:0; }
  tbody tr:hover td { background:var(--panel); }
  .empty { color:var(--faint); font-size:13px; padding:18px; text-align:center; border:1px dashed var(--line); border-radius:11px; }
  .scroll-y { max-height:330px; overflow:auto; }
  .scroll-y.tall-scroll { max-height:560px; }
  .key-out { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:10px; }
  .key-out .card-title { margin:0; }
  .field-inline { display:flex; gap:12px; align-items:center; flex-wrap:wrap; }
  .field-inline .btn { width:auto; margin-top:0; padding:10px 18px; }
  .field-inline .check { margin:0; }
  .field-inline .num { width:78px; }
  .field-inline .unit { color:var(--muted); font-size:13px; }

  /* ---------- responsive ---------- */
  @media (max-width:900px) {
    .shell { display:block; }
    .sidebar {
      position:sticky; top:0; z-index:40; height:auto; flex-direction:row; align-items:center;
      gap:10px; padding:10px 12px; border-right:0; border-bottom:1px solid var(--sidebar-line);
    }
    .brand { padding:0; }
    .brand > div:not(.logo) { display:none; }
    .nav { flex-direction:row; overflow-x:auto; gap:6px; margin:0; flex:1; scrollbar-width:none; }
    .nav::-webkit-scrollbar { display:none; }
    .nav-item { width:auto; padding:8px 11px; white-space:nowrap; font-size:13px; }
    .sidebar-foot { flex:none; }
    .site-chip { display:none; }
    .main { padding:18px 14px 56px; }
  }
</style>
</head>
<body>
<div class="shell">
  <aside class="sidebar">
    <div class="brand">
      <div class="logo">P</div>
      <div class="brand-text">
        <h1>PoolPilot</h1>
        <span>号池控制台</span>
      </div>
    </div>
    <nav class="nav" role="tablist" aria-label="功能导航">
      <button class="nav-item active" data-tab="basic" type="button" role="tab" aria-selected="true">
        <span class="nav-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M4 7h9M18 7h2M4 17h2M11 17h9"/><circle cx="15.5" cy="7" r="2.2"/><circle cx="8.5" cy="17" r="2.2"/></svg></span>
        <span class="nav-text">基础设置</span>
      </button>
      <button class="nav-item" data-tab="gpt" type="button" role="tab" aria-selected="false">
        <span class="nav-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.4"/><path d="M5 20c1.2-3.3 3.9-4.9 7-4.9s5.8 1.6 7 4.9"/></svg></span>
        <span class="nav-text">GPT 账号登录</span>
      </button>
      <button class="nav-item" data-tab="hf" type="button" role="tab" aria-selected="false">
        <span class="nav-ico">HF</span>
        <span class="nav-text">HF 密钥导入</span>
      </button>
      <button class="nav-item" data-tab="boh" type="button" role="tab" aria-selected="false">
        <span class="nav-ico">BOH</span>
        <span class="nav-text">BOH 密钥导入</span>
      </button>
      <button class="nav-item" data-tab="cql" type="button" role="tab" aria-selected="false">
        <span class="nav-ico">CQL</span>
        <span class="nav-text">CQL 密钥导入</span>
      </button>
      <button class="nav-item" data-tab="freepi" type="button" role="tab" aria-selected="false">
        <span class="nav-ico">FP</span>
        <span class="nav-text">Freepi 密钥导入</span>
      </button>
      <button class="nav-item" data-tab="orcarouter" type="button" role="tab" aria-selected="false">
        <span class="nav-ico">OR</span>
        <span class="nav-text">OrcaRouter 密钥导入</span>
      </button>
    </nav>
    <div class="sidebar-foot">
      <div class="site-chip" id="site_indicator">未配置站点</div>
      <button id="theme_toggle" class="icon-btn" type="button" title="切换浅色 / 深色">☀</button>
    </div>
  </aside>

  <main class="main">
    <div class="main-inner">

      <!-- ============ 基础设置 ============ -->
      <section id="panel-basic" class="panel">
        <header class="page-head">
          <h2>基础设置</h2>
          <p>配置 sub2api 站点地址与管理员凭据，下面的导入功能共用这套连接。</p>
        </header>
        <div class="grid even">
          <div class="card">
            <div class="card-title">sub2api 连接</div>
            <label for="site">站点地址</label>
            <input id="site" placeholder="http://127.0.0.1:8080" autocomplete="off">
            <label for="admin_key">管理员 API Key（x-api-key，可留空）</label>
            <input id="admin_key" type="password" autocomplete="new-password" placeholder="admin-...">
            <div class="row">
              <div><label for="admin_email">管理员邮箱（无 API Key 时使用）</label><input id="admin_email" autocomplete="off" placeholder="admin@example.com"></div>
              <div><label for="admin_password">管理员密码</label><input id="admin_password" type="password" autocomplete="new-password" placeholder="留空沿用已保存密码"></div>
            </div>
            <div class="hint">管理员 API Key 与邮箱/密码二选一即可；密码保存后不会回显到页面。</div>
          </div>
          <div class="card">
            <div class="card-title">网络与默认值</div>
            <label for="proxy">全局代理（可选）</label>
            <input id="proxy" placeholder="http://user:pass@host:port">
            <div class="row">
              <div><label for="concurrency">默认并发</label><input id="concurrency" type="number" min="1" max="10" value="2"></div>
            </div>
            <div class="hint">并发用于账号登录与 401 重登；代理会用于 OpenAI 登录和密钥余额查询。</div>
            <button id="save_settings" type="button" class="btn ok">保存配置到本地</button>
            <div class="hint" id="save_status">配置会保存到服务器本地 <code>data/web-settings.json</code>，下次打开自动恢复。</div>
          </div>
        </div>
      </section>

      <!-- ============ GPT 账号登录 ============ -->
      <section id="panel-gpt" class="panel" hidden>
        <header class="page-head">
          <h2>GPT 账号登录</h2>
          <p>每行一个账号，自动换取 OpenAI OAuth token 并写入 sub2api 号池。</p>
        </header>
        <div class="grid">
          <div class="card">
            <div class="card-title">账号列表 <span class="count">每行：邮箱----密码----2FA密钥[----代理]</span></div>
            <textarea id="accounts" class="tall" spellcheck="false" autocomplete="off" placeholder="user@example.com----password----JBSWY3DPEHPK3PXP"></textarea>
            <div class="hint">2FA 填长期密钥（base32），不是 6 位动态码；密码含连续 4 个短横线时请用 <code>|</code> 分隔。内容会持久化到服务器本地，导入成功的行自动移除，失败的行保留以便重试。</div>
          </div>
          <div class="card">
            <div class="section-label">导入设置</div>
            <label>导入分组</label>
            <div class="dd-wrap">
              <div class="dd">
                <button id="group_trigger" type="button" class="dd-trigger" aria-expanded="false"><span class="dd-label placeholder">请选择分组</span><span class="dd-caret"></span></button>
                <div id="group_panel" class="dd-panel" hidden>
                  <input id="group_search" class="dd-search" placeholder="筛选分组…" autocomplete="off">
                  <div id="group_options" class="dd-options"></div>
                </div>
              </div>
              <button id="load_groups" type="button" class="btn ghost btn-sm">获取分组</button>
            </div>
            <div class="multi-hint">下拉多选，最多同时选择 2 个分组；留空使用站点默认分组。</div>
            <label for="model_mapping">模型映射（可选，每行一条：请求模型=上游模型）</label>
            <textarea id="model_mapping" class="short" spellcheck="false" autocomplete="off" placeholder="gpt-5.5=gpt-5.1-codex&#10;gpt-5.5-codex=gpt-5.1-codex"></textarea>
            <div class="hint">写入导入账号的 <code>credentials.model_mapping</code>：左边是客户端请求的模型名，右边是实际发往上游的模型名。</div>
            <label class="check"><input id="update_existing" type="checkbox"> <span>已存在同邮箱时更新原账号</span></label>
            <label class="check"><input id="all_workspaces" type="checkbox"> <span>Team 账号导入所有空间</span></label>
            <label class="check"><input id="skip_personal" type="checkbox"> <span>只导入空间账号（跳过个人空间）</span></label>
            <button id="start" class="btn">开始导入</button>
          </div>
        </div>
        <div class="card">
          <div class="card-title">导入结果 <span class="count" id="status">等待任务…</span></div>
          <div class="summary" id="summary"></div>
          <div id="results" class="table-wrap"><div class="empty">尚未运行导入任务</div></div>
        </div>
        <div class="stack">
          <div class="card">
            <div class="card-title">本地账号库 <span class="count">勾选后可一键重新登录</span></div>
            <div id="vault" class="scroll-y"><div class="empty">暂无已保存账号</div></div>
            <button id="relogin" class="btn ghost" style="margin-top:14px">重新登录选中账号</button>
          </div>
          <div class="card">
            <div class="card-title">sub2api 当前 OpenAI OAuth 账号
              <button id="refresh_accounts" type="button" class="btn ghost btn-sm">刷新列表</button>
            </div>
            <div id="accounts_table" class="scroll-y table-wrap"><div class="empty">点击「刷新列表」读取账号</div></div>
            <div class="status" id="scan_status" style="margin-top:14px">401 扫描：未运行</div>
            <div class="field-inline">
              <button id="scan401" class="btn">扫描并重登 401 账号</button>
              <label class="check"><input id="auto_scan" type="checkbox"> <span>定期扫描</span></label>
              <span class="unit">每</span>
              <input id="scan_interval" class="num" type="number" min="1" max="1440" value="10">
              <span class="unit">分钟</span>
            </div>
          </div>
        </div>
      </section>

      <!-- ============ HF 密钥导入 ============ -->
      <section id="panel-hf" class="panel" hidden>
        <header class="page-head">
          <h2>HF 密钥导入</h2>
          <p>导入 HuggingFace Router 的 API Key，一行一个 key，共用一个 base_url。</p>
        </header>
        <div class="grid">
          <div class="card">
            <div class="card-title">HF API Key <span class="count">每行一个 key</span></div>
            <textarea id="hf_api_key_text" class="tall" spellcheck="false" autocomplete="off" placeholder="hf_aaaaaaaa&#10;hf_bbbbbbbb"></textarea>
            <div class="hint">一行一个 API Key，会为每个 key 生成一个 sub2api <code>apikey</code> 账号，凭据写入 <code>base_url</code> + <code>api_key</code>。空行与 <code>#</code> 开头的行会被忽略；导入成功后该行会自动从输入框移除，失败的行保留。已存在的 key（按 base_url + key 指纹匹配）只更新原账号，不会重复创建。</div>
          </div>
          <div class="card">
            <div class="section-label">账号设置</div>
            <label for="hf_base_url">base_url（所有 key 共用）</label>
            <input id="hf_base_url" placeholder="https://router.huggingface.co/v1" autocomplete="off">
            <div class="row">
              <div><label for="hf_prefix">账号名称前缀</label><input id="hf_prefix" placeholder="hf"></div>
              <div><label>平台</label><div class="readonly-pill">openai</div></div>
            </div>
            <div class="hint">名称生成规则：<code>前缀-序号</code>，如 <code>hf-1</code>、<code>hf-2</code>。</div>
            <label for="hf_model_mapping">模型映射（每行一条：请求模型=上游模型）</label>
            <textarea id="hf_model_mapping" class="short" spellcheck="false" autocomplete="off"></textarea>
            <div class="hint">HuggingFace 的模型 ID 与请求名不同，需要映射到上游模型 ID；清空则放行全部模型。</div>
            <div class="section-label" style="margin-top:18px">导入目标</div>
            <label>导入分组</label>
            <div class="dd-wrap">
              <div class="dd">
                <button id="hf_group_trigger" type="button" class="dd-trigger" aria-expanded="false"><span class="dd-label placeholder">默认分组</span><span class="dd-caret"></span></button>
                <div id="hf_group_panel" class="dd-panel" hidden>
                  <input id="hf_group_search" class="dd-search" placeholder="筛选分组…" autocomplete="off">
                  <div id="hf_group_options" class="dd-options"></div>
                </div>
              </div>
              <button id="load_hf_groups" type="button" class="btn ghost btn-sm">获取分组</button>
            </div>
            <div class="multi-hint">留空则沿用「GPT 账号登录」里的导入分组 / 站点默认分组。</div>
            <button id="hf_import" class="btn">导入 HF 密钥</button>
            <div class="btn-row">
              <button id="hf_fetch_models" type="button" class="btn ghost">获取支持模型</button>
              <button id="hf_check_balance" type="button" class="btn ghost">查询余额</button>
            </div>
          </div>
        </div>
        <div class="card" id="hf_models_card" hidden>
          <div class="key-out">
            <div class="card-title">支持的模型 <span class="count" id="hf_models_meta"></span></div>
            <button id="hf_copy_models" type="button" class="btn ghost btn-sm">复制模型 ID</button>
          </div>
          <div id="hf_models_results" class="scroll-y table-wrap"></div>
        </div>
        <div class="card" id="hf_balance_card" hidden>
          <div class="card-title">余额查询 <span class="count" id="hf_balance_meta"></span></div>
          <div id="hf_balance_results" class="table-wrap"></div>
        </div>
        <div class="card" id="hf_imported_card">
          <div class="key-out">
            <div class="card-title">已入库 Key 余额 <span class="count" id="hf_imported_meta">查询 sub2api 中已入库的 apikey 账号</span></div>
            <div style="display:flex;gap:8px;flex-wrap:wrap">
              <button id="hf_imported_refresh" type="button" class="btn ghost btn-sm">查询已入库余额</button>
              <button id="hf_imported_delete_low" type="button" class="btn danger btn-sm">一键删除无余额 / 不足的 Key</button>
            </div>
          </div>
          <div id="hf_imported_results" class="table-wrap scroll-y tall-scroll"><div class="empty">点击「查询已入库余额」查看已入库的 key 余额</div></div>
        </div>
        <div class="card">
          <div class="card-title">导入结果 <span class="count" id="hf_status">等待任务…</span></div>
          <div class="summary" id="hf_summary"></div>
          <div id="hf_results" class="table-wrap"><div class="empty">尚未导入 HF 密钥</div></div>
        </div>
      </section>

      <!-- ============ BOH 密钥导入 ============ -->
      <section id="panel-boh" class="panel" hidden>
        <header class="page-head">
          <h2>BOH 密钥导入</h2>
          <p>导入 Bohrium Model Gateway 的 API Key，一行一个 key，共用一个 base_url。</p>
        </header>
        <div class="grid">
          <div class="card">
            <div class="card-title">BOH API Key <span class="count">每行一个 key</span></div>
            <textarea id="boh_api_key_text" class="tall" spellcheck="false" autocomplete="off" placeholder="cpa_aaaaaaaa&#10;cpa_bbbbbbbb"></textarea>
            <div class="hint">一行一个 API Key，会为每个 key 生成一个 sub2api <code>apikey</code> 账号，凭据写入 <code>base_url</code> + <code>api_key</code>。空行与 <code>#</code> 开头的行会被忽略；导入成功后该行会自动从输入框移除，失败的行保留。已存在的 key（按 base_url + key 指纹匹配）只更新原账号，不会重复创建。</div>
          </div>
          <div class="card">
            <div class="section-label">账号设置</div>
            <label for="boh_base_url">base_url（所有 key 共用）</label>
            <input id="boh_base_url" placeholder="https://open.bohrium.com/openapi/model-gateway/v1" autocomplete="off">
            <div class="row">
              <div><label for="boh_prefix">账号名称前缀</label><input id="boh_prefix" placeholder="bohrium"></div>
              <div><label>平台</label><div class="readonly-pill">openai</div></div>
            </div>
            <div class="hint">名称生成规则：<code>前缀-序号</code>，如 <code>bohrium-1</code>、<code>bohrium-2</code>。</div>
            <label for="boh_model_mapping">模型映射（可选，每行一条：请求模型=上游模型）</label>
            <textarea id="boh_model_mapping" class="short" spellcheck="false" autocomplete="off" placeholder="留空即可：Bohrium 的模型 ID 就是请求名"></textarea>
            <div class="hint">Bohrium 的模型 ID 本身就是请求名，不需要映射；留空时 sub2api 放行全部模型。</div>
            <div class="section-label" style="margin-top:18px">导入目标</div>
            <label>导入分组</label>
            <div class="dd-wrap">
              <div class="dd">
                <button id="boh_group_trigger" type="button" class="dd-trigger" aria-expanded="false"><span class="dd-label placeholder">默认分组</span><span class="dd-caret"></span></button>
                <div id="boh_group_panel" class="dd-panel" hidden>
                  <input id="boh_group_search" class="dd-search" placeholder="筛选分组…" autocomplete="off">
                  <div id="boh_group_options" class="dd-options"></div>
                </div>
              </div>
              <button id="load_boh_groups" type="button" class="btn ghost btn-sm">获取分组</button>
            </div>
            <div class="multi-hint">留空则沿用「GPT 账号登录」里的导入分组 / 站点默认分组。</div>
            <button id="boh_import" class="btn">导入 BOH 密钥</button>
            <div class="btn-row">
              <button id="boh_fetch_models" type="button" class="btn ghost">获取支持模型</button>
              <button id="boh_check_balance" type="button" class="btn ghost">查询余额</button>
            </div>
          </div>
        </div>
        <div class="card" id="boh_models_card" hidden>
          <div class="key-out">
            <div class="card-title">支持的模型 <span class="count" id="boh_models_meta"></span></div>
            <button id="boh_copy_models" type="button" class="btn ghost btn-sm">复制模型 ID</button>
          </div>
          <div id="boh_models_results" class="scroll-y table-wrap"></div>
        </div>
        <div class="card" id="boh_balance_card" hidden>
          <div class="card-title">余额查询 <span class="count" id="boh_balance_meta"></span></div>
          <div id="boh_balance_results" class="table-wrap"></div>
        </div>
        <div class="card" id="boh_imported_card">
          <div class="key-out">
            <div class="card-title">已入库 Key 余额 <span class="count" id="boh_imported_meta">查询 sub2api 中已入库的 apikey 账号</span></div>
            <div style="display:flex;gap:8px;flex-wrap:wrap">
              <button id="boh_imported_refresh" type="button" class="btn ghost btn-sm">查询已入库余额</button>
              <button id="boh_imported_delete_low" type="button" class="btn danger btn-sm">一键删除无余额 / 不足的 Key</button>
            </div>
          </div>
          <div id="boh_imported_results" class="table-wrap scroll-y tall-scroll"><div class="empty">点击「查询已入库余额」查看已入库的 key 余额</div></div>
        </div>
        <div class="card">
          <div class="card-title">导入结果 <span class="count" id="boh_status">等待任务…</span></div>
          <div class="summary" id="boh_summary"></div>
          <div id="boh_results" class="table-wrap"><div class="empty">尚未导入 BOH 密钥</div></div>
        </div>
      </section>

      <!-- ============ CQL 密钥导入 ============ -->
      <section id="panel-cql" class="panel" hidden>
        <header class="page-head">
          <h2>CQL 密钥导入</h2>
          <p>导入 Canada Quant Labs API（api.cql.ca）的 API Key，一行一个 key，共用一个 base_url。</p>
        </header>
        <div class="grid">
          <div class="card">
            <div class="card-title">CQL API Key <span class="count">每行一个 key</span></div>
            <textarea id="cql_api_key_text" class="tall" spellcheck="false" autocomplete="off" placeholder="cql-xxxxxxxx-…&#10;cql-yyyyyyyy-…"></textarea>
            <div class="hint">一行一个 API Key，会为每个 key 生成一个 sub2api <code>apikey</code> 账号，凭据写入 <code>base_url</code> + <code>api_key</code>，并强制 <code>openai_responses_mode=force_chat_completions</code>（走 <code>/v1/chat/completions</code>）。空行与 <code>#</code> 开头的行会被忽略；导入成功后该行会自动从输入框移除，失败的行保留。已存在的 key（按 base_url + key 指纹匹配）只更新原账号，不会重复创建。</div>
          </div>
          <div class="card">
            <div class="section-label">账号设置</div>
            <label for="cql_base_url">base_url（所有 key 共用）</label>
            <input id="cql_base_url" placeholder="https://api.cql.ca/v1" autocomplete="off">
            <div class="row">
              <div><label for="cql_prefix">账号名称前缀</label><input id="cql_prefix" placeholder="cql"></div>
              <div><label>平台</label><div class="readonly-pill">openai</div></div>
            </div>
            <div class="hint">名称生成规则：<code>前缀-序号</code>，如 <code>cql-1</code>、<code>cql-2</code>。</div>
            <label for="cql_model_mapping">模型映射（每行一条：请求模型=上游模型）</label>
            <textarea id="cql_model_mapping" class="short" spellcheck="false" autocomplete="off"></textarea>
            <div class="hint">把请求模型名映射到 CQL 上游模型 ID <code>DeepSeek-V4.1-Flash-1214</code>；两个别名都可以用。清空则放行全部模型。</div>
            <div class="section-label" style="margin-top:18px">导入目标</div>
            <label>导入分组</label>
            <div class="dd-wrap">
              <div class="dd">
                <button id="cql_group_trigger" type="button" class="dd-trigger" aria-expanded="false"><span class="dd-label placeholder">默认分组</span><span class="dd-caret"></span></button>
                <div id="cql_group_panel" class="dd-panel" hidden>
                  <input id="cql_group_search" class="dd-search" placeholder="筛选分组…" autocomplete="off">
                  <div id="cql_group_options" class="dd-options"></div>
                </div>
              </div>
              <button id="load_cql_groups" type="button" class="btn ghost btn-sm">获取分组</button>
            </div>
            <div class="multi-hint">留空则沿用「GPT 账号登录」里的导入分组 / 站点默认分组。</div>
            <button id="cql_import" class="btn">导入 CQL 密钥</button>
            <div class="btn-row">
              <button id="cql_fetch_models" type="button" class="btn ghost">获取支持模型</button>
            </div>
          </div>
        </div>
        <div class="card" id="cql_models_card" hidden>
          <div class="key-out">
            <div class="card-title">支持的模型 <span class="count" id="cql_models_meta"></span></div>
            <button id="cql_copy_models" type="button" class="btn ghost btn-sm">复制模型 ID</button>
          </div>
          <div id="cql_models_results" class="scroll-y table-wrap"></div>
        </div>
        <div class="card">
          <div class="card-title">导入结果 <span class="count" id="cql_status">等待任务…</span></div>
          <div class="summary" id="cql_summary"></div>
          <div id="cql_results" class="table-wrap"><div class="empty">尚未导入 CQL 密钥</div></div>
        </div>
      </section>

      <!-- ============ Freepi 密钥导入 ============ -->
      <section id="panel-freepi" class="panel" hidden>
        <header class="page-head">
          <h2>Freepi 密钥导入</h2>
          <p>导入 Freepi Inference API（inference.freepi.ai）的 API Key，一行一个 key，共用一个 base_url。</p>
        </header>
        <div class="grid">
          <div class="card">
            <div class="card-title">Freepi API Key <span class="count">每行一个 key</span></div>
            <textarea id="freepi_api_key_text" class="tall" spellcheck="false" autocomplete="off" placeholder="fp_xxxxxxxx&#10;fp_yyyyyyyy"></textarea>
            <div class="hint">一行一个 API Key，会为每个 key 生成一个 sub2api <code>apikey</code> 账号，凭据写入 <code>base_url</code> + <code>api_key</code>。空行与 <code>#</code> 开头的行会被忽略；导入成功后该行会自动从输入框移除，失败的行保留。已存在的 key（按 base_url + key 指纹匹配）只更新原账号，不会重复创建。</div>
          </div>
          <div class="card">
            <div class="section-label">账号设置</div>
            <label for="freepi_base_url">base_url（所有 key 共用）</label>
            <input id="freepi_base_url" placeholder="https://inference.freepi.ai/v1" autocomplete="off">
            <div class="row">
              <div><label for="freepi_prefix">账号名称前缀</label><input id="freepi_prefix" placeholder="freepi"></div>
              <div><label>平台</label><div class="readonly-pill">openai</div></div>
            </div>
            <div class="hint">名称生成规则：<code>前缀-序号</code>，如 <code>freepi-1</code>、<code>freepi-2</code>。</div>
            <label for="freepi_model_mapping">模型映射（每行一条：请求模型=上游模型）</label>
            <textarea id="freepi_model_mapping" class="short" spellcheck="false" autocomplete="off"></textarea>
            <div class="hint">把请求模型名映射到 Freepi 的模型 <code>deepseek-v4.1-flash</code>（上游只提供 <code>deepseek-v4.1-flash</code>）。清空则放行全部模型。</div>
            <label for="freepi_responses_mode">Responses API 支持（sub2api extra.openai_responses_mode）</label>
            <select id="freepi_responses_mode">
              <option value="auto">自适应（auto，跟随自动探测）</option>
              <option value="force_chat_completions">强制 Chat Completions</option>
              <option value="force_responses">强制 Responses</option>
            </select>
            <div class="hint">自适应：由 sub2api 自动探测上游 <code>/v1/responses</code>，支持则走 Responses，否则回落 <code>/v1/chat/completions</code>；Freepi 原生支持 Chat Completions、Responses 和 Anthropic Messages 三种协议。</div>
            <div class="section-label" style="margin-top:18px">导入目标</div>
            <label>导入分组</label>
            <div class="dd-wrap">
              <div class="dd">
                <button id="freepi_group_trigger" type="button" class="dd-trigger" aria-expanded="false"><span class="dd-label placeholder">默认分组</span><span class="dd-caret"></span></button>
                <div id="freepi_group_panel" class="dd-panel" hidden>
                  <input id="freepi_group_search" class="dd-search" placeholder="筛选分组…" autocomplete="off">
                  <div id="freepi_group_options" class="dd-options"></div>
                </div>
              </div>
              <button id="load_freepi_groups" type="button" class="btn ghost btn-sm">获取分组</button>
            </div>
            <div class="multi-hint">留空则沿用「GPT 账号登录」里的导入分组 / 站点默认分组。</div>
            <button id="freepi_import" class="btn">导入 Freepi 密钥</button>
            <div class="btn-row">
              <button id="freepi_fetch_models" type="button" class="btn ghost">获取支持模型</button>
            </div>
          </div>
        </div>
        <div class="card" id="freepi_models_card" hidden>
          <div class="key-out">
            <div class="card-title">支持的模型 <span class="count" id="freepi_models_meta"></span></div>
            <button id="freepi_copy_models" type="button" class="btn ghost btn-sm">复制模型 ID</button>
          </div>
          <div id="freepi_models_results" class="scroll-y table-wrap"></div>
        </div>
        <div class="card">
          <div class="card-title">导入结果 <span class="count" id="freepi_status">等待任务…</span></div>
          <div class="summary" id="freepi_summary"></div>
          <div id="freepi_results" class="table-wrap"><div class="empty">尚未导入 Freepi 密钥</div></div>
        </div>
      </section>

      <!-- ============ OrcaRouter 密钥导入 ============ -->
      <section id="panel-orcarouter" class="panel" hidden>
        <header class="page-head">
          <h2>OrcaRouter 密钥导入</h2>
          <p>导入 OrcaRouter（api.orcarouter.ai）的 API Key，一行一个 key，共用一个 base_url。</p>
        </header>
        <div class="grid">
          <div class="card">
            <div class="card-title">OrcaRouter API Key <span class="count">每行一个 key</span></div>
            <textarea id="orcarouter_api_key_text" class="tall" spellcheck="false" autocomplete="off" placeholder="sk-or-xxxxxxxx&#10;sk-or-yyyyyyyy"></textarea>
            <div class="hint">一行一个 API Key，会为每个 key 生成一个 sub2api <code>apikey</code> 账号，凭据写入 <code>base_url</code> + <code>api_key</code>。空行与 <code>#</code> 开头的行会被忽略；导入成功后该行会自动从输入框移除，失败的行保留。已存在的 key（按 base_url + key 指纹匹配）只更新原账号，不会重复创建。</div>
          </div>
          <div class="card">
            <div class="section-label">账号设置</div>
            <label for="orcarouter_base_url">base_url（所有 key 共用）</label>
            <input id="orcarouter_base_url" placeholder="https://api.orcarouter.ai/v1" autocomplete="off">
            <div class="row">
              <div><label for="orcarouter_prefix">账号名称前缀</label><input id="orcarouter_prefix" placeholder="orcarouter"></div>
              <div><label>平台</label><div class="readonly-pill">openai</div></div>
            </div>
            <div class="hint">名称生成规则：<code>前缀-序号</code>，如 <code>orcarouter-1</code>、<code>orcarouter-2</code>。</div>
            <label for="orcarouter_model_mapping">模型映射（每行一条：请求模型=上游模型）</label>
            <textarea id="orcarouter_model_mapping" class="short" spellcheck="false" autocomplete="off"></textarea>
            <div class="hint">把请求模型名映射到 OrcaRouter 的免费模型 <code>deepseek/deepseek-v4.1-flash-1214-free</code>（上游模型 ID 形如 <code>deepseek/deepseek-v4.1-flash-1214-free</code>）。清空则放行全部模型。</div>
            <div class="section-label" style="margin-top:18px">导入目标</div>
            <label>导入分组</label>
            <div class="dd-wrap">
              <div class="dd">
                <button id="orcarouter_group_trigger" type="button" class="dd-trigger" aria-expanded="false"><span class="dd-label placeholder">默认分组</span><span class="dd-caret"></span></button>
                <div id="orcarouter_group_panel" class="dd-panel" hidden>
                  <input id="orcarouter_group_search" class="dd-search" placeholder="筛选分组…" autocomplete="off">
                  <div id="orcarouter_group_options" class="dd-options"></div>
                </div>
              </div>
              <button id="load_orcarouter_groups" type="button" class="btn ghost btn-sm">获取分组</button>
            </div>
            <div class="multi-hint">留空则沿用「GPT 账号登录」里的导入分组 / 站点默认分组。</div>
            <button id="orcarouter_import" class="btn">导入 OrcaRouter 密钥</button>
            <div class="btn-row">
              <button id="orcarouter_fetch_models" type="button" class="btn ghost">获取支持模型</button>
            </div>
          </div>
        </div>
        <div class="card" id="orcarouter_models_card" hidden>
          <div class="key-out">
            <div class="card-title">支持的模型 <span class="count" id="orcarouter_models_meta"></span></div>
            <button id="orcarouter_copy_models" type="button" class="btn ghost btn-sm">复制模型 ID</button>
          </div>
          <div id="orcarouter_models_results" class="scroll-y table-wrap"></div>
        </div>
        <div class="card">
          <div class="card-title">导入结果 <span class="count" id="orcarouter_status">等待任务…</span></div>
          <div class="summary" id="orcarouter_summary"></div>
          <div id="orcarouter_results" class="table-wrap"><div class="empty">尚未导入 OrcaRouter 密钥</div></div>
        </div>
      </section>

    </div>
  </main>
</div>
<script>
let jobId = null;
let savedSettings = {};
const $ = (id) => document.getElementById(id);
let groupChoices = [];

// 统一解析接口响应：Cloudflare 超时/502 或代理错误会返回 HTML 页面，
// 直接 resp.json() 会抛出 "Unexpected token '<'"。这里先按文本读取，
// 非 JSON 时给出可读的错误（包含 HTTP 状态码和响应片段）。
async function readJson(resp) {
  const text = await resp.text();
  let data;
  try {
    data = text ? JSON.parse(text) : {};
  } catch (err) {
    const snippet = text.replace(/\s+/g, ' ').slice(0, 120);
    const hint = /<(!doctype|html)/i.test(text)
      ? '服务返回了 HTML 页面（通常是请求超时或被代理拦截）'
      : '服务返回了非 JSON 响应';
    throw new Error(`${hint}（HTTP ${resp.status}）：${snippet}`);
  }
  if (!resp.ok && data && typeof data === 'object' && !data.error) {
    data.error = `HTTP ${resp.status}`;
  }
  return data;
}

const HF_DEFAULTS = {
  base_url: 'https://router.huggingface.co/v1',
  prefix: 'hf',
  model_mapping: [
    'deepseek-v4-pro=deepseek-ai/DeepSeek-V4-Pro',
    'deepseek-v4.1-flash=deepseek-ai/DeepSeek-V4.1-Flash:inference-net',
    'deepseek-v4.1-flash-1017=deepseek-ai/DeepSeek-V4.1-Flash-1017:particle-ai',
    'kimi-k3=moonshotai/Kimi-K3',
    'kimi-k3.1-pro=moonshotai/Kimi-K3.1-Pro',
  ].join('\n'),
};
const BOH_DEFAULTS = {
  base_url: 'https://open.bohrium.com/openapi/model-gateway/v1',
  prefix: 'bohrium',
  model_mapping: '',
};
const CQL_DEFAULTS = {
  base_url: 'https://api.cql.ca/v1',
  prefix: 'cql',
  model_mapping: [
    'deepseek-v4.1-flash-1214=DeepSeek-V4.1-Flash-1214',
    'deepseek-v4.1-flash=DeepSeek-V4.1-Flash-1214',
  ].join('\n'),
};
const FREEPI_DEFAULTS = {
  base_url: 'https://inference.freepi.ai/v1',
  prefix: 'freepi',
  model_mapping: [
    'deepseek-v4.1-flash-1214=deepseek-v4.1-flash',
    'deepseek-v4.1-flash=deepseek-v4.1-flash',
    'deepseek-v4.1-flash-1017=deepseek-v4.1-flash',
  ].join('\n'),
  responses_mode: 'auto',
};
const ORCAROUTER_DEFAULTS = {
  base_url: 'https://api.orcarouter.ai/v1',
  prefix: 'orcarouter',
  model_mapping: [
    'deepseek-v4.1-flash-1214=deepseek/deepseek-v4.1-flash-1214-free',
    'deepseek-v4.1-flash=deepseek/deepseek-v4.1-flash-1214-free',
    'deepseek-v4.1-flash-1017=deepseek/deepseek-v4.1-flash-1214-free',
  ].join('\n'),
};

/* ---------- 主题 ---------- */
function applyTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  $('theme_toggle').textContent = theme === 'light' ? '🌙' : '☀';
  $('theme_toggle').title = theme === 'light' ? '切换到深色' : '切换到浅色';
  try { localStorage.setItem('poolpilot-theme', theme); } catch (err) {}
}
$('theme_toggle').addEventListener('click', () => {
  const next = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
  applyTheme(next);
});
applyTheme((() => { try { return localStorage.getItem('poolpilot-theme') || 'dark'; } catch (err) { return 'dark'; } })());

/* ---------- 左侧页签切换 ---------- */
const TAB_NAMES = ['basic', 'gpt', 'hf', 'boh', 'cql', 'freepi', 'orcarouter'];
function switchTab(name) {
  if (!TAB_NAMES.includes(name)) name = 'basic';
  document.querySelectorAll('.nav-item').forEach((item) => {
    const on = item.dataset.tab === name;
    item.classList.toggle('active', on);
    item.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  TAB_NAMES.forEach((key) => { $('panel-' + key).hidden = key !== name; });
  try { localStorage.setItem('poolpilot-tab', name); } catch (err) {}
}
document.querySelectorAll('.nav-item').forEach((item) => item.addEventListener('click', () => switchTab(item.dataset.tab)));
(() => {
  let saved = 'basic';
  try { saved = localStorage.getItem('poolpilot-tab') || 'basic'; } catch (err) {}
  if (saved === 'import') saved = 'gpt';
  if (saved === 'keys') saved = 'boh';
  switchTab(saved);
})();

/* ---------- 分组下拉（搜索 + 多选/单选） ---------- */
const DROPDOWNS = {
  gpt: { trigger: 'group_trigger', panel: 'group_panel', options: 'group_options', search: 'group_search', cls: 'group-checkbox', max: 2, empty: '请选择分组' },
  hf: { trigger: 'hf_group_trigger', panel: 'hf_group_panel', options: 'hf_group_options', search: 'hf_group_search', cls: 'hf-group-checkbox', max: 1, empty: '默认分组' },
  boh: { trigger: 'boh_group_trigger', panel: 'boh_group_panel', options: 'boh_group_options', search: 'boh_group_search', cls: 'boh-group-checkbox', max: 1, empty: '默认分组' },
  cql: { trigger: 'cql_group_trigger', panel: 'cql_group_panel', options: 'cql_group_options', search: 'cql_group_search', cls: 'cql-group-checkbox', max: 1, empty: '默认分组' },
  freepi: { trigger: 'freepi_group_trigger', panel: 'freepi_group_panel', options: 'freepi_group_options', search: 'freepi_group_search', cls: 'freepi-group-checkbox', max: 1, empty: '默认分组' },
  orcarouter: { trigger: 'orcarouter_group_trigger', panel: 'orcarouter_group_panel', options: 'orcarouter_group_options', search: 'orcarouter_group_search', cls: 'orcarouter-group-checkbox', max: 1, empty: '默认分组' },
};
const selectedGroups = { gpt: [], hf: [], boh: [], cql: [], freepi: [], orcarouter: [] };

function updateGroupTrigger(kind) {
  const cfg = DROPDOWNS[kind];
  const ids = selectedGroups[kind] || [];
  const names = ids.map((id) => {
    const group = groupChoices.find((item) => String(item.id) === String(id));
    return group ? group.name : id;
  });
  const label = $(cfg.trigger).querySelector('.dd-label');
  label.textContent = names.length ? names.join(' + ') : cfg.empty;
  label.classList.toggle('placeholder', !names.length);
}
function renderGroupDropdown(kind) {
  const cfg = DROPDOWNS[kind];
  const selected = selectedGroups[kind] || [];
  const html = groupChoices.map((item) => `<label class="dd-option"><input type="checkbox" class="${cfg.cls}" value="${escapeHtml(String(item.id))}" ${selected.includes(String(item.id)) ? 'checked' : ''}><span class="dd-name">${escapeHtml(item.name)}</span>${item.platform ? `<span class="dd-tag">${escapeHtml(item.platform)}</span>` : ''}</label>`).join('');
  $(cfg.options).innerHTML = html || '<div class="dd-empty">没有分组</div>';
  updateGroupTrigger(kind);
}
function filterGroupOptions(kind, query) {
  const q = String(query || '').trim().toLowerCase();
  const cfg = DROPDOWNS[kind];
  $(cfg.options).querySelectorAll('.dd-option').forEach((row) => {
    row.hidden = !!q && !row.textContent.toLowerCase().includes(q);
  });
}
function closeAllDropdowns(exceptPanel) {
  Object.values(DROPDOWNS).forEach((cfg) => {
    const panel = $(cfg.panel);
    if (panel === exceptPanel) return;
    panel.hidden = true;
    $(cfg.trigger).setAttribute('aria-expanded', 'false');
  });
}
function bindGroupDropdown(kind) {
  const cfg = DROPDOWNS[kind];
  const trigger = $(cfg.trigger), panel = $(cfg.panel), search = $(cfg.search), options = $(cfg.options);
  trigger.addEventListener('click', (event) => {
    event.stopPropagation();
    const willOpen = panel.hidden;
    closeAllDropdowns(panel);
    panel.hidden = !willOpen;
    trigger.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    if (willOpen) {
      search.value = '';
      filterGroupOptions(kind, '');
      try { search.focus(); } catch (err) {}
    }
  });
  panel.addEventListener('click', (event) => event.stopPropagation());
  search.addEventListener('input', () => filterGroupOptions(kind, search.value));
  options.addEventListener('change', (event) => {
    if (!event.target.classList.contains(cfg.cls)) return;
    if (cfg.max === 1 && event.target.checked) {
      options.querySelectorAll('.' + cfg.cls).forEach((box) => { if (box !== event.target) box.checked = false; });
      selectedGroups[kind] = [String(event.target.value)];
      panel.hidden = true;
      trigger.setAttribute('aria-expanded', 'false');
      updateGroupTrigger(kind);
      saveSettings().catch(() => {});
      return;
    }
    let values = Array.from(options.querySelectorAll('.' + cfg.cls + ':checked')).map((box) => String(box.value));
    if (cfg.max > 1 && values.length > cfg.max) {
      event.target.checked = false;
      values = Array.from(options.querySelectorAll('.' + cfg.cls + ':checked')).map((box) => String(box.value));
      alert('最多同时选择 ' + cfg.max + ' 个分组');
    }
    selectedGroups[kind] = values;
    updateGroupTrigger(kind);
    saveSettings().catch(() => {});
  });
}
Object.keys(DROPDOWNS).forEach(bindGroupDropdown);
document.addEventListener('click', () => closeAllDropdowns(null));
document.addEventListener('keydown', (event) => { if (event.key === 'Escape') closeAllDropdowns(null); });

/* ---------- 配置构建 ---------- */
function basicConfig() {
  return {
    site: $('site').value.trim(),
    admin_key: $('admin_key').value.trim(),
    admin_email: $('admin_email').value.trim(),
    admin_password: $('admin_password').value,
    proxy: $('proxy').value.trim(),
    concurrency: Number($('concurrency').value || 1),
  };
}
function gptConfig() {
  const ids = selectedGroups.gpt;
  const first = groupChoices.find((item) => String(item.id) === String(ids[0] || ''));
  return {
    ...basicConfig(),
    group_id: ids[0] || '',
    group_ids: ids,
    group_name: first ? first.name : '',
    model_mapping: $('model_mapping').value,
  };
}
function providerConfig(kind) {
  const ids = {
    hf: { text: 'hf_api_key_text', base: 'hf_base_url', prefix: 'hf_prefix', mapping: 'hf_model_mapping' },
    boh: { text: 'boh_api_key_text', base: 'boh_base_url', prefix: 'boh_prefix', mapping: 'boh_model_mapping' },
    cql: { text: 'cql_api_key_text', base: 'cql_base_url', prefix: 'cql_prefix', mapping: 'cql_model_mapping' },
    freepi: { text: 'freepi_api_key_text', base: 'freepi_base_url', prefix: 'freepi_prefix', mapping: 'freepi_model_mapping', mode: 'freepi_responses_mode' },
    orcarouter: { text: 'orcarouter_api_key_text', base: 'orcarouter_base_url', prefix: 'orcarouter_prefix', mapping: 'orcarouter_model_mapping' },
  }[kind];
  const payload = {
    ...basicConfig(),
    api_key_kind: kind,
    api_key_text: $(ids.text).value,
    api_key_base_url: $(ids.base).value.trim(),
    api_key_platform: 'openai',
    api_key_prefix: $(ids.prefix).value.trim(),
    api_key_model_mapping: $(ids.mapping).value,
    api_key_group_id: (selectedGroups[kind] || [])[0] || '',
  };
  const modeEl = ids.mode ? $(ids.mode) : null;
  if (modeEl) payload.api_key_responses_mode = modeEl.value;
  return payload;
}
function fullSettingsPayload() {
  const hf = providerConfig('hf');
  const boh = providerConfig('boh');
  const cql = providerConfig('cql');
  const freepi = providerConfig('freepi');
  const orcarouter = providerConfig('orcarouter');
  return {
    ...gptConfig(),
    accounts_text: $('accounts').value,
    hf_api_key_text: hf.api_key_text,
    hf_base_url: hf.api_key_base_url,
    hf_prefix: hf.api_key_prefix,
    hf_model_mapping: hf.api_key_model_mapping,
    hf_group_id: hf.api_key_group_id,
    boh_api_key_text: boh.api_key_text,
    boh_base_url: boh.api_key_base_url,
    boh_prefix: boh.api_key_prefix,
    boh_model_mapping: boh.api_key_model_mapping,
    boh_group_id: boh.api_key_group_id,
    cql_api_key_text: cql.api_key_text,
    cql_base_url: cql.api_key_base_url,
    cql_prefix: cql.api_key_prefix,
    cql_model_mapping: cql.api_key_model_mapping,
    cql_group_id: cql.api_key_group_id,
    freepi_api_key_text: freepi.api_key_text,
    freepi_base_url: freepi.api_key_base_url,
    freepi_prefix: freepi.api_key_prefix,
    freepi_model_mapping: freepi.api_key_model_mapping,
    freepi_group_id: freepi.api_key_group_id,
    freepi_responses_mode: freepi.api_key_responses_mode,
    orcarouter_api_key_text: orcarouter.api_key_text,
    orcarouter_base_url: orcarouter.api_key_base_url,
    orcarouter_prefix: orcarouter.api_key_prefix,
    orcarouter_model_mapping: orcarouter.api_key_model_mapping,
    orcarouter_group_id: orcarouter.api_key_group_id,
  };
}
async function saveSettings() {
  const resp = await fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(fullSettingsPayload())});
  const data = await readJson(resp);
  if (!resp.ok) throw new Error(data.error || '保存配置失败');
  savedSettings = data.settings || {};
  return data.settings;
}
function updateSiteChip() {
  const site = $('site').value.trim();
  let label = '未配置站点';
  if (site) { try { label = new URL(site).host; } catch (err) { label = site; } }
  $('site_indicator').textContent = label;
  $('site_indicator').title = site || '未配置站点';
}
async function loadSettings() {
  try {
    const resp = await fetch('/api/settings');
    const data = await readJson(resp);
    const s = data.settings || {};
    savedSettings = s;
    $('accounts').value = s.accounts_text || '';
    $('site').value = s.site || '';
    $('admin_email').value = s.admin_email || '';
    $('admin_key').placeholder = s.admin_key_set ? '已保存，留空沿用' : 'admin-...';
    $('admin_password').placeholder = s.admin_password_set ? '已保存，留空沿用' : '管理员密码';
    $('proxy').value = s.proxy || '';
    $('concurrency').value = s.concurrency || 1;
    $('model_mapping').value = s.model_mapping || '';
    selectedGroups.gpt = Array.isArray(s.group_ids) ? s.group_ids.map(String).slice(0, 2) : [];
    if (s.hf_group_id) selectedGroups.hf = [String(s.hf_group_id)];
    if (s.boh_group_id) selectedGroups.boh = [String(s.boh_group_id)];
    if (s.cql_group_id) selectedGroups.cql = [String(s.cql_group_id)];
    if (s.freepi_group_id) selectedGroups.freepi = [String(s.freepi_group_id)];
    if (s.orcarouter_group_id) selectedGroups.orcarouter = [String(s.orcarouter_group_id)];
    $('hf_base_url').value = s.hf_base_url || HF_DEFAULTS.base_url;
    $('hf_prefix').value = s.hf_prefix || HF_DEFAULTS.prefix;
    $('hf_model_mapping').value = (s.hf_model_mapping === null || s.hf_model_mapping === undefined) ? HF_DEFAULTS.model_mapping : s.hf_model_mapping;
    $('hf_api_key_text').value = s.hf_api_key_text || '';
    $('boh_base_url').value = s.boh_base_url || BOH_DEFAULTS.base_url;
    $('boh_prefix').value = s.boh_prefix || BOH_DEFAULTS.prefix;
    $('boh_model_mapping').value = s.boh_model_mapping || BOH_DEFAULTS.model_mapping;
    $('boh_api_key_text').value = s.boh_api_key_text || '';
    $('cql_base_url').value = s.cql_base_url || CQL_DEFAULTS.base_url;
    $('cql_prefix').value = s.cql_prefix || CQL_DEFAULTS.prefix;
    $('cql_model_mapping').value = (s.cql_model_mapping === null || s.cql_model_mapping === undefined) ? CQL_DEFAULTS.model_mapping : s.cql_model_mapping;
    $('cql_api_key_text').value = s.cql_api_key_text || '';
    $('freepi_base_url').value = s.freepi_base_url || FREEPI_DEFAULTS.base_url;
    $('freepi_prefix').value = s.freepi_prefix || FREEPI_DEFAULTS.prefix;
    $('freepi_model_mapping').value = (s.freepi_model_mapping === null || s.freepi_model_mapping === undefined) ? FREEPI_DEFAULTS.model_mapping : s.freepi_model_mapping;
    $('freepi_responses_mode').value = s.freepi_responses_mode || FREEPI_DEFAULTS.responses_mode;
    $('freepi_api_key_text').value = s.freepi_api_key_text || '';
    $('orcarouter_base_url').value = s.orcarouter_base_url || ORCAROUTER_DEFAULTS.base_url;
    $('orcarouter_prefix').value = s.orcarouter_prefix || ORCAROUTER_DEFAULTS.prefix;
    $('orcarouter_model_mapping').value = (s.orcarouter_model_mapping === null || s.orcarouter_model_mapping === undefined) ? ORCAROUTER_DEFAULTS.model_mapping : s.orcarouter_model_mapping;
    $('orcarouter_api_key_text').value = s.orcarouter_api_key_text || '';
    updateSiteChip();
  } catch (err) {}
}
$('site').addEventListener('input', updateSiteChip);

/* ---------- 获取分组 ---------- */
let groupDefaultsApplied = false;
async function refreshGroups(errorTargetId) {
  try {
    const resp = await fetch('/api/groups', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(basicConfig())
    });
    const data = await readJson(resp);
    if (!resp.ok) throw new Error(data.error || '获取分组失败');
    groupChoices = Array.isArray(data.items) ? data.items : [];
    if (!groupDefaultsApplied) {
      groupDefaultsApplied = true;
      if (!selectedGroups.gpt.length) {
        let wanted = Array.isArray(data.selected_ids) ? data.selected_ids.map(String) : [];
        if (!wanted.length && data.selected_id) wanted = [String(data.selected_id)];
        selectedGroups.gpt = wanted.slice(0, 2);
      }
    }
    ['gpt', 'hf', 'boh', 'cql', 'freepi', 'orcarouter'].forEach(renderGroupDropdown);
    if (errorTargetId) $(errorTargetId).textContent = '分组已更新（' + groupChoices.length + ' 个）';
  } catch (err) {
    if (errorTargetId) $(errorTargetId).textContent = '获取分组失败: ' + err.message;
  }
}

/* ---------- GPT 账号导入 ---------- */
$('start').addEventListener('click', async () => {
  const payload = {
    ...gptConfig(),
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
    const data = await readJson(resp);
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
  const data = await readJson(resp);
  $('status').textContent = data.status_text || data.status;
  const s = data.summary || {};
  $('summary').innerHTML = `<span class="pill">总计 ${s.total ?? 0}</span><span class="pill ok">成功 ${s.success ?? 0}</span><span class="pill bad">失败 ${s.failed ?? 0}</span>`;
  const rows = (data.items || []).map((item, i) => {
    const cls = item.status === 'failed' || item.status === 'import_failed' ? 'bad' : (item.status === 'skipped' ? 'skip' : 'ok');
    return `<tr><td>${i+1}</td><td>${escapeHtml(item.email)}</td><td class="${cls}">${escapeHtml(item.status_text || item.status)}</td><td>${escapeHtml(item.plan_type || '')}</td><td>${item.account_id || ''}</td><td>${escapeHtml(item.error || '')}</td></tr>`;
  }).join('');
  $('results').innerHTML = rows
    ? `<table><thead><tr><th>#</th><th>邮箱</th><th>状态</th><th>套餐</th><th>账号ID</th><th>错误</th></tr></thead><tbody>${rows}</tbody></table>`
    : '<div class="empty">没有账号记录</div>';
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
    const data = await readJson(resp);
    const items = data.items || [];
    if (!items.length) { $('vault').innerHTML = '<div class="empty">暂无已保存账号</div>'; return; }
    const rows = items.map((item) => `<tr><td><input class="vault-check" type="checkbox" value="${escapeHtml(item.email)}" style="width:auto"></td><td>${escapeHtml(item.email)}</td><td>${escapeHtml(item.last_status || '')}</td><td>${escapeHtml(item.last_plan || '')}</td><td>${escapeHtml(item.last_login_at || '')}</td><td>${escapeHtml(item.last_workspace_name || '')}</td></tr>`).join('');
    $('vault').innerHTML = `<table><thead><tr><th></th><th>邮箱</th><th>上次状态</th><th>套餐</th><th>上次登录</th><th>空间</th></tr></thead><tbody>${rows}</tbody></table>`;
  } catch (err) { $('vault').innerHTML = `<div class="empty">读取账号库失败: ${escapeHtml(err.message)}</div>`; }
}
async function loadAccounts() {
  try {
    const resp = await fetch('/api/accounts', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(basicConfig())
    });
    const data = await readJson(resp);
    if (!resp.ok) throw new Error(data.error || '获取账号列表失败');
    const items = data.items || [];
    if (!items.length) { $('accounts_table').innerHTML = '<div class="empty">sub2api 中没有 OpenAI OAuth 账号</div>'; }
    else {
      const rows = items.map((item) => `<tr><td>${item.id}</td><td>${escapeHtml(item.email)}</td><td>${escapeHtml(item.name)}</td><td>${escapeHtml(item.status)}</td><td class="${item.is_401 ? 'bad' : 'ok'}">${item.is_401 ? '401' : ''}</td><td>${escapeHtml(item.error_message || '')}</td></tr>`).join('');
      $('accounts_table').innerHTML = `<table><thead><tr><th>ID</th><th>邮箱</th><th>名称</th><th>状态</th><th>401</th><th>错误</th></tr></thead><tbody>${rows}</tbody></table>`;
    }
    $('scan_status').textContent = `401 扫描：当前 ${data['401'] || 0} 个 401 账号`;
  } catch (err) { $('accounts_table').innerHTML = `<div class="empty">读取账号列表失败: ${escapeHtml(err.message)}</div>`; }
}
async function loadScanState() {
  try {
    const resp = await fetch('/api/scan401/schedule');
    const data = await readJson(resp);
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

/* ---------- 密钥导入（HF / BOH 共用） ---------- */
const PROVIDERS = {
  hf: {
    text: 'hf_api_key_text', base: 'hf_base_url', prefix: 'hf_prefix', mapping: 'hf_model_mapping',
    importBtn: 'hf_import', fetchBtn: 'hf_fetch_models', checkBalanceBtn: 'hf_check_balance',
    status: 'hf_status', summary: 'hf_summary', results: 'hf_results',
    modelsCard: 'hf_models_card', modelsMeta: 'hf_models_meta', modelsResults: 'hf_models_results', copyBtn: 'hf_copy_models',
    balanceCard: 'hf_balance_card', balanceMeta: 'hf_balance_meta', balanceResults: 'hf_balance_results',
  },
  boh: {
    text: 'boh_api_key_text', base: 'boh_base_url', prefix: 'boh_prefix', mapping: 'boh_model_mapping',
    importBtn: 'boh_import', fetchBtn: 'boh_fetch_models', checkBalanceBtn: 'boh_check_balance',
    status: 'boh_status', summary: 'boh_summary', results: 'boh_results',
    modelsCard: 'boh_models_card', modelsMeta: 'boh_models_meta', modelsResults: 'boh_models_results', copyBtn: 'boh_copy_models',
    balanceCard: 'boh_balance_card', balanceMeta: 'boh_balance_meta', balanceResults: 'boh_balance_results',
  },
  cql: {
    text: 'cql_api_key_text', base: 'cql_base_url', prefix: 'cql_prefix', mapping: 'cql_model_mapping',
    importBtn: 'cql_import', fetchBtn: 'cql_fetch_models',
    status: 'cql_status', summary: 'cql_summary', results: 'cql_results',
    modelsCard: 'cql_models_card', modelsMeta: 'cql_models_meta', modelsResults: 'cql_models_results', copyBtn: 'cql_copy_models',
  },
  freepi: {
    text: 'freepi_api_key_text', base: 'freepi_base_url', prefix: 'freepi_prefix', mapping: 'freepi_model_mapping',
    importBtn: 'freepi_import', fetchBtn: 'freepi_fetch_models',
    status: 'freepi_status', summary: 'freepi_summary', results: 'freepi_results',
    modelsCard: 'freepi_models_card', modelsMeta: 'freepi_models_meta', modelsResults: 'freepi_models_results', copyBtn: 'freepi_copy_models',
  },
  orcarouter: {
    text: 'orcarouter_api_key_text', base: 'orcarouter_base_url', prefix: 'orcarouter_prefix', mapping: 'orcarouter_model_mapping',
    importBtn: 'orcarouter_import', fetchBtn: 'orcarouter_fetch_models',
    status: 'orcarouter_status', summary: 'orcarouter_summary', results: 'orcarouter_results',
    modelsCard: 'orcarouter_models_card', modelsMeta: 'orcarouter_models_meta', modelsResults: 'orcarouter_models_results', copyBtn: 'orcarouter_copy_models',
  },
};
const lastModels = { hf: [], boh: [], cql: [], freepi: [], orcarouter: [] };

function renderProviderResults(kind, data) {
  const cfg = PROVIDERS[kind];
  const s = {total: data.total || 0, created: data.created || 0, updated: data.updated || 0, failed: data.failed || 0};
  $(cfg.status).textContent = '导入完成';
  $(cfg.summary).innerHTML = `<span class="pill">总计 ${s.total}</span><span class="pill ok">新建 ${s.created}</span><span class="pill">已更新 ${s.updated}</span><span class="pill bad">失败 ${s.failed}</span>`;
  const actionText = (item) => {
    if (!item.success) return '失败';
    return item.action === 'updated' ? '已更新（重复 key）' : '已入库';
  };
  const rows = (data.results || []).map((item, i) => {
    const cls = item.success ? (item.action === 'updated' ? 'skip' : 'ok') : 'bad';
    return `<tr><td>${i+1}</td><td>${escapeHtml(item.name)}</td><td class="${cls}">${actionText(item)}</td><td>${item.account_id || ''}</td><td>${escapeHtml(item.error || '')}</td></tr>`;
  }).join('');
  $(cfg.results).innerHTML = rows
    ? `<table><thead><tr><th>#</th><th>账号名称</th><th>状态</th><th>账号ID</th><th>错误</th></tr></thead><tbody>${rows}</tbody></table>`
    : '<div class="empty">没有账号记录</div>';
  if (data.warnings && data.warnings.length) {
    $(cfg.results).insertAdjacentHTML('beforeend', `<div class="hint">已跳过：${escapeHtml(data.warnings.join('；'))}</div>`);
  }
  // 导入成功的 key 自动从输入框清除，只保留失败的行以便重试
  if (data.remaining_text !== undefined) {
    $(cfg.text).value = data.remaining_text;
  }
}

Object.keys(PROVIDERS).forEach((kind) => {
  const cfg = PROVIDERS[kind];
  $(cfg.importBtn).addEventListener('click', async () => {
    const text = $(cfg.text).value.trim();
    if (!text) { alert('请先粘贴 API Key，每行一个'); return; }
    if (!$(cfg.base).value.trim()) { alert('请先填写 base_url'); return; }
    $(cfg.importBtn).disabled = true;
    $(cfg.status).textContent = '正在导入…';
    try {
      await saveSettings();
      const resp = await fetch('/api/apikey-accounts', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(providerConfig(kind))
      });
      const data = await readJson(resp);
      if (!resp.ok) throw new Error(data.error || '导入失败');
      renderProviderResults(kind, data);
    } catch (err) {
      $(cfg.status).textContent = '错误: ' + err.message;
      $(cfg.results).innerHTML = `<div class="empty">${escapeHtml(err.message)}</div>`;
      $(cfg.summary).innerHTML = '';
    } finally { $(cfg.importBtn).disabled = false; }
  });
  $(cfg.fetchBtn).addEventListener('click', async () => {
    const baseUrl = $(cfg.base).value.trim();
    if (!baseUrl) { alert('请先填写 base_url'); return; }
    $(cfg.fetchBtn).disabled = true;
    $(cfg.modelsMeta).textContent = '获取中…';
    $(cfg.modelsCard).hidden = false;
    try {
      const resp = await fetch('/api/apikey-models', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({api_key_base_url: baseUrl, api_key_text: $(cfg.text).value, proxy: $('proxy').value.trim()})
      });
      const data = await readJson(resp);
      if (!resp.ok) throw new Error(data.error || '获取失败');
      const models = data.models || [];
      lastModels[kind] = models.map((m) => m.id);
      $(cfg.modelsMeta).textContent = `${models.length} 个模型` + (data.url ? ` · ${data.url}` : '');
      if (!models.length) {
        $(cfg.modelsResults).innerHTML = '<div class="empty">网关返回了空模型列表</div>';
        return;
      }
      const rows = models.map((m, i) => {
        const proto = (m.protocols || []).join(', ');
        return `<tr><td>${i+1}</td><td><code>${escapeHtml(m.id)}</code></td><td>${escapeHtml(m.name || '')}</td><td>${escapeHtml(proto)}</td></tr>`;
      }).join('');
      $(cfg.modelsResults).innerHTML = `<table><thead><tr><th>#</th><th>模型 ID</th><th>名称</th><th>协议</th></tr></thead><tbody>${rows}</tbody></table>`;
    } catch (err) {
      $(cfg.modelsMeta).textContent = '错误';
      $(cfg.modelsResults).innerHTML = `<div class="empty">${escapeHtml(err.message)}</div>`;
    } finally { $(cfg.fetchBtn).disabled = false; }
  });
  $(cfg.copyBtn).addEventListener('click', async () => {
    const ids = lastModels[kind] || [];
    if (!ids.length) { alert('还没有模型列表'); return; }
    try {
      await navigator.clipboard.writeText(ids.join('\n'));
      $(cfg.copyBtn).textContent = '已复制';
      setTimeout(() => { $(cfg.copyBtn).textContent = '复制模型 ID'; }, 1500);
    } catch (err) { $(cfg.modelsMeta).textContent = '复制失败: ' + err.message; }
  });
});

/* ---------- 余额查询（HF / BOH 共用） ---------- */
function formatBohriumCredit(item) {
  const raw = item.raw || {};
  const balance = item.balance ?? raw.balance;
  const cny = item.balance_cny ?? raw.balance_cny;
  const currency = item.currency ?? raw.currency ?? '';
  const photon = item.photon ?? raw.photon;
  const parts = [];
  if (balance !== undefined) parts.push(`${balance}${currency ? ' ' + currency : ''}`);
  if (cny !== undefined && String(cny) !== String(balance)) parts.push(`≈ ${cny} CNY`);
  if (photon !== undefined) parts.push(`光子 ${photon}`);
  return parts.length ? parts.join(' · ') : JSON.stringify(raw);
}
function formatHuggingFaceCredit(item) {
  const raw = item.raw || {};
  const currency = item.currency || raw.currency || 'USD';
  const balance = item.balance ?? raw.balanceUsd ?? raw.balance_usd ?? raw.balance ?? raw.remaining ?? raw.amount;
  if (balance !== undefined && balance !== null) {
    return `${balance} ${currency}`;
  }
  const credits = raw.credits;
  if (typeof credits === 'number') return String(credits);
  if (credits && typeof credits === 'object') {
    const amount = credits.amount ?? credits.balance ?? credits.remaining;
    if (amount !== undefined) return `${amount}${credits.currency ? ' ' + credits.currency : ''}`;
  }
  return raw && Object.keys(raw).length ? JSON.stringify(raw) : '';
}
function formatCredit(item) {
  if (item.kind === 'boh') {
    return formatBohriumCredit(item);
  }
  return formatHuggingFaceCredit(item);
}
Object.keys(PROVIDERS).forEach((kind) => {
  const cfg = PROVIDERS[kind];
  if (!cfg.checkBalanceBtn) return; // CQL 没有余额接口
  $(cfg.checkBalanceBtn).addEventListener('click', async () => {
    const text = $(cfg.text).value.trim();
    if (!text) { alert('请先粘贴 API Key，每行一个'); return; }
    $(cfg.checkBalanceBtn).disabled = true;
    $(cfg.balanceMeta).textContent = '查询中…';
    $(cfg.balanceCard).hidden = false;
    try {
      const resp = await fetch('/api/apikey-balance', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({
          api_key_kind: kind,
          api_key_base_url: $(cfg.base).value.trim(),
          api_key_text: text,
          proxy: $('proxy').value.trim(),
        })
      });
      const data = await readJson(resp);
      if (!resp.ok) throw new Error(data.error || '查询失败');
      const items = data.items || [];
      const okCount = items.filter((item) => item.ok).length;
      $(cfg.balanceMeta).textContent = `${items.length} 个 key，成功 ${okCount}，失败 ${items.length - okCount}`;
      const rows = items.map((item, i) => {
        const short = item.key.length > 18 ? item.key.slice(0, 10) + '…' + item.key.slice(-4) : item.key;
        const credit = item.ok ? formatCredit(item) : '';
        return `<tr><td>${i+1}</td><td>${escapeHtml(short)}</td><td class="${item.ok ? 'ok' : 'bad'}">${item.ok ? '有效' : '失败'}</td><td>${escapeHtml(credit)}</td><td>${escapeHtml(item.error || '')}</td></tr>`;
      }).join('');
      $(cfg.balanceResults).innerHTML = rows
        ? `<table><thead><tr><th>#</th><th>Key</th><th>状态</th><th>余额</th><th>错误</th></tr></thead><tbody>${rows}</tbody></table>`
        : '<div class="empty">没有结果</div>';
    } catch (err) {
      $(cfg.balanceMeta).textContent = '错误';
      $(cfg.balanceResults).innerHTML = `<div class="empty">${escapeHtml(err.message)}</div>`;
    } finally { $(cfg.checkBalanceBtn).disabled = false; }
  });
});

/* ---------- 已入库 Key 余额查询与一键删除 ---------- */
const importedKeyState = { items: [], byKind: { hf: [], boh: [] } };

function importedStatusText(item) {
  switch (item.status) {
    case 'usable': return '可用';
    case 'low': return '不足';
    case 'empty': return '无余额';
    case 'error': return '查询失败';
    case 'no_key': return '缺少明文 Key';
    case 'no_balance': return '无余额接口';
    case 'unknown_provider': return '未知供应商';
    default: return item.status || '';
  }
}
function importedStatusClass(item) {
  if (item.status === 'usable') return 'ok';
  if (item.status === 'low' || item.status === 'empty' || item.status === 'error') return 'bad';
  return 'skip';
}
function isLowOrEmpty(item) {
  return item.ok === false && (item.status === 'no_key' || item.status === 'no_balance' || item.status === 'unknown_provider')
    ? false
    : (item.status === 'low' || item.status === 'empty');
}
function renderImportedKeys(kind) {
  const items = importedKeyState.byKind[kind] || [];
  const metaId = kind + '_imported_meta';
  const resultsId = kind + '_imported_results';
  if (!items.length) {
    $(resultsId).innerHTML = `<div class="empty">${escapeHtml($(metaId).textContent)}</div>`;
    return;
  }
  const removable = items.filter(isLowOrEmpty);
  $(metaId).textContent = `${items.length} 个已入库 key，其中无可再调用 ${items.filter((i) => i.status === 'empty').length}，余额不足 ${items.filter((i) => i.status === 'low').length}`;
  const rows = items.map((item) => {
    const cls = importedStatusClass(item);
    const bal = item.ok ? formatImportedBalance(item) : '';
    const disabledDel = item.status === 'no_key' ? ' disabled title="本地没有明文 key，无法查询"' : '';
    return `<tr>
      <td><input type="checkbox" class="imported-check" data-kind="${kind}" value="${item.account_id}" ${isLowOrEmpty(item) ? 'checked' : ''} ${item.account_id === null || item.account_id === undefined ? 'disabled' : ''}></td>
      <td>${escapeHtml(String(item.account_id ?? ''))}</td>
      <td>${escapeHtml(item.name || '')}</td>
      <td><code>${escapeHtml(item.masked_key || '—')}</code></td>
      <td class="${cls}">${escapeHtml(importedStatusText(item))}</td>
      <td>${escapeHtml(bal)}</td>
      <td>${escapeHtml(item.error || '')}</td>
      <td><button type="button" class="btn ghost btn-sm imported-delete-one" data-kind="${kind}" data-id="${item.account_id}"${disabledDel}>删除</button></td>
    </tr>`;
  }).join('');
  $(resultsId).innerHTML = `<table><thead><tr><th></th><th>ID</th><th>名称</th><th>Key</th><th>状态</th><th>余额</th><th>错误</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
}
function formatImportedBalance(item) {
  if (item.kind === 'boh' || (item.kind !== 'hf' && (item.balance !== undefined || item.photon !== undefined))) {
    return formatBohriumCredit(item);
  }
  if (item.kind === 'hf') {
    return formatHuggingFaceCredit(item);
  }
  return String(item.amount ?? '');
}
async function refreshImportedKeys(kind, { sync = true, announce = true } = {}) {
  const metaId = kind + '_imported_meta';
  const resultsId = kind + '_imported_results';
  const btn = $(kind + '_imported_refresh');
  btn.disabled = true;
  $(metaId).textContent = '查询中…';
  try {
    const resp = await fetch('/api/imported-keys/balance', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({...basicConfig(), sync, api_key_kind: kind, async: true, min_balance: 0.01})
    });
    const data = await readJson(resp);
    if (!resp.ok) throw new Error(data.error || '查询失败');
    let items = data.items;
    if (data.job_id) {
      items = await pollBalanceJob(data.job_id, metaId);
    }
    const all = items || [];
    importedKeyState.items = all;
    importedKeyState.byKind[kind] = all.filter((item) => {
      const prov = (item.kind || '').toLowerCase();
      if (prov === 'hf' || prov === 'boh') return prov === kind;
      return true; // 未知供应商：两个页签都显示，便于删除
    });
    renderImportedKeys(kind);
    if (announce) {
      const warnings = (data.warnings || []).join('；');
      if (warnings) $(resultsId).insertAdjacentHTML('afterbegin', `<div class="hint" style="margin:0 0 10px">${escapeHtml(warnings)}</div>`);
    }
  } catch (err) {
    $(metaId).textContent = '查询失败: ' + err.message;
    $(resultsId).innerHTML = `<div class="empty">${escapeHtml(err.message)}</div>`;
  } finally { btn.disabled = false; }
}
async function pollBalanceJob(jobId, metaId) {
  for (;;) {
    await new Promise((resolve) => setTimeout(resolve, 800));
    const resp = await fetch('/api/imported-keys/balance-job/' + encodeURIComponent(jobId));
    const data = await readJson(resp);
    if (!resp.ok) throw new Error(data.error || '查询任务失败');
    $(metaId).textContent = `查询中… ${data.done || 0}/${data.total || 0}`;
    if (data.status === 'done') return data.items || [];
    if (data.status === 'error') throw new Error(data.error || '查询任务失败');
  }
}
async function deleteImportedKeys(kind, accountIds) {
  if (!accountIds.length) return;
  const resp = await fetch('/api/imported-keys/delete', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({...basicConfig(), account_ids: accountIds})
  });
  const data = await readJson(resp);
  if (!resp.ok) throw new Error(data.error || '删除失败');
  return data;
}
Object.keys({ hf: 1, boh: 1 }).forEach((kind) => {
  $(kind + '_imported_refresh').addEventListener('click', () => refreshImportedKeys(kind));
  $(kind + '_imported_delete_low').addEventListener('click', async () => {
    const items = importedKeyState.byKind[kind] || [];
    const targets = items.filter(isLowOrEmpty);
    if (!targets.length) { alert('当前没有「无余额 / 余额不足」的 key 可删除'); return; }
    const names = targets.slice(0, 5).map((i) => `${i.name} (${i.masked_key || i.account_id})`).join('\n');
    if (!confirm(`将删除 ${targets.length} 个无余额或余额不足以再调用一次的 key：\n${names}${targets.length > 5 ? '\n…' : ''}\n\n确定继续？`)) return;
    const btn = $(kind + '_imported_delete_low');
    btn.disabled = true;
    try {
      const data = await deleteImportedKeys(kind, targets.map((i) => i.account_id));
      const msg = `已删除 ${(data.deleted || []).length} 个${(data.failed || []).length ? `，失败 ${data.failed.length} 个：${data.failed.map((f) => f.account_id + ' ' + f.error).join('; ')}` : ''}`;
      await refreshImportedKeys(kind, { sync: false, announce: false });
      $(kind + '_imported_meta').textContent = msg;
    } catch (err) {
      alert('删除失败: ' + err.message);
    } finally { btn.disabled = false; }
  });
  // 行内删除 + 勾选状态
  $(kind + '_imported_results').addEventListener('click', async (event) => {
    const btn = event.target.closest('.imported-delete-one');
    if (!btn) return;
    const accountId = btn.dataset.id;
    if (!accountId) return;
    if (!confirm(`确定删除账号 ${accountId}？`)) return;
    btn.disabled = true;
    try {
      await deleteImportedKeys(kind, [accountId]);
      await refreshImportedKeys(kind, { sync: false, announce: false });
    } catch (err) {
      alert('删除失败: ' + err.message);
      btn.disabled = false;
    }
  });
});

/* ---------- 事件绑定 ---------- */
$('load_groups').addEventListener('click', () => refreshGroups('status'));
$('load_hf_groups').addEventListener('click', () => refreshGroups('hf_status'));
$('load_boh_groups').addEventListener('click', () => refreshGroups('boh_status'));
$('load_cql_groups').addEventListener('click', () => refreshGroups('cql_status'));
$('load_freepi_groups').addEventListener('click', () => refreshGroups('freepi_status'));
$('load_orcarouter_groups').addEventListener('click', () => refreshGroups('orcarouter_status'));
$('refresh_accounts').addEventListener('click', loadAccounts);
$('save_settings').addEventListener('click', async () => {
  try { await saveSettings(); $('save_status').textContent = '已保存到服务器本地 ' + new Date().toLocaleTimeString(); }
  catch (err) { $('save_status').textContent = '保存失败: ' + err.message; }
});
let draftTimer = null;
function scheduleSave() {
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => { saveSettings().catch(() => {}); }, 700);
}
['accounts', 'hf_api_key_text', 'boh_api_key_text', 'cql_api_key_text', 'freepi_api_key_text', 'orcarouter_api_key_text'].forEach((id) => $(id).addEventListener('input', scheduleSave));
['hf_base_url', 'hf_prefix', 'hf_model_mapping', 'boh_base_url', 'boh_prefix', 'boh_model_mapping', 'cql_base_url', 'cql_prefix', 'cql_model_mapping', 'freepi_base_url', 'freepi_prefix', 'freepi_model_mapping', 'freepi_responses_mode', 'orcarouter_base_url', 'orcarouter_prefix', 'orcarouter_model_mapping'].forEach((id) => $(id).addEventListener('change', scheduleSave));
$('auto_scan').addEventListener('change', updateScanSchedule);
$('scan_interval').addEventListener('change', updateScanSchedule);
$('scan401').addEventListener('click', async () => {
  $('scan_status').textContent = '401 扫描中…';
  try {
    await saveSettings();
    const resp = await fetch('/api/scan401', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...gptConfig(), all_workspaces: $('all_workspaces').checked, skip_personal: $('skip_personal').checked, concurrency: 1})
    });
    const data = await readJson(resp);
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
        ...gptConfig(),
        emails,
        update_existing: $('update_existing').checked,
        all_workspaces: $('all_workspaces').checked,
        skip_personal: $('skip_personal').checked,
        concurrency: Number($('concurrency').value || 1),
      }),
    });
    const data = await readJson(resp);
    if (!resp.ok) throw new Error(data.error || '提交失败');
    jobId = data.job_id;
    poll();
  } catch (err) {
    $('status').textContent = '错误: ' + err.message;
  } finally { $('relogin').disabled = false; }
});
async function initConsole() {
  await loadSettings();
  await refreshGroups(null);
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
        model_mapping=payload.get("model_mapping") if payload.get("model_mapping") is not None else cfg.get("model_mapping", ""),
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
    keys = (
        "site", "admin_key", "admin_email", "admin_password", "group_id", "group_ids", "group_name",
        "proxy", "concurrency", "model_mapping",
        "hf_base_url", "hf_prefix", "hf_model_mapping", "hf_group_id",
        "boh_base_url", "boh_prefix", "boh_model_mapping", "boh_group_id",
        "cql_base_url", "cql_prefix", "cql_model_mapping", "cql_group_id",
        "freepi_base_url", "freepi_prefix", "freepi_model_mapping", "freepi_group_id",
        "freepi_responses_mode",
        "orcarouter_base_url", "orcarouter_prefix", "orcarouter_model_mapping", "orcarouter_group_id",
        "api_key_base_url", "api_key_platform", "api_key_group_id", "api_key_prefix",
    )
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


def _settings_view(cfg: dict) -> dict:
    """组装 GET / POST /api/settings 返回的 settings（含草稿文本）。"""
    settings = settings_store.safe_view(cfg)
    settings["accounts_text"] = settings_store.load_draft(cfg)
    settings["hf_api_key_text"] = settings_store.load_hf_draft(cfg)
    boh_text = settings_store.load_boh_draft(cfg)
    if not boh_text:
        # 兼容旧版：首次打开时把旧的 apikeys-draft.txt 迁移显示到 BOH 页签。
        boh_text = settings_store.load_api_key_draft(cfg)
    settings["boh_api_key_text"] = boh_text
    settings["cql_api_key_text"] = settings_store.load_cql_draft(cfg)
    settings["freepi_api_key_text"] = settings_store.load_freepi_draft(cfg)
    settings["orcarouter_api_key_text"] = settings_store.load_orcarouter_draft(cfg)
    return settings


def _vault_path(cfg: dict) -> str:
    return cfg.get("vault_path") or core.default_vault_path()


def _apikey_store_path(cfg: dict) -> str:
    return str(apikey_vault.path_for(_vault_path(cfg)))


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
        "api_keys": [],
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
            job["api_keys"] = list(getattr(args, "api_keys", []) or [])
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
        # HEAD 请求只需要头部；健康检查/探针常用 HEAD，直接 501 会误报故障。
        if not getattr(self, "_head_only", False):
            self.wfile.write(body)

    def do_HEAD(self):
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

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
            self._json(200, {"settings": _settings_view(self.server.cfg)})  # type: ignore[attr-defined]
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
        if path.startswith("/api/imported-keys/balance-job/"):
            job_id = path.rsplit("/", 1)[-1]
            with BALANCE_JOBS_LOCK:
                job = BALANCE_JOBS.get(job_id)
                if not job:
                    self._json(404, {"error": "balance job not found"})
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
            draft_keys = ("accounts_text", "hf_api_key_text", "boh_api_key_text", "cql_api_key_text", "freepi_api_key_text", "orcarouter_api_key_text", "api_key_text")
            setting_payload = {key: value for key, value in payload.items() if key not in draft_keys}
            settings_store.save(self.server.cfg, setting_payload)  # type: ignore[attr-defined]
            if "accounts_text" in payload:
                settings_store.save_draft(self.server.cfg, payload.get("accounts_text", ""))  # type: ignore[attr-defined]
            if "hf_api_key_text" in payload:
                settings_store.save_hf_draft(self.server.cfg, payload.get("hf_api_key_text", ""))  # type: ignore[attr-defined]
            if "boh_api_key_text" in payload:
                settings_store.save_boh_draft(self.server.cfg, payload.get("boh_api_key_text", ""))  # type: ignore[attr-defined]
            if "cql_api_key_text" in payload:
                settings_store.save_cql_draft(self.server.cfg, payload.get("cql_api_key_text", ""))  # type: ignore[attr-defined]
            if "freepi_api_key_text" in payload:
                settings_store.save_freepi_draft(self.server.cfg, payload.get("freepi_api_key_text", ""))  # type: ignore[attr-defined]
            if "orcarouter_api_key_text" in payload:
                settings_store.save_orcarouter_draft(self.server.cfg, payload.get("orcarouter_api_key_text", ""))  # type: ignore[attr-defined]
            if "api_key_text" in payload:
                settings_store.save_api_key_draft(self.server.cfg, payload.get("api_key_text", ""))  # type: ignore[attr-defined]
            self._json(200, {"settings": _settings_view(self.server.cfg)})  # type: ignore[attr-defined]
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

        if path == "/api/apikey-models":
            try:
                base_url = str(payload.get("api_key_base_url") or self.server.cfg.get("api_key_base_url") or "").strip()  # type: ignore[attr-defined]
                if not base_url:
                    self._json(400, {"error": "请先填写 base_url"})
                    return
                keys, _ = core.parse_api_key_lines(payload.get("api_key_text") or "")
                result = core.fetch_supported_models(
                    base_url,
                    api_key=keys[0] if keys else "",
                    proxy=str(payload.get("proxy") or ""),
                )
                if not result.get("ok"):
                    self._json(502, {"error": result.get("error") or "获取模型列表失败", "url": result.get("url", "")})
                    return
                self._json(200, {
                    "models": result.get("models", []),
                    "total": len(result.get("models", [])),
                    "url": result.get("url", ""),
                })
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return

        if path == "/api/apikey-balance":
            try:
                keys, _ = core.parse_api_key_lines(payload.get("api_key_text") or "")
                if not keys:
                    self._json(400, {"error": "没有可查询的 API Key"})
                    return
                kind = str(payload.get("api_key_kind") or "hf").strip().lower()
                base_url = str(payload.get("api_key_base_url") or "").strip()
                proxy = str(payload.get("proxy") or "")
                items = [
                    core.query_api_key_balance(kind, key, base_url=base_url, proxy=proxy)
                    for key in keys
                ]
                self._json(200, {"items": items})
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

        if path == "/api/apikey-accounts":
            try:
                base_url = str(payload.get("api_key_base_url") or self.server.cfg.get("api_key_base_url") or "").strip()  # type: ignore[attr-defined]
                if not base_url:
                    self._json(400, {"error": "请填写 API Key 账号的 base_url"})
                    return
                keys, errors = core.parse_api_key_lines(payload.get("api_key_text") or "")
                if not keys:
                    self._json(400, {"error": "没有可导入的 API Key" + ("：" + "；".join(errors[:3]) if errors else "")})
                    return
                try:
                    # API Key 标签页有自己的映射框（api_key_model_mapping）；
                    # 前端会同时带上账号导入页的 model_mapping，优先用前者。
                    raw_mapping = payload.get("api_key_model_mapping")
                    if raw_mapping is None:
                        raw_mapping = payload.get("model_mapping")
                    model_mapping = core.parse_model_mapping(raw_mapping or "")
                except ValueError as exc:
                    self._json(400, {"error": f"模型映射格式错误：{exc}"})
                    return
                raw_group = payload.get("api_key_group_id") or _group_id_string(payload, self.server.cfg)  # type: ignore[attr-defined]
                group_ids = [int(x.strip()) for x in str(raw_group).split(",") if str(x).strip()]
                kind = str(payload.get("api_key_kind") or "").strip().lower()
                if kind not in ("hf", "boh", "cql", "freepi", "orcarouter"):
                    if "huggingface" in base_url.lower():
                        kind = "hf"
                    elif "cql.ca" in base_url.lower():
                        kind = "cql"
                    elif "freepi.ai" in base_url.lower():
                        kind = "freepi"
                    elif "orcarouter.ai" in base_url.lower():
                        kind = "orcarouter"
                    else:
                        kind = "boh"
                raw_responses_mode = payload.get("api_key_responses_mode")
                default_mode = "auto" if kind == "freepi" else "force_chat_completions"
                responses_mode = core.normalize_api_key_responses_mode(raw_responses_mode, default=default_mode)
                payloads = core.build_api_key_accounts(
                    keys,
                    base_url,
                    platform=str(payload.get("api_key_platform") or "openai").strip() or "openai",
                    name_prefix=payload.get("api_key_prefix") or "",
                    group_ids=group_ids,
                    model_mapping=model_mapping,
                    priority=int(self.server.cfg.get("priority", 1) or 1),  # type: ignore[attr-defined]
                    concurrency=int(payload.get("concurrency") or self.server.cfg.get("concurrency", 10) or 10),  # type: ignore[attr-defined]
                    responses_mode=responses_mode,
                )
                if not group_ids:
                    group_ids = core.resolve_group_ids(_admin_from_values(payload, self.server.cfg), [], payload.get("group_name") or "")  # type: ignore[attr-defined]
                    for item in payloads:
                        item["group_ids"] = group_ids
                store_path = _apikey_store_path(self.server.cfg)  # type: ignore[attr-defined]
                legacy_ids = apikey_vault.account_ids_map(store_path)
                response = _admin_from_values(payload, self.server.cfg).import_api_key_accounts_dedup(payloads, legacy_account_ids=legacy_ids)  # type: ignore[attr-defined]
                results = [
                    {
                        "name": item.get("name", ""),
                        "success": bool(item.get("success")),
                        "action": item.get("action", ""),
                        "error": item.get("error", ""),
                        "account_id": item.get("account_id"),
                    }
                    for item in (response.get("results") or [])
                ]
                # 保存成功导入的明文 key 到本地密钥库（供已入库 key 余额查询 / 去重）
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
                vault_entries = []
                for item_payload in payloads:
                    credentials = item_payload.get("credentials") or {}
                    api_key = str(credentials.get("api_key") or "")
                    key_hash = core.api_key_fingerprint(api_key)
                    if key_hash not in ids_by_hash:
                        continue
                    ids = ids_by_hash[key_hash]
                    entry: dict = {
                        "api_key": api_key,
                        "base_url": credentials.get("base_url") or "",
                        "name": name_by_hash.get(key_hash) or item_payload.get("name") or "",
                    }
                    if ids:
                        entry["account_ids"] = ids
                        entry["account_id"] = ids[0]
                    vault_entries.append(entry)
                if vault_entries:
                    apikey_vault.upsert(store_path, vault_entries)
                # 导入成功的 key 从输入框清除，只保留失败的行以便重试
                failed_hashes = {
                    str(item.get("key_hash") or "")
                    for item in (response.get("results") or [])
                    if not item.get("success") and item.get("key_hash")
                }
                remaining_text = core.remaining_api_key_text(payload.get("api_key_text") or "", failed_hashes)
                kind = str(payload.get("api_key_kind") or "").strip().lower()
                if kind not in ("hf", "boh", "cql", "freepi", "orcarouter"):
                    if "huggingface" in base_url.lower():
                        kind = "hf"
                    elif "cql.ca" in base_url.lower():
                        kind = "cql"
                    elif "freepi.ai" in base_url.lower():
                        kind = "freepi"
                    elif "orcarouter.ai" in base_url.lower():
                        kind = "orcarouter"
                    else:
                        kind = "boh"
                if kind == "hf":
                    settings_store.save_hf_draft(self.server.cfg, remaining_text)  # type: ignore[attr-defined]
                elif kind == "cql":
                    settings_store.save_cql_draft(self.server.cfg, remaining_text)  # type: ignore[attr-defined]
                elif kind == "freepi":
                    settings_store.save_freepi_draft(self.server.cfg, remaining_text)  # type: ignore[attr-defined]
                elif kind == "orcarouter":
                    settings_store.save_orcarouter_draft(self.server.cfg, remaining_text)  # type: ignore[attr-defined]
                else:
                    settings_store.save_boh_draft(self.server.cfg, remaining_text)  # type: ignore[attr-defined]
                self._json(200, {
                    "total": len(payloads),
                    "success": int(response.get("success") or 0),
                    "failed": int(response.get("failed") or 0),
                    "created": int(response.get("created") or 0),
                    "updated": int(response.get("updated") or 0),
                    "responses_mode": responses_mode,
                    "results": results,
                    "warnings": errors,
                    "remaining_text": remaining_text,
                })
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return

        if path == "/api/imported-keys/list":
            try:
                _persist_settings(self.server.cfg, payload)  # type: ignore[attr-defined]
                admin = _admin_from_values(payload, self.server.cfg)
                store_path = _apikey_store_path(self.server.cfg)  # type: ignore[attr-defined]
                if payload.get("sync"):
                    core.sync_api_key_store(admin, store_path)
                inventory = core.build_imported_key_inventory(admin, store_path)
                items = [
                    {key: value for key, value in item.items() if key != "api_key"}
                    for item in inventory.get("items", [])
                ]
                self._json(200, {"items": items, "warnings": inventory.get("warnings", [])})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return

        if path == "/api/imported-keys/sync":
            try:
                _persist_settings(self.server.cfg, payload)  # type: ignore[attr-defined]
                admin = _admin_from_values(payload, self.server.cfg)
                store_path = _apikey_store_path(self.server.cfg)  # type: ignore[attr-defined]
                result = core.sync_api_key_store(admin, store_path)
                self._json(200, result)
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return

        if path == "/api/imported-keys/balance":
            try:
                _persist_settings(self.server.cfg, payload)  # type: ignore[attr-defined]
                admin = _admin_from_values(payload, self.server.cfg)
                store_path = _apikey_store_path(self.server.cfg)  # type: ignore[attr-defined]
                sync_warnings: list[str] = []
                if payload.get("sync"):
                    sync_result = core.sync_api_key_store(admin, store_path)
                    sync_warnings = list(sync_result.get("warnings") or [])
                inventory = core.build_imported_key_inventory(admin, store_path)
                proxy = str(payload.get("proxy") or self.server.cfg.get("proxy") or "")  # type: ignore[attr-defined]
                try:
                    min_balance = float(payload.get("min_balance")) if payload.get("min_balance") not in (None, "") else core.DEFAULT_MIN_BALANCE
                except (TypeError, ValueError):
                    min_balance = core.DEFAULT_MIN_BALANCE
                items = inventory.get("items", [])
                # 可选按供应商过滤，避免 1900+ 个账号时两个页签都查一遍
                kind_filter = str(payload.get("api_key_kind") or "").strip().lower()
                if kind_filter in ("hf", "boh"):
                    items = [item for item in items if (item.get("base_url_provider") or "") in (kind_filter, "")]

                def do_query(progress=None):
                    return core.query_imported_key_balances(
                        items, proxy=proxy, min_balance=min_balance, progress=progress,
                    )

                warnings = sync_warnings + list(inventory.get("warnings", []))
                if payload.get("async"):
                    job_id = uuid.uuid4().hex
                    job = {
                        "id": job_id,
                        "status": "running",
                        "done": 0,
                        "total": len(items),
                        "items": [],
                        "warnings": warnings,
                        "min_balance": min_balance,
                    }
                    with BALANCE_JOBS_LOCK:
                        BALANCE_JOBS[job_id] = job
                        # 只保留最近 10 个任务
                        for stale in list(BALANCE_JOBS)[:-10]:
                            BALANCE_JOBS.pop(stale, None)

                    def _progress(done, total):
                        with BALANCE_JOBS_LOCK:
                            job["done"] = done
                            job["total"] = total

                    def _run():
                        try:
                            results = do_query(_progress)
                            with BALANCE_JOBS_LOCK:
                                job["items"] = results
                                job["done"] = len(results)
                                job["status"] = "done"
                        except Exception as exc:  # noqa: BLE001
                            with BALANCE_JOBS_LOCK:
                                job["status"] = "error"
                                job["error"] = str(exc)

                    threading.Thread(target=_run, daemon=True).start()
                    self._json(200, {
                        "job_id": job_id,
                        "total": len(items),
                        "min_balance": min_balance,
                        "warnings": warnings,
                    })
                    return

                results = do_query()
                self._json(200, {
                    "items": results,
                    "total": len(results),
                    "min_balance": min_balance,
                    "warnings": warnings,
                })
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": str(exc)})
            return

        if path == "/api/imported-keys/delete":
            try:
                _persist_settings(self.server.cfg, payload)  # type: ignore[attr-defined]
                raw_ids = payload.get("account_ids") or []
                account_ids: list[int] = []
                for value in raw_ids:
                    try:
                        account_ids.append(int(value))
                    except (TypeError, ValueError):
                        continue
                if not account_ids:
                    self._json(400, {"error": "缺少要删除的 account_ids"})
                    return
                admin = _admin_from_values(payload, self.server.cfg)
                store_path = _apikey_store_path(self.server.cfg)  # type: ignore[attr-defined]
                result = core.delete_api_key_accounts(admin, account_ids, store_path=store_path)
                self._json(200, result)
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
        try:
            core.parse_model_mapping(payload.get("model_mapping") or "")
        except ValueError as exc:
            self._json(400, {"error": f"模型映射格式错误：{exc}"})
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
