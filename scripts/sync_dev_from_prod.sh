#!/usr/bin/env bash
# Make the dev database a copy of production (production is only read).
#
#   bash scripts/sync_dev_from_prod.sh          # run now
#   systemctl --user start sbl-dev-sync         # same, via the nightly timer's service
#
# Steps: lock -> dump production over SSH (checked before anything changes) ->
# back up dev -> restore into dev -> migrate dev -> copy new uploads (add-only)
# -> compare row counts -> prune old sync dumps -> one line in sync.log.
# Anything done only in the dev database is replaced. This is a dev convenience,
# not a production backup.
#
# Overridable for testing: SBL_PROD_HOST, SBL_BACKUP_DIR, SBL_KEEP_DAYS.
set -uo pipefail

APP="$(cd "$(dirname "$0")/.." && pwd)"
PROD_HOST="${SBL_PROD_HOST:-james@tazcomputer.com}"
PROD_APP=/var/www/travel_site
BACKUPS="${SBL_BACKUP_DIR:-$HOME/db_backups}"
KEEP_DAYS="${SBL_KEEP_DAYS:-14}"
PY="$APP/.venv/bin/python"
LOG="$BACKUPS/sync.log"
TS="$(date +%Y%m%d-%H%M%S)"
PROD_DUMP="$BACKUPS/travel_site_prod_$TS.dump"
DEV_DUMP="$BACKUPS/travel_site_dev_pre_sync_$TS.dump"
# log, fail, envval, sbl_ssh, sbl_dump_prod, sbl_dump_tables
. "$APP/scripts/lib/sbl_common.sh"

mkdir -p "$BACKUPS"
cd "$APP" || exit 1
# Dev settings unless told otherwise: manage.py now defaults to production (S2), and systemd has no .envrc.
export DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-config.settings.dev}"

exec 9>"$BACKUPS/.sync.lock"
flock -n 9 || { log "skipped: another sync is running"; exit 0; }
if pgrep -f "manage.py test" >/dev/null; then
  log "skipped: a test run is in progress"; exit 0
fi

# 1. Dump production. Nothing in dev changes until this dump is known good.
sbl_dump_prod > "$PROD_DUMP" 2>>"$LOG" || { rm -f "$PROD_DUMP"; fail "could not dump production (SSH to $PROD_HOST or pg_dump)"; }
chmod 600 "$PROD_DUMP"
TABLES=$(sbl_dump_tables "$PROD_DUMP")
[ "${TABLES:-0}" -gt 50 ] || { rm -f "$PROD_DUMP"; fail "production dump looks wrong ($TABLES tables); dev left unchanged"; }

# 2. Back up dev. Every dev step connects the way the site does, with .env's host, port, user and password, so
#    it works with a native Postgres (dev since 2026-11-19, port 5433) or a container on a mapped port alike.
DEV_USER="$(envval POSTGRES_USER)"; DEV_DB="$(envval POSTGRES_DB)"
export PGHOST="$(envval POSTGRES_HOST)" PGPORT="$(envval POSTGRES_PORT)" PGUSER="$DEV_USER" PGPASSWORD="$(envval POSTGRES_PASSWORD)"
pg_dump -Fc "$DEV_DB" > "$DEV_DUMP" 2>>"$LOG" \
  || { rm -f "$DEV_DUMP"; fail "could not back up dev (is Postgres running on $PGHOST:$PGPORT?); dev left unchanged"; }
chmod 600 "$DEV_DUMP"

# 3. Restore production into dev. Empty dev's schema first: --clean only drops
#    what is in the dump, and tables from dev-only migrations (e.g. push_devices
#    -> users) block those drops. Step 4's migrate puts the dev-only tables back.
#    The role must own the dev database (it then owns schema public). The only
#    expected restore message is Postgres 17's transaction_timeout setting,
#    unknown to an older dev Postgres.
psql -d "$DEV_DB" -v ON_ERROR_STOP=1 -q \
  -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;' >>"$LOG" 2>&1 \
  || fail "could not empty dev before restore (dev backup: $DEV_DUMP)"
ERRORS=$(pg_restore -d "$DEV_DB" --no-owner --no-privileges "$PROD_DUMP" 2>&1 \
  | grep -v -e 'transaction_timeout' -e '^$' -e 'errors ignored on restore: 1$')
[ -z "$ERRORS" ] || { printf '%s\n' "$ERRORS" >> "$LOG"; fail "restore reported errors (dev backup: $DEV_DUMP)"; }

# 4. Re-apply any migrations that exist in dev's code but not yet on production.
"$PY" manage.py migrate --noinput >>"$LOG" 2>&1 || fail "migrate failed after restore (dev backup: $DEV_DUMP)"

# 5. Uploads: copy new production files; never delete or overwrite dev's.
rsync -a --ignore-existing "$PROD_HOST:$PROD_APP/uploads/" "$APP/uploads/" 2>>"$LOG" || log "warning: uploads copy failed"

# 6. Compare row counts.
COUNTS='
from django.contrib.auth import get_user_model
from apps.trips.models import Trip
from apps.events.models import Event
from apps.activities.models import Activity
from apps.locations.models import City
from apps.bucketlists.models import BucketListItem
print("users", get_user_model().objects.count(), "trips", Trip.objects.count(), "events", Event.objects.count(),
      "activities", Activity.objects.count(), "cities", City.objects.count(), "bucket", BucketListItem.objects.count())'
DEV_COUNTS=$("$PY" manage.py shell -c "$COUNTS" 2>/dev/null | grep '^users')
PROD_COUNTS=$(sbl_ssh "cd $PROD_APP && DJANGO_SETTINGS_MODULE=config.settings.prod .venv/bin/python manage.py shell -c '$COUNTS'" 2>/dev/null | grep '^users')
[ -n "$DEV_COUNTS" ] && [ "$DEV_COUNTS" = "$PROD_COUNTS" ] \
  || fail "counts differ after restore: dev [$DEV_COUNTS] prod [$PROD_COUNTS]"

# 7. Prune this script's own dumps (hand-made phase backups are left alone).
find "$BACKUPS" -maxdepth 1 -type f \( -name 'travel_site_prod_*.dump' -o -name 'travel_site_dev_pre_sync_*.dump' \) \
  -mtime +"$KEEP_DAYS" -delete

log "ok: dev = production ($DEV_COUNTS); backups $(basename "$PROD_DUMP"), $(basename "$DEV_DUMP")"
