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
- **API Key 账号导入**：一行一个上游 key + 共用 base_url，批量导入为 sub2api `apikey` 账号
- **模型映射**：按 `请求模型=上游模型` 写入账号，控制转发到上游时使用的模型名
- **浅色 / 深色主题**：右上角一键切换，选择会记住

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

### 6. 模型映射

在控制台「账号导入」标签的「模型映射」框里每行填一条 `请求模型=上游模型`，例如：

```text
gpt-5.5=gpt-5.1-codex
gpt-5.5-codex=gpt-5.1-codex
```

导入时会写入账号的 `credentials.model_mapping`：左边是客户端请求的模型名，右边是实际发往上游的模型名。留空表示不设置映射（sub2api 按透传处理）。

### 7. API Key 账号导入

控制台左侧是页签导航，共七个页签：**基础设置**（sub2api 地址与管理员凭据，下面六个页签共用）、**GPT 账号登录**（邮箱/密码/2FA）、**HF 密钥导入**（HuggingFace Router）、**BOH 密钥导入**（Bohrium Model Gateway）、**CQL 密钥导入**（Canada Quant Labs API，`https://api.cql.ca/v1`）、**Freepi 密钥导入**（Freepi Inference API，`https://inference.freepi.ai/v1`）和 **OrcaRouter 密钥导入**（OrcaRouter，`https://api.orcarouter.ai/v1`）。每个页签只显示自己的内容。

「HF / BOH / CQL / Freepi / OrcaRouter 密钥导入」页签用于把一行一个的上游 API Key 导入成 sub2api 的 `apikey` 账号：

- **每行一个 key**，所有 key 共用一个 `base_url`
- **供应商预设**：点「HuggingFace」或「Bohrium」一键填好 base_url、平台、前缀和模型映射，可再手动微调
- **获取支持模型**：调网关的 `GET /models` 列出全部模型 ID，可一键复制
- **余额查询**：HF 页签调 `GET https://huggingface.co/api/settings/billing/credits`；BOH 页签调 `GET {base_url}/billing/balance`（默认 `https://open.bohrium.com/openapi/model-gateway/v1/billing/balance`，`Authorization: Bearer <api_key>`，返回 `balance` / `balance_cny` / `currency` / `photon` / `user_id`）
- **已入库 Key 余额 & 一键清理**：HF / BOH 页签都有「已入库 Key 余额」卡片，列出 sub2api 里所有 apikey 账号及其余额，勾选或点「一键删除无余额 / 不足的 Key」删除余额为 0 或低于可再调用一次的 key；余额查询按页签对应供应商过滤、16 并发后台执行并显示进度（账号多时不会超时），删除走 sub2api 的 `/accounts/batch-delete` 批量接口（不可用时回退逐条删除）
- **本地 API Key 私密库**：`data/apikey-keys.json`（权限 600）保存导入过的明文 key（sub2api 列表接口会脱敏 `api_key`，只有它能让旧 key 被查询余额/去重）。首次查询已入库余额时，会自动调 sub2api 的导出接口 `GET /api/v1/admin/accounts/data?type=apikey` 把旧账号的明文 key 同步进来；列表接口和导出接口都按 `sort_by=id` 排序后逐位配对，一把 key 可对应多个账号（`account_ids` 数组），不会把同名组里的不同 key 错配。若 sub2api 开了 step-up 二次验证导致导出被拒，需要手动重新导入一次 key
- **创建账号时写入 `extra.openai_responses_mode`**：其他预设默认 `force_chat_completions`（强制走 `/v1/chat/completions`）；**Freepi 预设默认 `auto`（自适应）**——跟随 sub2api 对上游 `/v1/responses` 的自动探测结果，支持则走 Responses，不支持则回退 Chat Completions。Freepi 页签的下拉框还可以显式选择 `force_chat_completions` / `force_responses`；命令行用 `--api-key-responses-mode auto|force_responses|force_chat_completions`
- 每个 key 生成一个账号，凭据写入 `credentials.base_url` + `credentials.api_key`
- 账号名称按 `前缀-序号` 生成（如 `relay-1`、`relay-2`）；前缀留空时取 `base_url` 的主机名
- 平台可选 `openai` / `anthropic` / `gemini` / `grok`
- 空行与 `#` 开头的行忽略；同一批里重复的 key 自动去重
- **导入成功后该行自动从输入框清除**，失败的行保留在输入框里以便重试
- **已存在的 key 只更新不新建**：新账号会在 `extra.poolpilot_key_hash` 存一份 key 的 SHA256 指纹
  （sub2api 列表接口会脱敏 `api_key`，无法直接比对明文），按 `base_url` + 指纹匹配，
  命中已有账号时更新凭据/分组等，保留原账号名称与 ID，不会重复建号
- 同样支持模型映射，写入每个账号的 `credentials.model_mapping`

命令行等价参数：

```bash
python poolpilot.py --site http://127.0.0.1:8080 --admin-key admin-xxx \
  --api-key-base-url https://relay.example.com/v1 \
  --api-key-platform openai --api-key-prefix relay \
  --group-id 4 --api-key-file keys.txt
```

