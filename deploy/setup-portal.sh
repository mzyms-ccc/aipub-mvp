#!/usr/bin/env bash
# AIPub v0.19 一键部署公开投稿台（Ubuntu / Debian 云服务器）
# 用法：
#   sudo bash deploy/setup-portal.sh --domain pub.example.com --email you@example.com \
#        --root-key /path/to/root-private.pem
# 说明：
#   - 非本机监听强制 TLS；有域名自动签 Let's Encrypt，无域名可加 --self-signed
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

while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="$2"; shift 2 ;;
    --email) EMAIL="$2"; shift 2 ;;
    --root-key) ROOT_KEY="$2"; shift 2 ;;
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
if [[ -z "$DOMAIN" && "$SELF_SIGNED" -eq 0 ]]; then
  echo "请提供 --domain，或显式使用 --self-signed（自签证书浏览器会告警）" >&2
  exit 2
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-pip git curl ufw
if [[ "$SELF_SIGNED" -eq 0 ]]; then
  apt-get install -y -qq certbot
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

cat > /etc/systemd/system/aipub-portal.service <<EOF
[Unit]
Description=AIPub Web Portal (AI auto review + PKI)
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$INSTALL_DIR
ExecStart=/usr/bin/python3 -m aipub portal \
  --host 0.0.0.0 --port $PORT \
  --workspace $INSTALL_DIR --trust-dir $INSTALL_DIR/trust \
  --root-key /etc/aipub/root-private.pem \
  --tls-cert $TLS_CERT --tls-key $TLS_KEY \
  --publisher-review-auto
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now aipub-portal
ufw allow "$PORT/tcp" >/dev/null || true
sleep 2
systemctl --no-pager status aipub-portal | head -12 || true

if [[ -n "$DOMAIN" && "$SELF_SIGNED" -eq 0 ]]; then
  echo "公开投稿入口: https://$DOMAIN:$PORT/"
else
  echo "公开投稿入口: https://<服务器IP>:$PORT/"
fi
echo "复审模式: 出版社 AI 自动二次复审（--publisher-review-auto）"
echo "查看日志: journalctl -u aipub-portal -f"
