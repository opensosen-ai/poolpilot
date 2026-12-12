# PoolPilot 生产环境 Caddy 配置
#
# 域名：https://poolpilot.opensosen.com/
# 自动申请并续期 HTTPS 证书，HTTP 自动跳转 HTTPS。
#
# 前置条件：
#   1. DNS 把 poolpilot.opensosen.com 解析到这台服务器
#   2. 服务器放行 80 / 443 端口（证书签发需要 80）
#   3. poolpilot 服务已启动（systemd: systemctl status poolpilot）
#
# 生成 Basic Auth 密码哈希：
#   caddy hash-password --plaintext '你的密码'
#
# reverse_proxy 目标按 Caddy 的部署形态二选一：
#   - Caddy 跑在宿主上          → 127.0.0.1:8901
#   - Caddy 跑在 Docker 容器里  → 172.19.0.1:8901，并需要 poolpilot-caddy-bridge.service
#     （容器到不了宿主 loopback；详见 DEPLOY-CHECKLIST.md 第 6a 节）
#   下面给的是宿主形态。

poolpilot.opensosen.com {
	encode gzip

	# 控制台含管理员凭据入口，务必开启访问认证
	basic_auth {
		admin $2a$14$REPLACE_WITH_CADDY_HASH
	}

	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		X-Frame-Options "DENY"
		Referrer-Policy "no-referrer"
		-Server
	}

	# 控制台是单页 + 轮询，禁用缓冲、放宽超时，避免长任务被代理掐断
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

	# 访问日志：记录状态码，用于事后确认是否出现过 502（bridge 未就绪窗口）
	# 没有这段日志时，历史 502 无法回溯。
	log {
		output file /var/log/caddy/poolpilot.log
		format json
	}
}
