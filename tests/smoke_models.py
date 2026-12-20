#!/usr/bin/env python3
"""Tests for fetching the supported model list from an upstream gateway."""
import json
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import poolpilot as g  # noqa: E402

MODELS = [
    {"id": "deepseek-v4.1-flash-1214", "display_name": "DeepSeek V4.1 Flash 1214", "protocols": ["chat", "responses"]},
    {"id": "kimi-k3", "display_name": "Kimi K3", "protocols": ["chat"]},
    {"id": "qwen3.7-text-embedding", "display_name": "Qwen3.7 Text Embedding", "protocols": ["embeddings"]},
]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    require_auth = True

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if not self.path.startswith("/v1/models"):
            self._send(404, {"error": "not found"})
            return
        if self.require_auth and not self.headers.get("Authorization", "").startswith("Bearer "):
            self._send(401, {"error": {"message": "invalid api key"}})
            return
        # 带分页，验证多页聚合
        if "after=page2" in self.path:
            self._send(200, {"data": MODELS[2:], "has_more": False})
        else:
            self._send(200, {"data": MODELS[:2], "has_more": True, "last_id": "page2"})

    def _send(self, code, payload):
        raw = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}/v1"

# 1) URL 推导
assert g.build_models_url(base) == base + "/models"
assert g.build_models_url("https://relay.example.com") == "https://relay.example.com/v1/models"
assert g.build_models_url("https://relay.example.com/v1/models") == "https://relay.example.com/v1/models"

# 2) 成功：带 key，跨页聚合
result = g.fetch_supported_models(base, api_key="test-key")
assert result["ok"], result
assert [m["id"] for m in result["models"]] == ["deepseek-v4.1-flash-1214", "kimi-k3", "qwen3.7-text-embedding"], result["models"]
assert result["models"][0]["protocols"] == ["chat", "responses"]

# 3) 有 key 时网关拒绝则报错
Handler.require_auth = True
result = g.fetch_supported_models(base, api_key="")
assert not result["ok"], result
assert "401" in result["error"], result["error"]

# 4) base_url 缺失
result = g.fetch_supported_models("")
assert not result["ok"] and result["error"], result

print("MODELS OK", [m["id"] for m in g.fetch_supported_models(base, api_key="k")["models"]])
srv.shutdown()

# 6) CQL provider detection
assert g.provider_of_base_url("https://api.cql.ca/v1") == "cql"
assert g.provider_of_base_url("https://api.cql.ca") == "cql"
assert g.provider_of_base_url("https://open.bohrium.com/openapi/model-gateway/v1") == "boh"
assert g.provider_of_base_url("https://router.huggingface.co/v1") == "hf"
assert g.provider_of_base_url("https://api.orcarouter.ai/v1") == "orcarouter"
assert g.provider_of_base_url("https://inference.freepi.ai/v1") == "freepi"
print("CQL PROVIDER OK")
