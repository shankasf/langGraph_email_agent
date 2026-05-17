#!/usr/bin/env bash
# Run on the VPS after `git pull` (or an initial clone) into /opt/email-agent.
# Builds the backend venv, installs frontend deps, builds Next.js, and
# restarts the systemd units. Aborts on the first failure.
set -euo pipefail

ROOT="${EMAIL_AGENT_ROOT:-/opt/email-agent}"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"

step() { printf "\n==> %s\n" "$*"; }

step "Backend: create venv + install (editable)"
cd "$BACKEND"
if [ ! -d .venv ]; then
    python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e .
echo "Backend dependencies installed."

step "Frontend: npm ci + build"
cd "$FRONTEND"
npm ci
npm run build
echo "Frontend build complete."

step "Restart systemd services"
sudo systemctl restart email-agent-backend email-agent-frontend
sudo systemctl --no-pager --lines=5 status email-agent-backend || true
sudo systemctl --no-pager --lines=5 status email-agent-frontend || true

step "Done."
