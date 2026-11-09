#!/bin/sh
# First certificate for $DOMAIN (run once on the server, from deploy/, after `cp .env.prod.example .env` and filling it in).
#
# nginx will not start without a certificate, and Let's Encrypt needs nginx to answer the challenge on port 80:
# so a throw-away self-signed certificate lets nginx start, then it is replaced by the real one.
# Usage: ./init-letsencrypt.sh you@example.com [--staging]
set -eu

EMAIL="${1:?usage: ./init-letsencrypt.sh you@example.com [--staging]}"
STAGING="${2:-}"
cd "$(dirname "$0")"
set -a
. ./.env
set +a
: "${DOMAIN:?DOMAIN is not set in .env}"

COMPOSE="docker compose -f docker-compose.prod.yml"
LIVE="/etc/letsencrypt/live/$DOMAIN"
# www.DOMAIN goes into the same certificate when it resolves (nginx sends it on to DOMAIN).
NAMES="-d $DOMAIN"
getent hosts "www.$DOMAIN" >/dev/null 2>&1 && NAMES="$NAMES -d www.$DOMAIN"

echo "### Temporary certificate for $DOMAIN"
$COMPOSE run --rm --no-deps --entrypoint sh certbot -c "
  mkdir -p '$LIVE' &&
  openssl req -x509 -nodes -newkey rsa:2048 -days 1 -keyout '$LIVE/privkey.pem' -out '$LIVE/fullchain.pem' -subj '/CN=localhost'"

echo "### Starting the stack"
$COMPOSE up -d web

echo "### Replacing it with a real certificate"
$COMPOSE run --rm --no-deps --entrypoint sh certbot -c "
  rm -rf '/etc/letsencrypt/live/$DOMAIN' '/etc/letsencrypt/archive/$DOMAIN' '/etc/letsencrypt/renewal/$DOMAIN.conf'"
# shellcheck disable=SC2086
$COMPOSE run --rm --no-deps --entrypoint certbot certbot certonly --webroot -w /var/www/certbot \
  $NAMES --email "$EMAIL" --agree-tos --no-eff-email --non-interactive $( [ "$STAGING" = "--staging" ] && echo --staging )

echo "### Reloading nginx"
$COMPOSE exec web nginx -s reload
$COMPOSE up -d
echo "Done: https://$DOMAIN"
