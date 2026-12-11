# PoolPilot 生产环境 Caddy 配置
#
# 域名：https://poolpilot.opensosen.com/
# 自动申请并续期 HTTPS 证书，HTTP 自动跳转 HTTPS。
#
# 前置条件：
#   1. DNS 把 poolpilot.opensosen.com 解析到这台服务器
#   2. 服务器放行 80 / 443 端口（证书签发需要 80）
#   3. poolpilot 容器已启动，且与 caddy 在同一 docker 网络
#
# 生成 Basic Auth 密码哈希：
#   docker exec <caddy容器> caddy hash-password --plaintext '你的密码'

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
	reverse_proxy poolpilot-app:8901 {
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

	log {
		output file /var/log/caddy/poolpilot.log
		format json
	}
}
