# 部署到 poolpilot.opensosen.com（systemd + venv）

生产环境：`systemd` 跑 `poolpilot.py --serve`，前面挂 Caddy 做 HTTPS 和 Basic Auth。
服务只监听 `127.0.0.1:8901`，不直接对外。

## 1. 首次部署

```bash
sudo useradd -r -s /usr/sbin/nologin poolpilot
sudo mkdir -p /opt/poolpilot
sudo git clone https://github.com/opensosen-ai/poolpilot.git /opt/poolpilot
cd /opt/poolpilot

sudo python3 -m venv venv
sudo ./venv/bin/pip install -r requirements.txt

sudo mkdir -p data
sudo chown -R poolpilot:poolpilot /opt/poolpilot

sudo cp deploy/poolpilot.service /etc/systemd/system/poolpilot.service
sudo systemctl daemon-reload
sudo systemctl enable --now poolpilot
sudo systemctl status poolpilot --no-pager
```

## 2. 接入 Caddy

把 `deploy/Caddyfile.poolpilot.opensosen.com` 的内容加到 Caddy 配置，注意：

- `reverse_proxy` 的目标从 `poolpilot-app:8901` 改成 `127.0.0.1:8901`（systemd 不是容器）
- 生成 Basic Auth 哈希：`caddy hash-password --plaintext '你的密码'`

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Caddy 会自动申请证书；DNS 需先把 `poolpilot.opensosen.com` 指到服务器，并放行 80/443。

## 3. 验证

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8901/            # 期望 200
curl -I https://poolpilot.opensosen.com/                                    # 期望 401（未带 Basic Auth）
curl -I -u admin:'你的密码' https://poolpilot.opensosen.com/                # 期望 200
```

## 4. 升级

```bash
cd /opt/poolpilot
sudo -u poolpilot git pull
sudo -u poolpilot ./venv/bin/pip install -r requirements.txt
sudo systemctl restart poolpilot
```

`data/` 不会被升级清空。**不要删除 `/opt/poolpilot/data`**，里面有：

| 文件 | 内容 |
|---|---|
| `data/web-settings.json` | 站点、管理员凭据、分组、平台、模型映射等 |
| `data/accounts-draft.txt` | 账号导入框草稿 |
| `data/apikeys-draft.txt` | API Key 导入框草稿 |
| `data/accounts-vault.json` | 本地账号库（邮箱/密码/2FA） |

这些文件权限均为 `600`，且在 `.gitignore` 中排除，不会进版本库。

## 5. 注意事项

- 控制台没有内置登录，**务必保留 Caddy 的 `basic_auth`**，不要把 8901 暴露到公网。
- 页面所有请求都是相对路径（`/api/...`），反代到子域名不需要额外改路径规则。
- 若改用 Docker，仓库里的 `docker-compose.yml` / `Dockerfile` 可直接用，但要把 Caddy 的
  `reverse_proxy` 目标换回 `poolpilot-app:8901`。
