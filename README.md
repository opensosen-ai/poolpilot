# PoolPilot

**ChatGPT 账号批量接入 sub2api 的 Web 号池管理工具。**

PoolPilot 只提供 Web 控制台：在浏览器里填写 sub2api 地址和管理员凭据，导入账号、选择分组、管理账号库、扫描 401，配置会自动保存到本地。

---

## 功能

- **批量导入**：`邮箱----密码----2FA密钥` 一行一个账号，自动换取 OpenAI OAuth token 并写入 sub2api
- **Team 多空间**：一个账号下的个人空间、多个 Team 空间分别生成独立 sub2api 账号
- **只导入空间账号**：跳过个人空间，只保留 Team/组织空间
- **分组下拉**：一键获取 sub2api 当前全部分组，直接选择导入目标
- **账号列表**：查看 sub2api 当前 OpenAI OAuth 账号、状态和 401 错误
- **本地账号库**：自动保存导入过的账号，一键重新登录
- **401 巡检**：扫描 401 账号并从账号库匹配凭据重登，支持定时扫描
- **配置持久化**：站点、管理员凭据、分组、代理等保存在 `data/web-settings.json`
- **代理支持**：全局代理、每账号代理、代理池

---

## Docker 部署

```bash
git clone https://github.com/opensosen-ai/poolpilot.git
cd poolpilot

mkdir -p data

docker compose up -d --build
```

访问：

```text
http://127.0.0.1:8901
```

首次打开后，在页面填写：

- sub2api 地址
- 管理员 API Key，或管理员邮箱 + 密码
- 导入分组
- 代理、并发

点 **“保存配置到本地”**，配置会写入容器的 `data/web-settings.json`，下次打开自动恢复。

> 服务默认监听容器内 `0.0.0.0:8901`，建议通过 Caddy/Nginx 反向代理到 HTTPS 域名。

### 升级

```bash
docker compose up -d --build
```

`data/` 是宿主机目录，升级镜像不会清空数据。不要执行 `rm -rf data` 或手工删除其中的文件；`data/web-settings.json`、`data/accounts-draft.txt`、`data/accounts-vault.json` 都是持久化数据。

### 反向代理

`deploy/Caddyfile.example` 提供了 Caddy 示例：

- 自动 HTTPS
- Basic Auth（可选）
- HSTS
- 反向代理到 `poolpilot-app:8901`

---

## Web 控制台功能

### 1. 获取分组

点击 **“获取分组”** 后，PoolPilot 会使用当前页面填写的站点和管理员凭据实时请求 sub2api，不会使用旧缓存。

### 2. 导入账号

账号格式：

```text
user1@example.com----password123----JBSWY3DPEHPK3PXP
user2@example.com----password456----JBSWY3DPEHPK3PXP----http://user:pass@1.2.3.4:8080
```

- 分隔符支持 `----` 或 `|`
- 第 3 列是 2FA 长期密钥（base32）或 `otpauth://` 链接
- 第 4 列可选，单独指定代理
- 密码包含连续 4 个以上短横线时，请改用 `|`

账号输入框的内容会自动保存到服务器本地的 `data/accounts-draft.txt`，刷新页面或重启容器不会丢失。

### 3. Team 多空间

勾选 **“Team 账号导入所有空间”**：

- 读取账号下的全部 workspace
- 每个 workspace 生成独立 sub2api 账号
- 名称自动带上空间名，如 `user@example.com [Team A]`
- `extra.workspace_id` / `extra.workspace_name` / `extra.workspace_kind` 记录空间信息

如果只导入 Team/组织空间，勾选 **“只导入空间账号（跳过个人空间）”**。

### 4. 账号库与一键重登

每次提交过的账号会保存到 `data/accounts-vault.json`（权限 600）。

页面下方的“已登录账号”列表支持：

- 勾选账号
- 点 **“重新登录选中账号”**
- 自动使用保存的密码和 2FA，无需重新粘贴

### 5. 401 巡检

- **扫描并重登 401 账号**：扫描 sub2api 中 401 的 OpenAI OAuth 账号，从账号库匹配邮箱后重登并更新
- **定期扫描**：按分钟周期自动执行扫描

账号库中没有凭据的账号会显示在 `missing` 列表，需要先导入一次。

---

## 配置与数据

| 文件 | 内容 |
|---|---|
| `data/web-settings.json` | Web 端保存的站点、管理员凭据、分组、代理等 |
| `data/accounts-draft.txt` | 账号输入框的服务器本地草稿，权限 600 |
| `data/accounts-vault.json` | 本地账号库，含邮箱、密码、2FA 密钥 |
| `config.json` | 容器首次启动使用的初始配置（可被 Web 设置覆盖） |

所有文件权限应为 `600`。`data/` 需要挂载到持久卷，容器重启后配置不会丢失。

---

## 安全

- `data/web-settings.json` 和 `data/accounts-vault.json` 含敏感凭据，请限制文件权限
- Web 控制台不要直接暴露到公网；建议在 Caddy/Nginx 前增加认证
- 生成的 OAuth token 与账号密码等同敏感信息

---

## 目录结构

```text
poolpilot/
├── poolpilot.py          # 主程序（Web 启动入口）
├── webui.py              # Web 控制台
├── web_settings.py       # Web 配置持久化
├── vault.py              # 本地账号库
├── protocol/             # OpenAI / OAuth 协议工具
├── deploy/Caddyfile.example
├── config.example.json
├── accounts.example.txt
├── requirements.txt
└── docker-compose.yml
```

---

## License

MIT License。仓库包含的协议工具文件保留其原始 MIT 许可声明，详见 `LICENSES/third-party-MIT.txt`。