`--api-key-file` 每行一个 key；也可以改用 `--api-key-text 'sk-a\nsk-b'` 直接给出。不填 `--site` 时会写出 `sub2api-data` 格式的导入 JSON 而不直接入库。

**HuggingFace 预设**填写的默认模型映射（base_url 为 `https://router.huggingface.co/v1`）：

```text
deepseek-v4-pro=deepseek-ai/DeepSeek-V4-Pro
deepseek-v4.1-flash=deepseek-ai/DeepSeek-V4.1-Flash:inference-net
deepseek-v4.1-flash-1017=deepseek-ai/DeepSeek-V4.1-Flash-1017:particle-ai
kimi-k3=moonshotai/Kimi-K3
kimi-k3.1-pro=moonshotai/Kimi-K3.1-Pro
```

**Bohrium 预设**（base_url 为 `https://open.bohrium.com/openapi/model-gateway/v1`）：

Bohrium 的模型 ID 本身就是请求名，**不需要模型映射**，预设故意留空（sub2api 空映射 = 放行全部模型）。点「获取支持模型」可拉出当前网关支持的全部模型 ID（例如 `deepseek-v4.1-flash-1214`、`kimi-k3`、`glm-5.4`、`qwen4-max` 等）。

**CQL 预设**（base_url 为 `https://api.cql.ca/v1`，账号前缀 `cql`，平台 openai）：

```text
deepseek-v4.1-flash-1214=DeepSeek-V4.1-Flash-1214
deepseek-v4.1-flash=DeepSeek-V4.1-Flash-1214
```

即请求 `deepseek-v4.1-flash-1214` 或 `deepseek-v4.1-flash` 都会映射到 CQL 上游模型 ID `DeepSeek-V4.1-Flash-1214`。CQL 账号导入时同样会写入 `extra.openai_responses_mode=force_chat_completions`，强制走 `/v1/chat/completions`。

**Freepi 预设**（base_url 为 `https://inference.freepi.ai/v1`，账号前缀 `freepi`，平台 openai）：

```text
deepseek-v4.1-flash-1214=deepseek-v4.1-flash
deepseek-v4.1-flash=deepseek-v4.1-flash
deepseek-v4.1-flash-1017=deepseek-v4.1-flash
```

Freepi Inference API 目前上游只提供 `deepseek-v4.1-flash` 这一个模型（`GET /v1/models` 也只返回它），所以三个请求名都映射到 `deepseek-v4.1-flash`。Freepi 原生支持 OpenAI Chat Completions（`/v1/chat/completions`）、OpenAI Responses（`/v1/responses`）和 Anthropic Messages（`/v1/messages`），因此 Freepi 预设的 `extra.openai_responses_mode` 默认是 **`auto`（自适应）**，由 sub2api 自动探测上游是否支持 Responses；需要强制协议时可在页签下拉框里改。Freepi 没有公开的余额查询接口，所以该页签没有余额按钮。

**OrcaRouter 预设**（base_url 为 `https://api.orcarouter.ai/v1`，账号前缀 `orcarouter`，平台 openai）：

```text
deepseek-v4.1-flash-1214=deepseek/deepseek-v4.1-flash-1214-free
deepseek-v4.1-flash=deepseek/deepseek-v4.1-flash-1214-free
deepseek-v4.1-flash-1017=deepseek/deepseek-v4.1-flash-1214-free
```

OrcaRouter 的模型 ID 带供应商前缀（如 `deepseek/deepseek-v4.1-flash-1214-free`），三个请求名都映射到免费模型 `deepseek/deepseek-v4.1-flash-1214-free`。该免费模型在 `GET /v1/models` 中只声明 `chat_completions` 端点（`supported_endpoint_types: ["openai"]`），因此 OrcaRouter 账号保持默认的 `extra.openai_responses_mode=force_chat_completions`，强制走 `/v1/chat/completions`。OrcaRouter 没有公开的余额查询接口，所以该页签没有余额按钮。

> ⚠️ 注意：sub2api 的 `model_mapping` 非空时是**白名单**语义——只有映射里列出的模型才会被调度到这个账号。HuggingFace 预设只列了 5 个常用模型，想用其他模型时往「模型映射」里补一条 `模型名=模型名` 即可。

---

## 配置与数据

| 文件 | 内容 |
|---|---|
| `data/web-settings.json` | Web 端保存的站点、管理员凭据、分组、代理等 |
| `data/accounts-draft.txt` | 账号输入框的服务器本地草稿，权限 600 |
| `data/accounts-vault.json` | 本地账号库，含邮箱、密码、2FA 密钥 |
| `data/apikey-keys.json` | 本地 API Key 私密库（明文 key + 账号 ID 映射，供余额查询/去重） |
| `data/hf-apikeys-draft.txt` / `boh-apikeys-draft.txt` / `cql-apikeys-draft.txt` / `freepi-apikeys-draft.txt` / `orcarouter-apikeys-draft.txt` | 各页签 API Key 输入框草稿 |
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
