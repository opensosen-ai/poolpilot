# 部署到 poolpilot.opensosen.com

生产环境用 Docker Compose 跑 `poolpilot-app`，前面挂 Caddy 做 HTTPS 和 Basic Auth。

## 1. 启动服务

```bash
cd /path/to/poolpilot
mkdir -p data
docker compose up -d --build
```

容器只 `expose` 8901，不映射到宿主机端口，只能通过 Caddy 访问。

## 2. 接入 Caddy

把 `deploy/Caddyfile.poolpilot.opensosen.com` 的内容加到 Caddy 配置里：

```bash
# 生成 Basic Auth 密码哈希
docker exec <caddy容器> caddy hash-password --plaintext '你的密码'
# 把输出的哈希替换到 Caddyfile 里的 REPLACE_WITH_CADDY_HASH

# 校验并重载
docker exec <caddy容器> caddy validate --config /etc/caddy/Caddyfile
docker exec <caddy容器> caddy reload --config /etc/caddy/Caddyfile
```

Caddy 会自动申请证书；DNS 必须先把 `poolpilot.opensosen.com` 指到服务器，并放行 80/443。

## 3. 验证

```bash
curl -I https://poolpilot.opensosen.com/          # 期望 401（未带 Basic Auth）
curl -I -u admin:'你的密码' https://poolpilot.opensosen.com/   # 期望 200
```

## 4. 升级

```bash
git pull
docker compose up -d --build
```

`data/` 是宿主机目录，升级不会清空。**不要执行 `rm -rf data`**，里面有：

| 文件 | 内容 |
|---|---|
| `data/web-settings.json` | 站点、管理员凭据、分组、平台、模型映射等 |
| `data/accounts-draft.txt` | 账号导入框草稿 |
| `data/apikeys-draft.txt` | API Key 导入框草稿 |
| `data/accounts-vault.json` | 本地账号库（邮箱/密码/2FA） |

这些文件权限均为 `600`，且已在 `.gitignore` 中排除，不会进版本库。

## 5. 注意事项

- 控制台没有内置登录，**务必保留 Caddy 的 `basic_auth`**，不要把 8901 直接暴露到公网。
- `POOLPILOT_WEB_HOST=0.0.0.0` 由 compose 注入；不要在宿主机上额外 `ports:` 映射 8901。
- 页面所有请求都是相对路径（`/api/...`），反代到子域名不需要额外改路径规则。
