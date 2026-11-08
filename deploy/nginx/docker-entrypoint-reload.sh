#!/bin/sh
# Certbot renews certificates on disk; nginx reads them only on reload. Reload every 6 hours in the background
# (its output is dropped so that it never holds the entrypoint's stdout).
( while :; do sleep 6h; nginx -s reload; done ) >/dev/null 2>&1 &
