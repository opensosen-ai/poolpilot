# PoolPilot 部署清单（可直接粘贴执行）

目标：把 PoolPilot 部署到 `https://poolpilot.opensosen.com/`（systemd + venv + Caddy）。

- 代码：`https://github.com/opensosen-ai/poolpilot`，main 分支
- 代码目录：`/opt/poolpilot`
- 监听：`127.0.0.1:8901`（不对外，只走 Caddy）
- 持久数据：`/opt/poolpilot/data`（**不要删**）

> 下面的命令假设你已有服务器 root/sudo 权限，且 Caddy 已在本机运行。
> 逐段执行，每段结束看一眼输出再继续。

---

## 0. 先看现状

```bash
# 当前是否有旧容器在跑（本次迁移会替换它）
docker ps -a --filter name=poolpilot-app

# 数据目录还在不在
ls -la /opt/poolpilot/data 2>/dev/null || echo "data 目录不存在"

# 8901 是否被占用
ss -lntp | grep 8901 || echo "8901 空闲"
```

**如果 `/opt/poolpilot/data` 有文件，先备份一份**（里面有 sub2api 管理员凭据和账号库）：

```bash
sudo cp -a /opt/poolpilot/data /opt/poolpilot/data.bak.$(date +%F-%H%M%S)
ls -la /opt/poolpilot/ | grep data
```

---

## 1. 停掉旧 Docker 容器

旧容器和新服务都监听 8901，会冲突。

```bash
docker stop poolpilot-app 2>/dev/null || true
docker rm poolpilot-app 2>/dev/null || true
docker ps -a --filter name=poolpilot-app
```

---

## 2. 建运行用户和代码目录

```bash
# 专用系统用户（无登录 shell）
sudo useradd -r -s /usr/sbin/nologin poolpilot 2>/dev/null || echo "用户已存在"

# 拉代码（已存在则改为 git pull）
sudo mkdir -p /opt/poolpilot
if [ -d /opt/poolpilot/.git ]; then
  cd /opt/poolpilot && sudo -u poolpilot git pull
else
  sudo git clone https://github.com/opensosen-ai/poolpilot.git /opt/poolpilot
fi
cd /opt/poolpilot
sudo git log --oneline -1
```

---

## 3. 建 venv 装依赖

```bash
cd /opt/poolpilot
sudo python3 -m venv venv
sudo ./venv/bin/pip install --upgrade pip
sudo ./venv/bin/pip install -r requirements.txt

# 确认关键依赖装上了（curl-cffi 缺失会导致登录报 impersonate 错误）
./venv/bin/python -c "import curl_cffi, requests; print('curl_cffi', curl_cffi.__version__)"
```

---

## 4. 准备数据目录并授权

```bash
cd /opt/poolpilot
sudo mkdir -p data
sudo chown -R poolpilot:poolpilot /opt/poolpilot
sudo chmod 700 /opt/poolpilot/data
ls -ld /opt/poolpilot/data
```

---

## 5. 装 systemd 服务

```bash
cd /opt/poolpilot
sudo cp deploy/poolpilot.service /etc/systemd/system/poolpilot.service

# 代码不在 /opt/poolpilot 时才需要改路径（默认无需执行）：
# sudo sed -i 's#/opt/poolpilot#你的实际路径#g' /etc/systemd/system/poolpilot.service

sudo systemctl daemon-reload
sudo systemctl enable --now poolpilot
sleep 2
sudo systemctl status poolpilot --no-pager -l
```

**本机自检**（关键一步，先确认服务自己活着）：

```bash
curl -s -o /dev/null -w 'local / -> %{http_code}\n' http://127.0.0.1:8901/
sudo ss -lntp | grep 8901
```

期望：`local / -> 200`，且监听地址是 `127.0.0.1:8901`（不是 `0.0.0.0`）。

服务起不来看日志：

```bash
sudo journalctl -u poolpilot -n 50 --no-pager
```

---

## 6. Caddy 反向代理

现有 Caddy 配置在 `/opt/sub2api-opensosen-proxy/Caddyfile`，目前反代到旧容器 `poolpilot-app:8901`。**把那个目标改成 `127.0.0.1:8901`**。

参考 `deploy/Caddyfile.poolpilot.opensosen.com`，你的站点块应形如：

