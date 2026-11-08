#!/bin/sh
# Prepares a fresh Ubuntu / Debian VPS for the stack (run once, as root):
#   curl -fsSL https://raw.githubusercontent.com/<you>/<repo>/main/deploy/bootstrap-server.sh | sh -s -- "<public ssh key for deploys>"
# or copy the file to the server and run `sh bootstrap-server.sh "ssh-ed25519 AAAA… deploy@ci"`.
#
# Does: Docker + Compose plugin, a `deploy` user (in the docker group, key-only login) with /opt/tgaibot, a firewall that
# lets in only SSH, HTTP and HTTPS, fail2ban for SSH, automatic security updates, 2 GB swap on small servers.
# Does NOT touch sshd settings: switch off password login yourself once your key works (see deploy/GO-LIVE.md).
set -eu

KEY="${1:-}"
[ "$(id -u)" -eq 0 ] || { echo "run as root"; exit 1; }
[ -n "$KEY" ] || { echo "usage: sh bootstrap-server.sh \"ssh-ed25519 AAAA… deploy@ci\""; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl ufw fail2ban unattended-upgrades

if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
docker compose version >/dev/null

id deploy >/dev/null 2>&1 || adduser --disabled-password --gecos "" deploy
usermod -aG docker deploy
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
grep -qxF "$KEY" /home/deploy/.ssh/authorized_keys 2>/dev/null || echo "$KEY" >> /home/deploy/.ssh/authorized_keys
chown deploy:deploy /home/deploy/.ssh/authorized_keys
chmod 600 /home/deploy/.ssh/authorized_keys
install -d -m 750 -o deploy -g deploy /opt/tgaibot

ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

systemctl enable --now fail2ban
dpkg-reconfigure -f noninteractive unattended-upgrades

# A small server needs swap for the build-free but still memory-hungry stack (Postgres + 2 API workers + the worker).
if [ ! -f /swapfile ] && [ "$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)" -lt 3500 ]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  echo "/swapfile none swap sw 0 0" >> /etc/fstab
fi

echo
echo "Ready. Next (as the deploy user): put .env and init-letsencrypt.sh into /opt/tgaibot — see deploy/GO-LIVE.md."
