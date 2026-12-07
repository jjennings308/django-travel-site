#!/usr/bin/env bash
# Deploy the latest `main` to production. Run ON the server:
#     bash /var/www/travel_site/scripts/deploy.sh            # deploy what's new
#     bash /var/www/travel_site/scripts/deploy.sh --force    # re-run every step even with nothing new
# Steps: sudo up front -> lock -> refuse a dirty checkout -> pull (fast-forward only) -> pip install if
# requirements.txt changed -> check --deploy -> (backup +) migrate -> collectstatic (keeping the old hashed files)
# -> restart (sudo) -> health check, Gunicorn directly and through nginx (home, stylesheet, /healthz/) -> prune
# stale static files. Stops at the first failure and prints what to do; the running site keeps serving (with its
# own static files still on disk) until the restart. Every run is logged to logs/deploy.log.
#
# Why the old files are kept: production uses ManifestStaticFilesStorage, so the running
# gunicorn links pages to the hashed names it loaded at start-up (styles.<hash>.css). A
# `collectstatic --clear` before a restart that then didn't happen (sudo prompt cancelled)
# deleted those files and left the site unstyled. Now the old names stay until a restart
# has succeeded, and stale ones are pruned only once they're a week old.
#
# Staging (site roadmap R16) runs this same script through scripts/deploy_staging.sh, which sets
# SBL_APP / SBL_SITE / SBL_SETTINGS / SBL_SERVICE / SBL_CURL_AUTH / SBL_PREV_COMMIT; production uses the defaults.
# Gunicorn's socket is /run/<service>/<service>.sock (deploy/*.service); SBL_SOCKET overrides it.
set -Eeuo pipefail
APP="${SBL_APP:-/var/www/travel_site}"
SITE="${SBL_SITE:-https://sharebucketlist.com}"
HOST="${SITE#*://}"
HOST="${HOST%%/*}"
SERVICE="${SBL_SERVICE:-travel_site}"
SOCKET="${SBL_SOCKET:-/run/$SERVICE/$SERVICE.sock}"
CURL=(curl -s --max-time 15)
[ -n "${SBL_CURL_AUTH:-}" ] && CURL+=(-u "$SBL_CURL_AUTH")   # staging sits behind basic auth
LOG="$APP/logs/deploy.log"
PY="$APP/.venv/bin/python"
export DJANGO_SETTINGS_MODULE="${SBL_SETTINGS:-config.settings.prod}"
PREV=""        # the commit before this deploy
NEW=""         # the commit after the pull
BACKUP=""      # the pre-migration dump, if one was taken
RESTARTED=false

log_result() {  # one line per deploy: when, who, what moved, how it ended
  mkdir -p "$(dirname "$LOG")"
  printf '%s  %-7s %-8s %s -> %s  %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" "$(whoami)" \
    "${PREV:0:7}" "${NEW:0:7}" "$SERVICE" >> "$LOG"
}

on_failure() {
  local status=$?
  trap - ERR
  log_result FAILED
  echo
  if [ -z "$NEW" ] || [ "$NEW" = "$PREV" ]; then
    echo "!! Deploy FAILED before the code changed: still on ${PREV:0:7}, nothing restarted."
    echo "!! Nothing to roll back; fix the error above and run this script again."
  else
    echo "!! Deploy FAILED after the code moved (${PREV:0:7} -> ${NEW:0:7})."
    $RESTARTED && echo "!! The service was restarted on the new code." \
               || echo "!! The service was NOT restarted: it is still serving ${PREV:0:7}."
    echo "!! To roll the code back:"
    echo "     cd $APP && git reset --hard $PREV && sudo systemctl restart $SERVICE"
    echo "!! If this deploy ran migrations, reverse them first, while still on the new code:"
    echo "     $PY manage.py migrate <app> <previous migration>"
    if [ -n "$BACKUP" ]; then
      echo "!! The database before this deploy's migrations: $BACKUP"
      echo "!! Restore it only if reversing the migrations isn't enough (take a fresh pg_dump first):"
      echo "     pg_restore --clean --if-exists --no-owner -d <POSTGRES_DB from .env> $BACKUP"
    fi
  fi
  exit "$status"
}

# check NAME URL [curl args…]: 200 within a few tries, else say what came back and fail.
check() {
  local name="$1" url="$2" code=""
  shift 2
  for _ in 1 2 3 4 5; do
    code=$("$@" -o /dev/null -w '%{http_code}' "$url" || true)
    [ "$code" = "200" ] && break
    sleep 2
  done
  printf '   %-22s %s\n' "$name" "${code:-no response}"
  [ "$code" = "200" ]
}