```caddyfile
poolpilot.opensosen.com {
	encode gzip

	# 控制台能填 sub2api 管理员凭据，务必保留认证
	basic_auth {
		admin <已有的密码哈希>
	}

	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		X-Frame-Options "DENY"
		Referrer-Policy "no-referrer"
		-Server
	}

	# 注意：目标改成 127.0.0.1:8901（不再是 poolpilot-app:8901）
	reverse_proxy 127.0.0.1:8901 {
		header_up X-Real-IP {client_ip}
		header_up X-Forwarded-For {client_ip}
		header_up X-Forwarded-Proto {scheme}
		flush_interval -1
		transport http {
			dial_timeout 10s
			response_header_timeout 300s
			read_timeout 600s
			write_timeout 600s
		}
	}
}
```

**只改反代目标这一行**，`basic_auth` 里已有的哈希保持不动（改哈希会导致现有密码失效）。

### 6a. 如果 Caddy 跑在 Docker 容器里

容器到不了宿主的 `127.0.0.1`，上面那条 `reverse_proxy 127.0.0.1:8901` 在容器里会连不上。需要加一层 socat 桥：

```bash
sudo apt-get install -y socat
sudo cp deploy/poolpilot-caddy-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now poolpilot-caddy-bridge
systemctl is-active poolpilot-caddy-bridge

# 放行 Docker 私网到桥接地址（把 br-xxxx 换成实际的网桥接口名）
ip -o link show | awk -F': ' '{print $2}' | grep '^br-'
sudo ufw allow in on br-<网桥> from 172.19.0.0/16 to 172.19.0.1 port 8901 proto tcp
sudo ufw status numbered | grep 8901
```

Caddy 的 `reverse_proxy` 目标这时写 `172.19.0.1:8901`（Docker 私网网关），不是 `127.0.0.1:8901`。

**这个方案有两个不稳定的依赖，重建 Docker 网络后需要重新核对：**

1. **网桥接口名会变** —— `br-<id>` 里的 id 由 Docker 网络 ID 派生。删掉再重建该 Docker 网络后名字会变，**UFW 规则会静默失效**（表现：Caddy 502）。用 `ip -o link show | grep '^br-'` 查当前名字，必要时更新规则。
2. **`172.19.0.1` 依赖该网络的 subnet/gateway 不变** —— 如果网络重建后网段变了，`ExecStart` 里的 `bind=172.19.0.1` 和 UFW 规则都要跟着改。

> 正常情况下不会触发：把该网络声明为 `external: true` 时，`docker compose down/up` 不会删除或重建它（网络不存在时 Compose 会直接报错）。只有**手工删除网络**才会遇到。

用下面两条命令核对当前值，和 unit / UFW 里写的是否一致：

```bash
docker network inspect sub2api-opensosen_sub2api-network --format '{{.Id}} {{range .IPAM.Config}}{{.Subnet}} gw={{.Gateway}}{{end}}'
ip -o link show | grep '^.*br-'
```

**手工重建网络后的恢复清单**（顺序执行）：

```bash
# 1) 用上面 inspect 的输出，比对网桥名与网关是否和下面两处一致
grep -E 'bind=|range=' /etc/systemd/system/poolpilot-caddy-bridge.service
sudo ufw status numbered | grep 8901

# 2) 若网桥名变了：删旧规则、按新名加回
sudo ufw status numbered | grep 8901          # 记下旧规则编号
sudo ufw delete <编号>
sudo ufw allow in on br-<新网桥> from 172.19.0.0/16 to <新网关> port 8901 proto tcp

# 3) 若网关/网段变了：改 unit 里的 bind= 与 range=，再重载
sudo systemctl daemon-reload
sudo systemctl restart poolpilot-caddy-bridge

# 4) 确认监听与公网可达
ss -lntp | grep 8901
curl -s -o /dev/null -w 'auth -> %{http_code}\n' -u admin:'PASSWORD' https://poolpilot.opensosen.com/
```

**启动顺序与就绪**：unit 里的 `After=` + `Requires=` 只保证**启动** bridge 时先起 Docker 与 PoolPilot，并在所需服务被停止/重启时**停止** bridge。它**不是双向联动**：单独重启 Docker 或 PoolPilot 之后，bridge 不会因此自动重新启动。

两个 unit 都是 `enabled`，正常开机流程会拉起它们；但 Docker 网络、socat listener 与 Caddy 容器之间**没有显式的就绪依赖**，Docker 处于 active 并不代表 listener 已就绪。socat 的 `Restart=on-failure` + `RestartSec=2` 只覆盖进程崩溃，不等于按网络就绪做可靠重试。

