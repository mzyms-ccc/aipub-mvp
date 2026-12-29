#!/usr/bin/env bash
# AIPub v0.19 一键部署公开投稿台（Ubuntu / Debian 云服务器）
# 用法一（海外节点 / 国内正常可达，直接公网 TLS）：
#   sudo bash deploy/setup-portal.sh --domain pub.example.com --email you@example.com \
#        --root-key /path/to/root-private.pem
# 用法二（国内服务器 + 国外朋友访问，Cloudflare 隧道出海，无需开放入站端口）：
#   sudo bash deploy/setup-portal.sh --root-key /path/to/root-private.pem \
#        --tunnel-token <Cloudflare Tunnel Token>
# 说明：
#   - 直接公网模式：非本机监听强制 TLS；有域名自动签 Let's Encrypt，无域名可加 --self-signed
#   - 隧道模式：投稿台只监听 127.0.0.1，由 cloudflared 主动出连 Cloudflare 全球边缘，
#     国外朋友访问 https://<你在 Cloudflare 绑定的域名>/ 即可，国内服务器无需开 80/443/8788 入站
#   - --publisher-review-auto 开启出版社 AI 自动二次复审，全程无需人工值守
#   - 根私钥将被复制到 /etc/aipub/root-private.pem（600）；如须绝对离线，勿用本脚本

set -euo pipefail

DOMAIN=""
EMAIL=""
ROOT_KEY=""
PORT="8788"
INSTALL_DIR="/opt/aipub-mvp"
REPO="https://github.com/mzyms-ccc/aipub-mvp.git"
SELF_SIGNED=0
TUNNEL_TOKEN=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="$2"; shift 2 ;;
    --email) EMAIL="$2"; shift 2 ;;
    --root-key) ROOT_KEY="$2"; shift 2 ;;
    --tunnel-token) TUNNEL_TOKEN="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --dir) INSTALL_DIR="$2"; shift 2 ;;
    --self-signed) SELF_SIGNED=1; shift ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

if [[ -z "$ROOT_KEY" || ! -f "$ROOT_KEY" ]]; then
  echo "必须用 --root-key 指定与 trust/root.json 匹配的根私钥" >&2
  exit 2
fi
if [[ -n "$TUNNEL_TOKEN" && ( -n "$DOMAIN" || "$SELF_SIGNED" -eq 1 ) ]]; then
  echo "--tunnel-token 模式由 Cloudflare 边缘终止 TLS，不要再传 --domain / --self-signed" >&2
  exit 2
fi
if [[ -z "$TUNNEL_TOKEN" && -z "$DOMAIN" && "$SELF_SIGNED" -eq 0 ]]; then
  echo "请提供 --domain，或 --self-signed，或 --tunnel-token（国内服务器出海）" >&2
  exit 2
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-pip git curl
if [[ -n "$TUNNEL_TOKEN" ]]; then
  install_cloudflared() {
    if command -v cloudflared >/dev/null 2>&1; then return 0; fi
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg \
      | gpg --dearmor -o /usr/share/keyrings/cloudflare-main.gpg
    CODENAME="$(. /etc/os-release && echo "${VERSION_CODENAME:-jammy}")"
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared $CODENAME main" \
      > /etc/apt/sources.list.d/cloudflared.list
    apt-get update -qq && apt-get install -y -qq cloudflared
  }
  if ! install_cloudflared 2>/dev/null; then
    ARCH="$(dpkg --print-architecture)"
    curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-$ARCH.deb" \
      -o /tmp/cloudflared.deb
    dpkg -i /tmp/cloudflared.deb
    rm -f /tmp/cloudflared.deb
  fi
else
  apt-get install -y -qq ufw
  if [[ "$SELF_SIGNED" -eq 0 ]]; then
    apt-get install -y -qq certbot
  fi
fi

if [[ -d "$INSTALL_DIR/.git" ]]; then
  git -C "$INSTALL_DIR" pull --ff-only
else
  git clone "$REPO" "$INSTALL_DIR"
fi
cd "$INSTALL_DIR"

install -d -m 700 /etc/aipub
install -m 600 "$ROOT_KEY" /etc/aipub/root-private.pem