# Everything runs from main() so bash has read the whole script before `git pull` can rewrite it; a change to
# this script takes effect on the next run.
main() {
  local force=false
  [ "${1:-}" = "--force" ] && force=true
  cd "$APP"
  umask 002                                   # files stay group-writable for www-data

  echo "== sudo (asked now so the restart at the end can't fail half-way)"
  sudo -v

  exec 9>"/tmp/deploy-$SERVICE.lock"
  flock -n 9 || { echo "!! Another deploy of $SERVICE is running; try again when it has finished."; exit 1; }

  PREV="${SBL_PREV_COMMIT:-$(git rev-parse HEAD)}"
  trap on_failure ERR

  echo "== code (was $(git log --oneline -1 "$PREV"))"
  # staticfiles/ is build output and no longer tracked. On a checkout from before that
  # change, discard the re-collected copies so the pull can remove them (collectstatic
  # below recreates everything).
  if git ls-files --error-unmatch staticfiles >/dev/null 2>&1; then
    git checkout -- staticfiles
  fi
  # Never deploy over edits made on the server (AGENTS.md: never edit files on the server).
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    git status --short --untracked-files=no
    echo "!! The checkout has local changes (above). Commit them from a dev machine, or discard them with"
    echo "!!   git checkout -- <file>"
    echo "!! and run this script again."
    false
  fi
  git pull --ff-only --quiet
  NEW="$(git rev-parse HEAD)"
  echo "   now $(git log --oneline -1)"
  if [ "$NEW" = "$PREV" ] && ! $force; then
    echo "   nothing new; use --force to run every step anyway"
    log_result NOOP
    trap - ERR
    return 0
  fi

  echo "== requirements"
  if $force || ! git diff --quiet "$PREV" "$NEW" -- requirements.txt; then
    "$APP/.venv/bin/pip" install -q -r requirements.txt
    echo "   installed"
  else
    echo "   unchanged; skipped"
  fi

  echo "== private uploads"
  # Role-request documents etc.: outside MEDIA_ROOT so nginx never serves them. Group
  # www-data (the repo directory is setgid), writable by the app, nothing for others.
  mkdir -p "$APP/private_uploads" && chmod 2770 "$APP/private_uploads"

  echo "== checks"
  "$PY" manage.py check --deploy

  echo "== migrations"
  if ! "$PY" manage.py migrate --check >/dev/null 2>&1; then
    mkdir -p ~/backups && chmod 700 ~/backups
    BACKUP=~/backups/travel_site_$(date +%Y%m%d-%H%M%S).dump
    # Read only the DB keys (sourcing .env would break on unquoted values with spaces).
    envval() { grep -m1 "^$1=" "$APP/.env" | cut -d= -f2- | sed -E 's/^["'"'"'](.*)["'"'"']$/\1/'; }
    PGPASSWORD="$(envval POSTGRES_PASSWORD)" pg_dump -h "$(envval POSTGRES_HOST)" \
        -U "$(envval POSTGRES_USER)" -d "$(envval POSTGRES_DB)" -Fc -f "$BACKUP"
    chmod 600 "$BACKUP"
    echo "   backup before migrating: $BACKUP"
    "$PY" manage.py migrate --noinput
  else
    echo "   none pending"
  fi

  echo "== static files"
  # No --clear: the running app still links to the previous hashed files until it restarts.
  "$PY" manage.py collectstatic --noinput | tail -1

  echo "== restart (sudo)"
  sudo systemctl restart "$SERVICE"
  RESTARTED=true
  sleep 3
  systemctl is-active "$SERVICE"

  echo "== health check: Gunicorn directly ($SOCKET)"
  # X-Forwarded-Proto mimics nginx so Django treats the request as https. sudo: the socket belongs to the service.
  local direct=(sudo curl -s --max-time 15 --unix-socket "$SOCKET" -H "Host: $HOST" -H "X-Forwarded-Proto: https")
  check "/" "http://localhost/" "${direct[@]}"
  check "/healthz/" "http://localhost/healthz/" "${direct[@]}"

  echo "== health check: through nginx ($SITE)"
  local css
  check "/" "$SITE/" "${CURL[@]}"
  css=$("${CURL[@]}" "$SITE/accounts/login/" | grep -oE '/static/css/dist/styles[^"]*\.css' | head -1 || true)
  [ -n "$css" ] || { echo "   stylesheet             not linked from the sign-in page"; false; }
  check "stylesheet" "$SITE$css" "${CURL[@]}"
  check "/healthz/" "$SITE/healthz/" "${CURL[@]}"

  trap - ERR
  log_result OK

  echo "== prune stale static files"
  # Hashed copies (name.<12 hex>.ext) the current manifest no longer uses, once a week old.
  "$PY" - <<'PRUNE' || echo "   pruning failed; the deploy itself succeeded"
import json, os, re, time
root = "staticfiles"
with open(os.path.join(root, "staticfiles.json")) as f:
    keep = set(json.load(f)["paths"].values())
hashed = re.compile(r"\.[0-9a-f]{12}\.[^./]+$")
cutoff, removed = time.time() - 7 * 86400, 0
for folder, _dirs, files in os.walk(root):
    for name in files:
        path = os.path.join(folder, name)
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        if hashed.search(name) and rel not in keep and os.path.getmtime(path) < cutoff:
            os.remove(path)
            removed += 1
print(f"   removed {removed} stale file(s)")
PRUNE
  echo "== done: ${PREV:0:7} -> ${NEW:0:7} (logged to $LOG)"
}

main "$@"
