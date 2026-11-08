#!/bin/sh
# Daily backup of the database and the uploaded media (ADR-029).
#   backup.sh         runs forever: one backup a day at BACKUP_HOUR (UTC, default 3)
#   backup.sh once    one backup now (a manual one, or a check that it works)
#
# Files go to /backups (db-<time>.dump in pg_dump's custom format, media-<time>.tar.gz) and are kept BACKUP_KEEP_DAYS days.
# With BACKUP_RCLONE_DEST (e.g. s3:my-bucket/tgaibot) each new pair is also copied there; the remote is configured by
# rclone's environment variables (RCLONE_CONFIG_S3_TYPE=s3, RCLONE_CONFIG_S3_PROVIDER, ..._ACCESS_KEY_ID, ..._SECRET_ACCESS_KEY,
# ..._ENDPOINT). /backups/last_success is touched only when everything worked: the monitor watches its age.
set -eu

BACKUP_DIR=/backups
MEDIA_DIR=/media
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
HOUR="${BACKUP_HOUR:-3}"

backup() {
  ts=$(date -u +%Y%m%d-%H%M%S)
  echo "[$(date -u +%FT%TZ)] backup $ts started"

  # Written under a temporary name and renamed at the end: a half-written file never looks like a backup.
  PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -h postgres -U tgaibot -d tgaibot -Fc -f "$BACKUP_DIR/.db-$ts.part"
  mv "$BACKUP_DIR/.db-$ts.part" "$BACKUP_DIR/db-$ts.dump"
  tar -czf "$BACKUP_DIR/.media-$ts.part" -C "$MEDIA_DIR" .
  mv "$BACKUP_DIR/.media-$ts.part" "$BACKUP_DIR/media-$ts.tar.gz"

  find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'db-*.dump' -o -name 'media-*.tar.gz' \) -mtime +"$KEEP_DAYS" -delete

  if [ -n "${BACKUP_RCLONE_DEST:-}" ]; then
    rclone copy "$BACKUP_DIR" "$BACKUP_RCLONE_DEST" --include "db-$ts.dump" --include "media-$ts.tar.gz"
    rclone delete "$BACKUP_RCLONE_DEST" --min-age "${KEEP_DAYS}d" --include "db-*.dump" --include "media-*.tar.gz"
  fi

  date -u +%FT%TZ > "$BACKUP_DIR/last_success"
  echo "[$(date -u +%FT%TZ)] backup $ts done: $(du -h "$BACKUP_DIR/db-$ts.dump" | cut -f1) database, $(du -h "$BACKUP_DIR/media-$ts.tar.gz" | cut -f1) media"
}

if [ "${1:-}" = "once" ]; then
  backup
  exit 0
fi

while :; do
  # Seconds until the next HOUR:00 UTC (busybox date has no relative times, so it is plain arithmetic).
  h=$(date -u +%H | sed 's/^0//'); m=$(date -u +%M | sed 's/^0//'); s=$(date -u +%S | sed 's/^0//')
  now=$(( ${h:-0} * 3600 + ${m:-0} * 60 + ${s:-0} ))
  target=$(( HOUR * 3600 ))
  wait=$(( target - now ))
  [ "$wait" -le 0 ] && wait=$(( wait + 86400 ))
  echo "[$(date -u +%FT%TZ)] next backup in $wait s"
  sleep "$wait"
  # A failed backup must not stop the loop: the monitor notices the stale last_success and tells the owner.
  backup || echo "[$(date -u +%FT%TZ)] backup FAILED" >&2
done