# 校验根私钥与仓库 trust/root.json 一致，避免签发无效证书
python3 - <<'PY'
import json, hashlib
from pathlib import Path
# 复用项目自身的密钥派生，保证口径一致
from aipub import pki
root = json.loads(Path("trust/root.json").read_text(encoding="utf-8"))
priv = Path("/etc/aipub/root-private.pem").read_text(encoding="utf-8")
derived = pki.derive_public_key(priv)
if derived.strip() != root["public_key"].strip():
    raise SystemExit("根私钥与 trust/root.json 不匹配，请检查是否拷贝了正确的根私钥")
print("根锚校验通过:", root["key_fingerprint"][:16] + "…")
PY

BIND_HOST="0.0.0.0"
TLS_ARGS=""
if [[ -n "$TUNNEL_TOKEN" ]]; then
  # 隧道模式：只监听本机回环，公网 HTTPS 由 Cloudflare 边缘终止，服务器不开入站端口
  BIND_HOST="127.0.0.1"
else
  TLS_CERT="/etc/aipub/portal.crt"
  TLS_KEY="/etc/aipub/portal.key"
  if [[ "$SELF_SIGNED" -eq 1 || -z "$DOMAIN" ]]; then
    python3 -m aipub tls-cert --out-dir /etc/aipub \
      --cn "${DOMAIN:-aipub.local}" --san "${DOMAIN:-aipub.local}" "127.0.0.1" --force
    TLS_CERT="/etc/aipub/server.crt"
    TLS_KEY="/etc/aipub/server.key"
  else
    ufw allow 80/tcp >/dev/null || true
    certbot certonly --standalone --non-interactive --agree-tos \
      --email "$EMAIL" -d "$DOMAIN"
    TLS_CERT="/etc/letsencrypt/live/$DOMAIN/fullchain.pem"
    TLS_KEY="/etc/letsencrypt/live/$DOMAIN/privkey.pem"
  fi
  TLS_ARGS="--tls-cert $TLS_CERT --tls-key $TLS_KEY"
fi

cat > /etc/systemd/system/aipub-portal.service <<EOF
[Unit]
Description=AIPub Web Portal (AI auto review + PKI)
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$INSTALL_DIR
ExecStart=/usr/bin/python3 -m aipub portal \
  --host $BIND_HOST --port $PORT --workspace $INSTALL_DIR \
  --trust-dir $INSTALL_DIR/trust --root-key /etc/aipub/root-private.pem \
  $TLS_ARGS --publisher-review-auto
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now aipub-portal
if [[ -z "$TUNNEL_TOKEN" ]]; then
  ufw allow "$PORT/tcp" >/dev/null || true
fi
sleep 2
systemctl --no-pager status aipub-portal | head -12 || true

if [[ -n "$TUNNEL_TOKEN" ]]; then
  cat > /etc/systemd/system/aipub-tunnel.service <<EOF
[Unit]
Description=AIPub Cloudflare Tunnel (outbound only)
After=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/cloudflared tunnel --no-autoupdate run --token $TUNNEL_TOKEN
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
  chmod 600 /etc/systemd/system/aipub-tunnel.service
  systemctl daemon-reload
  systemctl enable --now aipub-tunnel
  sleep 2
  systemctl --no-pager status aipub-tunnel | head -12 || true
  echo "国内服务器出海模式已启动（仅出站，无需开放 80/443/$PORT 入站端口）"
  echo "下一步：打开 Cloudflare Zero Trust → Networks → Tunnels → 该隧道 → Public Hostname，"
  echo "  新增：https://<你的域名>  →  Service: HTTP://127.0.0.1:$PORT"
  echo "国外朋友即可直接打开 https://<你的域名>/ 投稿（HTTPS 由 Cloudflare 全球边缘提供）"
  echo "查看日志: journalctl -u aipub-portal -f ; journalctl -u aipub-tunnel -f"
else
  if [[ -n "$DOMAIN" && "$SELF_SIGNED" -eq 0 ]]; then
    echo "公开投稿入口: https://$DOMAIN:$PORT/"
  else
    echo "公开投稿入口: https://<服务器IP>:$PORT/"
  fi
  echo "查看日志: journalctl -u aipub-portal -f"
fi
echo "复审模式: 出版社 AI 自动二次复审（--publisher-review-auto）"
