#!/bin/sh
# Start als root alleen om de datamap bruikbaar te maken voor gebruiker app (10001), daarna zonder root verder.
# Nodig bij een bind-mount die Docker als root aanmaakt (bv. ./data na `git clone` + `docker compose up -d --build`).
set -eu
DATA="${MODLAB_DATA:-/data}"
APP_UID=10001
if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DATA"
  if ! setpriv --reuid="$APP_UID" --regid="$APP_UID" --clear-groups test -w "$DATA"; then
    echo "modlab: $DATA is not writable for uid $APP_UID, fixing ownership (chown -R)" >&2
    chown -R "$APP_UID:$APP_UID" "$DATA"
  fi
  HOME=/home/app exec setpriv --reuid="$APP_UID" --regid="$APP_UID" --clear-groups "$@"
fi
exec "$@"
