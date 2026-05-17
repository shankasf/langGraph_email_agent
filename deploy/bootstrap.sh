#!/usr/bin/env bash
# One-shot provisioning script for mail.callsphere.site on a fresh Ubuntu 24.04 VPS.
# Run as root from /opt/email-agent after the code tarball has been extracted there.
#
# Usage:
#   cd /opt/email-agent && sudo bash deploy/bootstrap.sh
#
set -euo pipefail

DOMAIN="mail.callsphere.site"
ADMIN_EMAIL="sagar@callsphere.tech"
APP_DIR="/opt/email-agent"

echo "==> Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y \
    python3.12 python3.12-venv python3-pip \
    curl ca-certificates gnupg lsb-release \
    nginx certbot python3-certbot-nginx \
    git build-essential

echo "==> Installing Node.js 20"
if ! command -v node >/dev/null 2>&1 || [ "$(node -v | cut -d. -f1)" != "v20" ]; then
    curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
    apt-get install -y nodejs
fi

echo "==> Creating www-data dirs"
mkdir -p "$APP_DIR/backend/data" "$APP_DIR/backend/credentials"
chown -R www-data:www-data "$APP_DIR"

echo "==> Building backend (venv + pip install)"
sudo -u www-data bash -lc "
    cd $APP_DIR/backend
    python3.12 -m venv .venv
    .venv/bin/pip install --upgrade pip wheel
    .venv/bin/pip install -e .
"

echo "==> Building frontend (npm ci + next build)"
# write .env.local so Next.js bakes the right backend URLs at build time
cat > "$APP_DIR/frontend/.env.local" <<EOF
NEXT_PUBLIC_API_BASE=https://$DOMAIN
NEXT_PUBLIC_WS_BASE=wss://$DOMAIN
EOF
chown www-data:www-data "$APP_DIR/frontend/.env.local"
sudo -u www-data bash -lc "
    cd $APP_DIR/frontend
    npm ci
    npm run build
"

echo "==> Installing systemd units"
install -m 0644 "$APP_DIR/deploy/email-agent-backend.service"  /etc/systemd/system/
install -m 0644 "$APP_DIR/deploy/email-agent-frontend.service" /etc/systemd/system/
# Tweak ExecStart to use the absolute venv python (avoids PATH surprises).
sed -i "s|ExecStart=.*|ExecStart=$APP_DIR/backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000|" /etc/systemd/system/email-agent-backend.service
sed -i "s|ExecStart=.*|ExecStart=/usr/bin/npm --prefix $APP_DIR/frontend run start -- -p 3000 -H 127.0.0.1|" /etc/systemd/system/email-agent-frontend.service
systemctl daemon-reload

echo "==> Installing nginx site (HTTP only — certbot will add HTTPS)"
cat > /etc/nginx/sites-available/email-agent <<NGINX
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    location /api/         { proxy_pass http://127.0.0.1:8000;
                             proxy_set_header Host \$host;
                             proxy_set_header X-Real-IP \$remote_addr;
                             proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
                             proxy_set_header X-Forwarded-Proto \$scheme; }
    location /gmail/webhook { proxy_pass http://127.0.0.1:8000;
                             proxy_set_header Host \$host;
                             proxy_set_header X-Real-IP \$remote_addr;
                             proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
                             proxy_set_header X-Forwarded-Proto \$scheme; }
    location /ws           { proxy_pass http://127.0.0.1:8000;
                             proxy_http_version 1.1;
                             proxy_set_header Upgrade \$http_upgrade;
                             proxy_set_header Connection "upgrade";
                             proxy_set_header Host \$host;
                             proxy_read_timeout 3600s; }
    location /             { proxy_pass http://127.0.0.1:3000;
                             proxy_set_header Host \$host;
                             proxy_set_header X-Real-IP \$remote_addr;
                             proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
                             proxy_set_header X-Forwarded-Proto \$scheme; }
}
NGINX
ln -sf /etc/nginx/sites-available/email-agent /etc/nginx/sites-enabled/email-agent
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx

echo "==> Starting application services"
systemctl enable --now email-agent-backend email-agent-frontend
sleep 3
systemctl --no-pager --lines=20 status email-agent-backend  || true
systemctl --no-pager --lines=20 status email-agent-frontend || true

echo "==> Issuing TLS certificate (Let's Encrypt)"
certbot --nginx --non-interactive --agree-tos -m "$ADMIN_EMAIL" -d "$DOMAIN" --redirect || {
    echo "Certbot failed. Likely cause: DNS hasn't propagated. Re-run:"
    echo "  certbot --nginx -d $DOMAIN --redirect -m $ADMIN_EMAIL --agree-tos"
}

echo
echo "===================================================================="
echo "  Done. Live at: https://$DOMAIN"
echo "  Backend logs:  journalctl -u email-agent-backend -f"
echo "  Frontend logs: journalctl -u email-agent-frontend -f"
echo "  Nginx logs:    tail -f /var/log/nginx/{access,error}.log"
echo "===================================================================="