结论：**不要假定 Docker 重启或网络重建后，bridge 一定在 Caddy 首次回源前就绪**。表现为短时 502。

**建议给该站点开访问日志**，否则事后无法确认是否出现过 502 窗口：

```caddyfile
log {
    output file /var/log/caddy/poolpilot.log
    format json
}
```

排查顺序：

```bash
systemctl is-active poolpilot-caddy-bridge
ss -lntp | grep 8901                 # 看 172.19.0.1:8901 是否有监听
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8901/   # 应用本身
```

如果 bridge 没起来而应用正常，`sudo systemctl restart poolpilot-caddy-bridge` 即可恢复。

**如果 Caddy 直接跑在宿主上**（非容器），跳过本节，不需要 socat 桥。

---

校验并热加载 Caddy：

```bash
# 找到 Caddy 容器名
docker ps --format '{{.Names}}' | grep -i caddy

# 校验配置（把 <caddy容器> 换成实际名字）
docker exec <caddy容器> caddy validate --config /etc/caddy/Caddyfile

# 热加载
docker exec <caddy容器> caddy reload --config /etc/caddy/Caddyfile
```

---

## 7. 验收

```bash
# 1) 本机服务
curl -s -o /dev/null -w 'local        -> %{http_code}\n' http://127.0.0.1:8901/

# 2) 匿名访问应被挡（期望 401）
curl -s -o /dev/null -w 'anon  /      -> %{http_code}\n' https://poolpilot.opensosen.com/
curl -s -o /dev/null -w 'anon  /api   -> %{http_code}\n' https://poolpilot.opensosen.com/api/settings

# 3) 带认证应通过（期望 200）—— 把 PASSWORD 换成实际密码
curl -s -o /dev/null -w 'auth  /      -> %{http_code}\n' -u admin:'PASSWORD' https://poolpilot.opensosen.com/

# 4) 开机自启已开
systemctl is-enabled poolpilot
```

期望：`local -> 200`、两个匿名 `401`、`auth -> 200`、`enabled`。

浏览器打开 `https://poolpilot.opensosen.com/`，应能看到新版界面（顶部有「账号导入 / API Key」两个标签页）。

---

## 8. 以后升级

```bash
cd /opt/poolpilot
sudo -u poolpilot git pull
sudo -u poolpilot ./venv/bin/pip install -r requirements.txt
sudo systemctl restart poolpilot
curl -s -o /dev/null -w 'after upgrade -> %{http_code}\n' http://127.0.0.1:8901/
```

`data/` 不会被升级清空。

---

## 排障

| 现象 | 排查 |
|---|---|
| `local -> 000` | 服务没起来：`journalctl -u poolpilot -n 50` |
| 启动报权限错 | `ProtectSystem=full` 下代码目录只读，确认数据都落在 `data/`（已是默认）；检查 `ReadWritePaths=/opt/poolpilot/data` |
| `local -> 200` 但域名 502 | Caddy 在宿主上：反代目标应写 `127.0.0.1:8901`。Caddy 在容器内：目标应写 `172.19.0.1:8901`，且需 bridge unit 在跑（见 6a 节） |
| 域名 502，且 `ss -lntp \| grep 8901` 看不到 `172.19.0.1` | socat 桥没起来：`systemctl restart poolpilot-caddy-bridge`；若仍失败，核对 6a 节里网桥名和网关是否变了 |
| Docker 网络重建后突然 502 | 网桥接口名或 subnet 变了，UFW 规则与 `ExecStart` 的 `bind=` 都要按新值更新（见 6a 节） |
| 域名 401 但输密码也 401 | `basic_auth` 哈希被改坏了，恢复原哈希 |
| 登录账号报 `impersonate` | venv 里缺 `curl-cffi`，重跑第 3 步 |

## 数据文件说明（`/opt/poolpilot/data`）

| 文件 | 内容 |
|---|---|
| `web-settings.json` | 站点、管理员凭据、分组、平台、模型映射 |
| `accounts-vault.json` | 本地账号库（邮箱/密码/2FA） |
| `accounts-draft.txt` | 账号导入框草稿 |
| `apikeys-draft.txt` | API Key 导入框草稿 |

均为 `600` 权限，已在 `.gitignore` 中排除。
