#!/usr/bin/env bash
# Install or update AI News on the server. Run as root from a checkout of this repo:
#   sudo ./deploy/install.sh
# Expects: the `ainews` system user, the `ainews` Postgres role/database (peer auth),
# and /etc/ainews/env (see README). Safe to re-run; it restarts the services.
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/ainews/app
VENV=/opt/ainews/venv

install -d -o ainews -g ainews /opt/ainews
rsync -a --delete --exclude .git --exclude .venv --exclude __pycache__ --exclude .pytest_cache \
  "$SRC"/ "$APP"/
chown -R root:ainews "$APP"
chmod -R u=rwX,g=rX,o= "$APP"

if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
fi
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -r "$APP/requirements.txt"
chown -R root:ainews "$VENV"

install -m 644 "$APP/deploy/ainews-web.service" /etc/systemd/system/
install -m 644 "$APP/deploy/ainews-fetch.service" /etc/systemd/system/
install -m 644 "$APP/deploy/ainews-fetch.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ainews-fetch.timer
systemctl enable ainews-web.service
systemctl restart ainews-web.service

sleep 2
curl -fsS http://127.0.0.1:8000/news/healthz && echo
echo "Installed. Trigger a fetch now with: systemctl start ainews-fetch.service"
