#!/bin/sh
# certbot deploy hook (run as root): copy the renewed certificate where the proxy reads it.
#   certbot ... --deploy-hook "sh /path/to/project/docker/nginx/renew-hook.sh"
set -eu
cd "$(dirname "$0")/../.."
install -m 644 "$RENEWED_LINEAGE/fullchain.pem" certs/fullchain.pem
# 101 is the user nginx runs as inside the container.
install -m 400 -o 101 -g 101 "$RENEWED_LINEAGE/privkey.pem" certs/privkey.pem
docker compose --env-file .env.production exec -T proxy nginx -s reload < /dev/null
