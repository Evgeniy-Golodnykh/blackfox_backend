#!/bin/sh
# Daily dump of the BlackFox database; keeps the last 14. Also copies the
# «Фото прогресса» photos to ~/photo_backups (see backup_photos below).
# Installed on the server by .github/workflows/db-backup-setup.yml and run
# by cron from the compose project directory (the home directory).
set -e

KEEP=14
DIR="$HOME/db_backups"
FILE="$DIR/daily_$(date +%Y%m%d_%H%M%S).dump"
mkdir -p "$DIR"

DB_SERVICE=$(sudo docker compose ps --services | grep -xE 'db|postgres|database' | head -n 1 || true)
if [ -n "$DB_SERVICE" ]; then
  # The database runs in the compose project: dump inside its container.
  sudo docker compose exec -T "$DB_SERVICE" \
    sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$FILE.part"
else
  # A database outside compose: the backend's own connection settings.
  sudo docker run --rm --network host --env-file .env postgres:17 \
    sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' \
    > "$FILE.part"
fi

# An empty or broken dump never replaces a good one.
test -s "$FILE.part"
mv "$FILE.part" "$FILE"
chmod 600 "$FILE"
echo "$(date '+%F %T') ok $(du -h "$FILE" | cut -f1) $FILE"

# Only the daily dumps rotate; the ones made before migrations stay.
ls -1t "$DIR"/daily_*.dump | tail -n +$((KEEP + 1)) | while read -r old; do
  rm -f "$old"
done

# «Фото прогресса»: a copy of the photos next to the dumps. Only new
# photos are added; one the client deleted moves aside and is gone after
# KEEP days, like the dumps. A failure here never spoils the dump above.
backup_photos() {
  PHOTOS="$HOME/photo_backups"
  mkdir -p "$PHOTOS/progress" "$PHOTOS/removed"
  chmod 700 "$PHOTOS"
  if ! sudo docker compose exec -T backend test -d /app/media/progress; then
    echo "$(date '+%F %T') photos: none yet"
    return 0
  fi
  LIST="$PHOTOS/.list"
  sudo docker compose exec -T backend sh -c 'cd /app/media/progress && ls -1' > "$LIST"
  NEW="$PHOTOS/.new"
  : > "$NEW"
  while read -r name; do
    [ -f "$PHOTOS/progress/$name" ] || echo "$name" >> "$NEW"
  done < "$LIST"
  ADDED=$(grep -c . "$NEW" || true)
  if [ -s "$NEW" ]; then
    sudo docker compose exec -T backend tar -C /app/media/progress -cf - -T - < "$NEW" \
      | tar -C "$PHOTOS/progress" -xf -
    # Every new photo must have arrived, else the run says so.
    while read -r name; do
      [ -s "$PHOTOS/progress/$name" ] || return 1
    done < "$NEW"
  fi
  for file in "$PHOTOS"/progress/*; do
    [ -f "$file" ] || continue
    grep -qxF "$(basename "$file")" "$LIST" || { mv "$file" "$PHOTOS/removed/" && touch "$PHOTOS/removed/$(basename "$file")"; }
  done
  find "$PHOTOS/removed" -type f -mtime +"$KEEP" -delete
  chmod -R go-rwx "$PHOTOS"
  rm -f "$NEW" "$LIST"
  echo "$(date '+%F %T') photos ok: $(ls -1 "$PHOTOS/progress" | wc -l | tr -d ' ') files, +$ADDED new, $(du -sh "$PHOTOS/progress" | cut -f1)"
}
backup_photos || echo "$(date '+%F %T') photos: FAILED"
