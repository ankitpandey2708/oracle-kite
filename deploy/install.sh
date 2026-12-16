#!/usr/bin/env bash
# Install kitebot on the Oracle server (Ubuntu). Safe to re-run.
#
#   bash kitebot/deploy/install.sh           login bot: Telegram button, Kite callback, 09:05 reminder
#   bash kitebot/deploy/install.sh --paper   also the weekday 16:00 paper-trading run
#
# Copy the code and .env first (from the repo folder on your PC; see README step 6).
set -euo pipefail
cd "$(dirname "$0")/.."              # ~/kitebot
PAPER=0; [ "${1:-}" = "--paper" ] && PAPER=1

IP=$(curl -4 -s https://api.ipify.org)
HOST="${IP//./-}.sslip.io"          # free DNS name that points to this IP, for HTTPS
echo "== server IP $IP, HTTPS host $HOST"

echo "== timezone -> Asia/Kolkata"
sudo timedatectl set-timezone Asia/Kolkata

echo "== firewall: allow 80/443 (Oracle Ubuntu images block everything but SSH)"
for p in 80 443; do
  sudo iptables -C INPUT -p tcp --dport $p -m state --state NEW -j ACCEPT 2>/dev/null || \
  sudo iptables -I INPUT 5 -p tcp --dport $p -m state --state NEW -j ACCEPT
done

echo "== packages"
export DEBIAN_FRONTEND=noninteractive
sudo -E apt-get -qq update
sudo -E apt-get -qq install -y python3-venv curl gpg debian-keyring debian-archive-keyring apt-transport-https iptables-persistent >/dev/null
sudo netfilter-persistent save >/dev/null 2>&1 || true
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
  sudo -E apt-get -qq update && sudo -E apt-get -qq install -y caddy >/dev/null
fi

echo "== python env"
[ -d venv ] || python3 -m venv venv
./venv/bin/pip install -q kiteconnect requests pandas

echo "== .env and data"
mkdir -p data
[ -f .env ] || { echo "Missing $(pwd)/.env - copy it first (see README)"; exit 1; }
chmod 600 .env
grep -q '^PUBLIC_URL=' .env || echo "PUBLIC_URL=https://$HOST" >> .env
grep -q '^KITEBOT_SERVER=' .env || echo "KITEBOT_SERVER=1" >> .env

echo "== caddy (HTTPS)"
sed "s/__HOST__/$HOST/" deploy/Caddyfile.template | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo systemctl reload caddy 2>/dev/null || sudo systemctl restart caddy

echo "== systemd: login bot + 09:05 weekday reminder"
sudo cp deploy/systemd/kite-login.service deploy/systemd/kite-login-reminder.service \
        deploy/systemd/kite-login-reminder.timer /etc/systemd/system/
if [ "$PAPER" = 1 ]; then
  echo "== systemd: paper-trading run, weekdays 16:00-20:00 hourly (repeats do nothing)"
  sudo cp deploy/systemd/kitebot-paper.service deploy/systemd/kitebot-paper.timer /etc/systemd/system/
fi
sudo systemctl daemon-reload
sudo systemctl enable -q --now kite-login-reminder.timer
sudo systemctl enable -q kite-login.service
[ "$PAPER" = 1 ] && sudo systemctl enable -q --now kitebot-paper.timer
if grep -q '^TELEGRAM_CHAT_ID=[0-9-]' .env; then
  sudo systemctl restart kite-login
  sleep 3
  systemctl is-active kite-login
else
  echo "TELEGRAM_CHAT_ID not set yet: press Start in your bot, then run:"
  echo "  cd ~/kitebot && venv/bin/python -m kitebot.login_bot chatid"
  echo "put the number in .env as TELEGRAM_CHAT_ID=... and run:  sudo systemctl restart kite-login"
fi

echo
echo "Kite app Redirect URL ->  https://$HOST/kite/callback"
systemctl list-timers 'kite*' --no-pager | head -4
