#!/usr/bin/env bash
# 在现有跑选题工作台 (xuanti.park-ai-intel.com) 的 Ubuntu 24.04 云服务器上以 root 运行一次即可：
# 装独立系统用户、拉代码建 venv、配 systemd 与每日 SQLite 备份，并安全追加到 /etc/caddy/Caddyfile（绝不覆盖现有 xuanti 站点）。
# 用法：DOMAIN=journal.park-ai-intel.com bash deploy/setup.sh
set -euo pipefail
: "${DOMAIN:?先设 DOMAIN=你的域名（例如 DOMAIN=journal.park-ai-intel.com）}"
REPO=${REPO:-https://github.com/zinan92/trade-journal.git}

apt-get update
apt-get install -y python3 python3-venv git curl sqlite3
if ! command -v caddy >/dev/null; then
  apt-get install -y debian-keyring debian-archive-keyring apt-transport-https
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update && apt-get install -y caddy
fi

id tradejournal >/dev/null 2>&1 || useradd --system --home /var/lib/trade-journal --shell /usr/sbin/nologin tradejournal
install -d -o tradejournal -g tradejournal -m 750 /var/lib/trade-journal
[ -d /opt/trade-journal/.git ] || git clone "$REPO" /opt/trade-journal
git -C /opt/trade-journal pull --ff-only
python3 -m venv /opt/trade-journal/.venv
/opt/trade-journal/.venv/bin/pip install -q -e /opt/trade-journal

if [ ! -f /etc/trade-journal.env ]; then
  cp /opt/trade-journal/deploy/trade-journal.env.example /etc/trade-journal.env
  chmod 600 /etc/trade-journal.env
  echo "⚠️ 请先编辑 /etc/trade-journal.env 填好 TRADE_JOURNAL_ADMIN_PASSWORD（以及可选的 GOOGLE_API_KEY），再跑：systemctl restart trade-journal"
fi

install -m 644 /opt/trade-journal/deploy/trade-journal.service /etc/systemd/system/trade-journal.service

# 安全追加到现有 /etc/caddy/Caddyfile，绝不覆盖 xuanti.park-ai-intel.com 等已有站点
touch /etc/caddy/Caddyfile
if ! grep -Fq "$DOMAIN {" /etc/caddy/Caddyfile; then
  printf '\n%s {\n\tencode gzip\n\treverse_proxy 127.0.0.1:8796\n}\n' "$DOMAIN" >> /etc/caddy/Caddyfile
  echo "✅ 已向 /etc/caddy/Caddyfile 追加 $DOMAIN -> 127.0.0.1:8796"
else
  echo "ℹ️ /etc/caddy/Caddyfile 已包含 $DOMAIN，跳过追加"
fi

# 每日 03:10 定时备份 SQLite，保留最近 14 天
cat > /etc/cron.d/trade-journal-backup <<'CRON'
10 3 * * * tradejournal sqlite3 /var/lib/trade-journal/journal.db ".backup /var/lib/trade-journal/backup-$(date +\%F).db"
40 3 * * * root find /var/lib/trade-journal -maxdepth 1 -type f -name 'backup-*.db' -mtime +14 -delete
CRON

systemctl daemon-reload
systemctl enable --now trade-journal caddy
caddy validate --config /etc/caddy/Caddyfile
systemctl reload caddy

echo "✅ 部署完成！健康检查：curl -fsS http://127.0.0.1:8796/healthz"
echo "👉 如需把 Mac 本机已有复盘迁移到服务器，可 scp ~/.trade-journal/journal.db 到 /var/lib/trade-journal/journal.db 并 chown tradejournal:tradejournal 后重启 trade-journal。"
