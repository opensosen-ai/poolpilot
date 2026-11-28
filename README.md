# PoolPilot

**把 ChatGPT 账号批量接入 sub2api 号池的一体化工具。**

邮箱 + 密码 + 2FA 密钥，批量完成 ChatGPT 登录、OAuth token 换取、
sub2api 账号创建、分组绑定、账号库保存、401 自动巡检和重新登录。

> PoolPilot 是独立维护的本地工具，不依赖浏览器插件，也不改动 sub2api 源码。

---

## 功能

- **批量导入**：`邮箱----密码----2FA密钥` 一行一个账号，自动换成 OpenAI OAuth 账号写入 sub2api
- **Team 多空间**：一个 ChatGPT 账号下的个人空间、多个 Team 空间分别生成独立 sub2api 账号
- **只导入空间账号**：可跳过个人空间，只保留 Team/组织空间
- **分组下拉**：一键拉取 sub2api 当前所有分组，直接选择导入目标
- **账号列表**：查看 sub2api 当前 OpenAI OAuth 账号、状态和 401 错误
- **本地账号库**：自动保存导入过的账号，一键重新登录，无需重复粘贴密码和 2FA
- **401 巡检**：扫描 sub2api 中的 401 账号，从账号库匹配凭据并自动重登更新
- **定期扫描**：Web 控制台后台按分钟周期自动执行 401 巡检
- **代理支持**：支持全局代理、每账号独立代理、代理池轮换
- **批量导入 JSON**：可生成 `sub2api-data` 文件，用 sub2api 页面导入

---

## 快速开始

### 1. 安装

```bash
git clone https://github.com/opensosen-ai/poolpilot.git
cd poolpilot
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

Windows：

```powershell
python -m venv venv
.\venv\Scripts\pip install -r requirements.txt
```

### 2. Docker 部署（可选）

```bash
cp config.example.json config.json
# 编辑 config.json 后
docker compose up -d --build
```

Web 控制台监听容器内 `8901`，由反向代理转发。

### 3. 配置

复制示例配置：

```bash
cp config.example.json config.json
chmod 600 config.json
```

编辑 `config.json`：

```json
{
  "site": "http://127.0.0.1:8080",
  "admin_key": "admin-your-key",
  "group_name": "gpt-free",
  "proxy": "",
  "concurrency": 1
}
```

`admin_key` 可以从 sub2api 数据库读取：

```bash
docker exec sub2api-postgres psql -U sub2api -d sub2api -t -A \
  -c "select value from settings where key='admin_api_key';"
```

### 4. 导入账号

```bash
python poolpilot.py -f accounts.txt
```

账号格式：

```text
user1@example.com----password123----JBSWY3DPEHPK3PXP
user2@example.com----password456----JBSWY3DPEHPK3PXP----http://user:pass@1.2.3.4:8080
```

- 分隔符支持 `----` 或 `|`
- 第 3 列是 2FA **长期密钥**（base32）或 `otpauth://` 链接
- 第 4 列可选，单独指定该账号代理
- 密码包含连续 4 个以上短横线时，请改用 `|`

### 5. 常用命令

```bash
# Team 账号：导入所有空间（个人 + Team）
python poolpilot.py -f accounts.txt --all-workspaces

# Team 账号：只导入 Team/组织空间
python poolpilot.py -f accounts.txt --all-workspaces --skip-personal

# 已存在同邮箱账号时更新原账号，适合补 401
python poolpilot.py -f accounts.txt --update-existing

# 从本地账号库一键重登
python poolpilot.py --from-vault
python poolpilot.py --from-vault --vault-email user@example.com

# 扫描并重新登录 sub2api 中的 401 账号
python poolpilot.py --scan-401
python poolpilot.py --scan-401 --scan-limit 10

# 只生成 sub2api 导入 JSON
python poolpilot.py -f accounts.txt --no-import --json-out sub2api-import.json
```

---

## Web 控制台

```bash
python poolpilot.py --serve --port 8899
```

打开 `http://127.0.0.1:8899/`。

控制台提供：

- 导入账号表单
- **获取分组** 按钮和分组下拉
- sub2api 当前 OpenAI OAuth 账号列表
- 本地账号库和“重新登录选中账号”
- **扫描并重登 401 账号**
- **定期扫描**（每 N 分钟自动执行）

服务器上使用时建议通过 SSH 隧道访问：

```bash
ssh -L 8899:127.0.0.1:8899 root@your-server
```

---

## Team 多空间说明

同一个 ChatGPT 账号可能有多个空间：

- 个人空间（Personal）
- 一个或多个 Team / 组织空间

使用 `--all-workspaces` 时，PoolPilot 会先读取 workspace 列表，再逐个空间选择并换取各自的 OAuth token。
每个空间在 sub2api 中是一条独立账号，名称形如：

```text
user@example.com [Personal]
user@example.com [Team A]
```

不同空间的 `chatgpt_account_id` 不同，不会互相覆盖；`--update-existing` 也会优先按空间账号 ID 匹配。

如果只要 Team/组织空间：

```bash
python poolpilot.py -f accounts.txt --all-workspaces --skip-personal
```

Team 账号的每个空间都要单独走一次 2FA 登录，建议先用 `--concurrency 1` 处理单个账号验证。

---

## 401 巡检

```bash
# 扫描 401，并从本地账号库匹配邮箱后重登
python poolpilot.py --scan-401
```

规则：

1. 拉取 sub2api 的 OpenAI OAuth 账号列表
2. 筛选 `error_message` 包含 `401`、`unauthorized`、`invalid_token` 等标记的账号
3. 从本地 `accounts-vault.json` 找到同邮箱的密码和 2FA
4. 重登后用 `PUT /api/v1/admin/accounts/{id}` 更新原账号
5. 账号库中没有凭据的账号会列入 `missing` 列表

Web 控制台可以开启“定期扫描”，默认关闭。

---

## 数据与安全

- `accounts-vault.json` 保存邮箱、密码、2FA 密钥，用于一键重登，权限必须保持 `600`
- `config.json` 保存 sub2api 管理 Key，权限建议 `600`
- 生成的导入 JSON 包含 OAuth token，等同敏感凭据
- Web 控制台只监听 `127.0.0.1`，不要直接暴露到公网
- 所有账号操作仅在本机或受控服务器执行

---

## 目录结构

```text
poolpilot/
├── poolpilot.py          # CLI 主程序
├── webui.py              # 本地 Web 控制台
├── vault.py              # 本地账号库
├── protocol/             # OpenAI / OAuth 协议工具
├── tests/                # mock 与 smoke tests
├── config.example.json
├── accounts.example.txt
├── requirements.txt
└── run.sh / run.bat
```

---

## License

本项目使用 MIT License。仓库包含的协议工具文件保留了其原始 MIT 许可声明，
详见 `LICENSES/third-party-MIT.txt`。
