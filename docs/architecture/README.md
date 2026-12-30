# ShareBucketList — architecture and operations

> Rules for every agent are in `AGENTS.md` (shared) and `AGENTS.project.md` (this project). This file is the
> feature-level reference: how each part works and the history behind it. Where it disagrees with those two
> files, they win; items listed there under **Known gaps** describe code that doesn't follow the standard yet.

Moved from `CLAUDE.md` on 2026-12-05 (shared standard v2, phase 1). Plan status is in `docs/plans/STATUS.md`;
the dependency-layer table is in `AGENTS.project.md`.

> **Layout:** Django apps live under `apps/` and are imported as `apps.<name>` (Phase 3.5).
> App *labels* (`trips`, `accounts`, …) are unchanged, so model references (`"trips.Trip"`),
> permissions, URL namespaces and template names use the bare name.

## Project

ShareBucketList (`SITE_NAME` in settings): a Django 6 travel site for bucket lists, trips, activities and locations. It uses PostgreSQL and server-rendered templates styled with Tailwind via `django-tailwind`. The site moved from Bootstrap to Tailwind.

## Repository layout

```
manage.py
config/            # settings/{base,dev,prod}.py, urls.py, wsgi.py — not an app, stays at the root
theme/             # django-tailwind app (TAILWIND_APP_NAME = "theme") — stays at the root
apps/              # every project Django app; apps/__init__.py makes it a package
  core/ accounts/ notifications/ media_app/ approval_system/ rewards/
  locations/ activities/ vendors/ events/
  bucketlists/ trips/ reviews/ recommendations/
  pages/ admin_tools/
templates/         # site shell only: base.html, base_marketing.html, partials/, components/
scripts/           # check_layers.py, reset_db.sh, sync_dev_from_prod.sh, backup_prod.sh, restore_check.sh, lib/
docs/              # architecture diagrams
staticfiles/       # collectstatic output (git-ignored; built on each machine)
private_uploads/   # private uploads (role-request documents), outside MEDIA_ROOT; git-ignored
```

Nothing that is a Django app (has an `apps.py`) belongs at the root except `config` and `theme`.

## Commands

The virtualenv is at `.venv/`. `manage.py` uses `config.settings.prod` by default (`config.settings.test` for `manage.py test`; since S2, 2026-12-05). On the dev machine a git-ignored `.envrc` holding `export DJANGO_SETTINGS_MODULE=config.settings.dev` sets the dev settings — run `direnv allow` once. Servers have no `.envrc`. Scripts that run on the dev or backup machine set the dev settings themselves.

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt    # dev: requirements.txt + django-tailwind, browser-reload

python manage.py runserver
python manage.py tailwind start         # Tailwind watcher (theme/static_src, npm run dev) — dev settings only
python manage.py tailwind build         # production CSS -> theme/static/css/dist/styles.css
python manage.py collectstatic          # -> staticfiles/ (git-ignored build output)

python manage.py makemigrations <label> && python manage.py migrate   # label, e.g. "trips"
python manage.py test                   # all apps
python manage.py test apps.locations    # one app (test labels are module paths)
python manage.py test apps.locations.tests.SomeTestCase.test_method   # single test

ruff check                              # lint (CI runs this)
ruff check --fix                        # apply the safe fixes
ruff format                            # format (CI runs --check)
```

Apps with tests use a `tests/` package, Django's built-in runner, no pytest. When patching, mock the full module path
(`mock.patch("apps.trips.views.something")`).

**Adding a new app:**

```bash
mkdir apps/<name>
python manage.py startapp <name> apps/<name>
```

Then, in `apps/<name>/apps.py`, set `name = "apps.<name>"` and pin `label = "<name>"`
(`startapp` writes only `name = "<name>"`, which is wrong here). Add `"apps.<name>"` to
`INSTALLED_APPS` in `config/settings/base.py`, put its templates in
`apps/<name>/templates/<name>/`, and add it to the layer table below and to `LAYERS` in
`scripts/check_layers.py`. Never add `apps/` to `sys.path` to shorten imports.

**Database:** dev uses the machine's own Postgres 17 (Debian package) on `127.0.0.1:5433` since the 2026-11-19 reinstall (it was a Docker container named `postgres` before; a `postgres-dev` container on 5432 belongs to something else). Connection settings come from `.env` (see `.env.example`), which `config/settings/base.py` loads with python-dotenv. The role must own the `travel_site` database and have `CREATEDB` (the test runner makes `test_travel_site` and its parallel copies). `reset_db.sh` below still assumes a container. To reset the database (it takes a backup to `~/db_backups` first):

```bash
set -a; source .env; set +a
./scripts/reset_db.sh [db_name] [db_user] [pg_container]
python manage.py migrate
```

**Dev data is a nightly copy of production.** `scripts/sync_dev_from_prod.sh` dumps production over SSH (read-only there), checks the dump, backs up dev, restores into dev (all dev steps connect with `.env`'s host / port / user / password, so a native server or a container on a mapped port both work), runs `migrate` (re-applies migrations not yet on production), copies new `uploads/` (add-only), compares row counts and prunes its own dumps after 14 days (`~/db_backups/travel_site_{prod,dev_pre_sync}_*.dump`); one line per run in `~/db_backups/sync.log`. It skips while a `manage.py test` run is going. Scheduled by the systemd user timer in `deploy/dev/` (03:30, `Persistent=true`): install with `cp deploy/dev/sbl-dev-sync.* ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now sbl-dev-sync.timer`; run now with `systemctl --user start sbl-dev-sync`; history in `journalctl --user -u sbl-dev-sync`. `loginctl enable-linger james` lets it run while logged out. So anything done only in the dev database is gone the next morning; this is a dev convenience, not a production backup.

**Production backups** (site roadmap R2) live on the homelab machine popsicletoes.us, not here: `scripts/backup_prod.sh` (daily 02:30, user timer `deploy/backup/sbl-backup.*`) dumps production over SSH (read-only), checks the dump, and keeps `~/backups/sharebucketlist/db/YYYY-MM-DD.dump` plus `files/YYYY-MM-DD/{uploads,private_uploads}` rsync snapshots hard-linked to the day before; retention 14 daily / 8 weekly / 12 monthly (`sbl_keep` in `scripts/lib/sbl_common.sh`, tested by `apps.core.tests.test_backup_scripts`); `--check` verifies the machine's prerequisites. Shared helpers (`log`, `fail`, `envval`, `sbl_ssh`, `sbl_dump_prod`) are in `scripts/lib/sbl_common.sh`, used by both scripts. **Restore drill** monthly on the dev machine: `scripts/restore_check.sh <dump>` (throwaway `postgres:17` container, `migrate --check`, row counts; POSTGRES_* in the environment win over `.env`, so dev is never touched). Set-up and restore steps: `scripts/README.md`. No off-site copy yet (decided 2026-10-18).

**Seed reference data** with the idempotent management commands in `apps/locations/management/commands/`. Run them in dependency order: `import_countries`, then `import_regions`, then `import_cities`, then `import_national_parks` / `import_sports_venues`, then `populate_flag_emojis`, then `country_flags` (each country's flag as its picture: country-flags plan C1, `apps/locations/flags.py`; `--dry-run`, `--country XX`; idempotent; a photo a country had stays in `Media`, listed). Imported rows are marked approved automatically.
`manage.py check_countries [--country XX]` (country-flags plan C2; monthly cron on production, `scripts/README.md`) compares
our countries with REST Countries (`apps/locations/restcountries.py`, `urllib`, `RESTCOUNTRIES_API_KEY` as a Bearer header,
never in a URL or log; three requests a run with `response_fields`, 429 waits and retries, 401 / 403 stop) on name
(their common / official / alternates), ISO-3, currency code (ours one of theirs; others noted) and name, calling code
(ignoring + / spaces / dashes) and continent; prints the differences, ours they don't know and theirs we don't have;
exit 0 / 1 (something differs) / 2 (API error or no key). **Stores nothing** (their terms: three days at most) and
shows nothing on the site (else they ask for a credit).

## Testing
- `manage.py test` uses `config/settings/test.py` (when `DJANGO_SETTINGS_MODULE` isn't set): MD5 password
  hashing (the real hasher made each test that creates accounts take seconds), locmem email, geocoding off,
  no dev-only apps. The full parallel run takes about 70 seconds (was ~11½ minutes before R12).
- **Lint and format:** `ruff check` and `ruff format --check` (config in `ruff.toml`; `ruff` is pinned in
  `requirements-dev.txt`). `ruff check --fix` applies the safe fixes; `ruff format` reformats. Run both before
  finishing a change — CI fails otherwise.
- **CI** (`.github/workflows/test.yml`, site roadmap R12) runs on every push to `main` and on pull requests into
  it (R23, for Dependabot): `pip-audit -r requirements.txt` (fails on any known vulnerability; an unfixable one
  goes in `.pip-audit-ignore`, one ID per line with a `#` reason), Ruff (lint and format check), layer check, `makemigrations --check`,
  `check --deploy` with dummy production env, the full suite on a fresh Postgres 17, and a check that the
  committed Tailwind CSS matches a fresh `tailwind build`. A failure emails the pusher; `gh run list` /
  `gh run watch` show it from here. **Dependabot** (`.github/dependabot.yml`) opens one grouped PR a month for
  the pip pins and one for the Actions versions.
- **Timing:** `manage.py perf_report [--trip <pk>] [--runs 3]` (R23, `apps/pages`) prints queries and median ms
  for the trip page, Settings, Bookings, the booklet (HTML / PDF), the calendar feed, search, the events calendar, the
  sitemap and a city page + What's on, rendered as a staff user inside a rolled-back transaction (nothing
  saved). Run it on dev's copy of production before and after a performance change.
- Always run tests with `--keepdb` and `--noinput`.
- While iterating on a change, run only the affected app's tests:
  `.venv/bin/python manage.py test apps.<app> --keepdb --noinput`
- Before finishing a task, run the full suite in parallel:
  `.venv/bin/python manage.py test --keepdb --parallel --noinput`
- If a test fails only under `--parallel`, report it as a test-isolation
  bug rather than dropping the flag.
- After adding a migration, drop the parallel test copies (`test_travel_site_1` … `_N`) or run once
  without `--keepdb`: `--keepdb` migrates the main test database but reuses existing copies as they
  are, so the parallel run fails on missing columns (seen with trips 0032).
- A test that needs real transactions (stepping migrations back and forth) subclasses
  `apps.core.testing.RestoringTransactionTestCase`, never plain `TransactionTestCase`: a plain one
  empties every table when it ends, including rows data migrations seeded (place types, notification
  kinds), and with `--keepdb` the emptied parallel copies break the next run.
- A migration test that steps an app back (e.g. `trips` to 0022) must also pin every *other* app whose
  newer migrations need that app's newer state — today `rewards` (0003 runs after trips 0042) and `reviews`
  (0004 depends on today's trips); and one that steps `activities` back must pin `trips` (0043: trips 0044 needs
  today's activities and locations), and one that steps `locations`, `activities` or `events` back must pin
  `catalogue_notes` to zero (`("catalogue_notes", None)`: its 0001 needs today's catalogue) — or the old state can't be reached and the test errors (and a failed
  migration test can leave the parallel copies half-migrated, which hangs the next parallel run: drop
  every `test_travel_site*` database and rerun).
- `tblib` (in `requirements-dev.txt`) lets the parallel runner report a failing test's traceback;
  without it the run dies with "cannot pickle 'traceback' object" and hides which test failed.

## Deploying (staging / production)

`config.settings.prod` refuses to start without a real `DJANGO_SECRET_KEY` (≥ 50 chars, not
`django-insecure…`) and `DJANGO_ALLOWED_HOSTS`. It assumes nginx terminates TLS and sets
`X-Forwarded-Proto` (`SECURE_PROXY_SSL_HEADER`), redirects to HTTPS, uses secure cookies, sets
HSTS to a year (`SECURE_HSTS_SECONDS`, default 31536000; use 3600 on a brand-new domain) and logs to stderr (systemd journal).
`security.W005` / `W021` (HSTS subdomains/preload) are silenced on purpose until HTTPS is proven on
the real domain. `django-browser-reload` is dev-only (`dev.py`; not in `requirements.txt`), and its
`/__reload__/` URLs exist only when it is installed.

**Error emails and health** (site roadmap R3): `DJANGO_ADMINS` in `.env` (`James <j@…>, …`; parsed by
`apps.core.settings_helpers.parse_admins` into `ADMINS`; empty = off; sender `SERVER_EMAIL`) receives
`django.request` errors through `apps.core.alerts.AlertEmailHandler` (prod.py `LOGGING`), never Django's
`AdminEmailHandler`: subject = exception type + innermost file:line, body = method, path (no query
string), user id, time and the traceback **without** locals — no POST data, cookies, headers or settings
(forms hold passport and loyalty numbers). One email per distinct error per hour; repeats go only to the
journal and the next email says "+N more" (counts in the `alerts` FileBasedCache in `/tmp`, shared by the
gunicorn workers). `/healthz/` (`apps.core.health`, name `healthz`): 200 `ok` when `SELECT 1` works and
the static manifest resolves `css/dist/styles.css`, else 503 `unavailable` (reason logged as a warning,
never mailed); plain text, no login, `no-store`. `deploy.sh`'s live check requires it; James's uptime
monitor watches it.

**Emails from scripts and scheduled jobs go to `DJANGO_ADMINS`** (rule set by James 2026-10-27). Any script, cron
line, systemd timer or management command that needs to tell James something mails Django's `ADMINS` (from
`DJANGO_ADMINS`) — never a new per-script address setting, never a crontab `MAILTO`. Plan and mechanism:
`docs/plans/script-emails.md` (`apps/core/job_mail.report`, `manage.py notify_admins`, `sbl_notify` / `fail()` in
`scripts/lib/sbl_common.sh`, `scripts/run_job.sh` for cron lines). Bodies carry no secrets or personal data.
Built in M1: `job_mail.report(subject, body)` sends from `SERVER_EMAIL` to `ADMINS` with `[ShareBucketList job] `
(not prod's error prefix), nothing while `ADMINS` is empty, never raises; `notify_admins --subject …` (body on stdin,
exit 0 even when mail fails); `sbl_notify SUBJECT` (stdin) uses `$SBL_NOTIFY_APP` / `$APP`'s `manage.py` and `.venv`
(settings `$SBL_NOTIFY_SETTINGS` / `$DJANGO_SETTINGS_MODULE`), else `sendmail -t` with that `.env`'s `DJANGO_ADMINS` /
`SERVER_EMAIL`, else a log line; `sbl_notify_how` says which (`backup_prod.sh --check` shows it); `fail()` mails the
failure and the log's last 30 lines; the staging sync reports through production's app and settings (staging's
mail goes to the console). `run_job.sh NAME [--report-on N] -- cmd` logs to `~/logs/sbl-jobs/NAME/` (60 days), quiet on
0, mails otherwise; `check_countries --email` mails its differences itself and exits 0. The crontab lines are in
`scripts/README.md`; tests `apps.core.tests.test_job_mail` (a fake app / fake sendmail).

**Visit statistics:** the shared box's self-hosted Umami (`analytics.tazcomputer.com`, cookieless) via
`templates/partials/_analytics.html` in both bases. `ANALYTICS_SCRIPT_URL` / `ANALYTICS_WEBSITE_ID` are empty in
`base.py` (dev and tests never count), filled in by `prod.py` and emptied again by `staging.py`. No SRI (our own
server; its script changes with Umami upgrades — the upkeep SRI test skips template-variable URLs); query strings
and fragments aren't sent, Do Not Track is honoured, and addresses holding a secret (`core.context_processors.ANALYTICS_SKIP`:
shared trips, invites, password reset, email verification, unsubscribe) get no script — add any new token URL there.
The privacy page's section 5 describes it.

**Live:** https://sharebucketlist.com on `james@tazcomputer.com` (shared Debian 13 box that also hosts
soho, score, tazcomputer, umami, excalidraw). Repo at `/var/www/travel_site` (owner www-data,
group-writable; `james` is in group www-data), gunicorn 2 workers as `travel_site.service` on
`/run/travel_site/travel_site.sock`, nginx site `/etc/nginx/sites-available/sharebucketlist.com`
(certbot TLS, `www` -> apex), Postgres 17 database/role `travel_site` on 127.0.0.1, outbound mail
via smtp2go. `sudo` there needs a password, so service/nginx changes are run by James.

**Staging** (site roadmap R16): https://staging.sharebucketlist.com on the same server — `config.settings.staging`
(prod settings; mail goes to the console, never out; a yellow staging bar; `X-Robots-Tag: noindex`; its own
`/tmp` cache folders), service `travel_site_staging` (1 worker), folder `/var/www/travel_site_staging`, database and
role `travel_site_staging`, nginx with **basic auth** over the whole site (`deploy/staging/`; setup in its
README). `scripts/sync_staging_from_prod.sh` (James's crontab, nightly) restores production into it and runs
`scripts/staging_disguise.sql` (emails → `user<id>@staging.invalid`, phones and travel-document numbers blanked,
contact/invite emails disguised; no `private_uploads`), then refuses to finish if any real email is left.
`bash /var/www/travel_site_staging/scripts/deploy_staging.sh [branch]` puts a branch on staging through the same
`deploy.sh` (which reads `SBL_APP` / `SBL_SITE` / `SBL_SETTINGS` / `SBL_SERVICE` / `SBL_CURL_AUTH`, defaulting to
production). Sign in there as `user<id>@staging.invalid` with your usual password.

**Deploying an update:** push to `main`, then on the server `bash /var/www/travel_site/scripts/deploy.sh`
(asks for sudo first, then pull, requirements, `check --deploy`, `pg_dump` + migrate when migrations are
pending, `collectstatic` **without** `--clear` so the still-running app keeps its old hashed files,
restart, a live check that exits 1 if the home page or stylesheet isn't 200, then prunes hashed static
files the manifest no longer uses once they're a week old). A `--clear` before a restart that never
happened once left the site unstyled. Production uses `ManifestStaticFilesStorage`:
CSS/JS are served under content-hashed names, so a restart after `collectstatic` is required and a
`{% static %}` path that doesn't exist is a 500 (not a broken image) — check new static references
exist. `staticfiles/` is build output and is not committed; never rely on files that exist only there.

First-time setup on a fresh Debian box (repo at `/var/www/travel_site`, where `manage.py` is):

```bash
git clone git@github.com:jjennings308/django-travel-site.git /var/www/travel_site && cd /var/www/travel_site
cp .env.example .env        # set DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS, DJANGO_CSRF_TRUSTED_ORIGINS,
                            # SITE_URL, DJANGO_DEBUG=False, POSTGRES_*, EMAIL_* (that box's SMTP provider)
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
sudo chown www-data:www-data .env uploads
export DJANGO_SETTINGS_MODULE=config.settings.prod
.venv/bin/python manage.py check --deploy && .venv/bin/python manage.py migrate
.venv/bin/python manage.py collectstatic --noinput
sudo cp deploy/travel_site.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now travel_site
sudo cp deploy/nginx-travel_site.conf /etc/nginx/sites-available/travel_site   # edit server_name/certs, symlink, nginx -t, reload
```

The built Tailwind CSS is committed and gathered by `collectstatic` from the `theme` app. Production cannot rebuild it: the `tailwind` app is installed only in `dev.py` and `django-tailwind` is only in `requirements-dev.txt`, so `manage.py tailwind …` does not exist there and the box needs no Node. Always run `tailwind build` in dev and commit `theme/static/css/dist/styles.css` with any template or CSS change. Verify with
`DJANGO_SETTINGS_MODULE=config.settings.prod python manage.py check --deploy` (expect "no issues (2 silenced)").

## Architecture

### Settings and URLs
- `config/settings/{base,dev,prod}.py`. `base.py` reads env vars, including all outgoing-mail settings (`EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`/`EMAIL_USE_SSL`, `EMAIL_HOST_USER`/`EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`); the provider differs per machine, so never hard-code it, and never put credentials in settings files. `dev.py` and `prod.py` override `DEBUG`, `ALLOWED_HOSTS`, `SITE_URL` and `EMAIL_BACKEND`.
- `config/urls.py` mounts each app under its own namespace (`pages:` for home/dashboard/about, `locations:`, `activities:`, `trips:`, `bucketlists:`, `events:`, `rewards:`, `staff:`) with `include("apps.<name>.urls")`. Use namespaced names with `reverse` and `{% url %}`. `apps.accounts.urls` (login, register and so on) is not namespaced. Staff-only views live in `apps/accounts/staff_urls.py` under `/staff/`. `/staff/` itself is the **staff dashboard** (`pages:staff_dashboard`, `apps/pages/staff.py`, gated by `User.can_access_staff`, linked from the header user menu): site stats plus a "needs attention" list (pending approvals vs the `ApprovalSettings.review_sla_hours` target, role requests, events with an unlisted city, cities missing a region, yearly activities with no upcoming event, unlinked activity places, leftover HEIC media, placeholder emails, legal placeholders). Add new staff to-dos there as another entry in `_attention()`. **CSV import/export** (`/staff/import/`, `admin_tools:import`, same gate): upload countries, regions, cities, places (POIs), activities or events (in that order; each looks up the earlier ones) → preview (new / update / error per row, nothing saved) → confirm; templates at `admin_tools:import_template`; `admin_tools:export` (and `manage.py export_catalogue [dir]`) writes the published items in the same columns, so an export can be edited and re-imported. `apps/admin_tools/importers.py` describes each kind once in `KINDS` and maps columns to the normal `ActivityEditForm` / `EventForm` (locations use small model forms there) (names looked up for category, country, region, city, activity) so imports obey the same validation; an activity matches by name, an event by name + start date, a country by ISO code, a region by name within its country, a city by name + region within its country (cities are unique per region — `city_unique_name_region_country`, so Kansas City MO and KS both exist; a same-named city needs the `region` column, and a row naming a region fills it in on a region-less match; new city slugs carry the region code, `kansas-city-ks-us`), a place by name within its city (ignoring capitals), and blank cells keep existing values. An event city not in the catalogue becomes a typed town. Imported rows are published (activity `source="import"`). The upload waits in the session between preview and confirm. **Dates in these CSVs are `m/d/yyyy`** (rule added 2026-10-23: `9/18/2027`, no leading zeros — what Excel shows and opens as a date in a US locale): export writes them that way, the templates' example rows use them, and the error says "use M/D/YYYY"; import still also accepts `yyyy-mm-dd` and the other `DATE_FORMATS`, so older exports re-import. Never accept `d/m/yyyy`. Times stay `20:00` / `8:00 PM`. Converted 2026-10-23 (`importers.DATE_FORMATS` lists M/D/YYYY first; `test_import` checks export, template and the refused day-first date; the import page and `running-the-site` say so).
- `AUTH_USER_MODEL = 'accounts.User'` (a label reference — no `apps.` prefix). Login accepts a username or an email (`apps.accounts.backends.EmailOrUsernameBackend`).
- Settings that hold **module paths** (`INSTALLED_APPS`, `MIDDLEWARE`, `TEMPLATES` context processors, `AUTHENTICATION_BACKENDS`, logging handlers) use `apps.<name>.…`. Settings that hold **labels** (`AUTH_USER_MODEL`, `"label.Model"` strings, permission strings like `"accounts.can_access_staff_dashboard"`) do not.

### Private files
Uploads that must not be public (role-request `supporting_documents`) use `apps.core.storage.private_storage` (root `PRIVATE_MEDIA_ROOT` = `private_uploads/`, outside `MEDIA_ROOT`, so nginx's `/media/` never serves them; no `.url`). They are downloaded through access-checked views (`role_request_document`: the requester and staff, 404 otherwise). `deploy.sh` creates `private_uploads/` with mode 2770. Any new sensitive upload should use the same storage and a view. The `ui_theme` cookie is HttpOnly, SameSite=Lax and Secure over HTTPS. `deploy/` holds the live nginx site and systemd unit (2 workers).

### Shared base models (`apps/core/models.py`)
App models are built from abstract mixins: `TimeStampedModel`, `UUIDModel`, `SlugMixin`, `SoftDeleteModel`, `PublishableModel`, `FeaturedContentMixin`. Generate slugs with `apps.core.utils.generate_unique_slug`. Other helpers under `apps/core/utils/` handle breadcrumbs, currency, imperial/metric conversion and age. **HEIC/HEIF:** `pillow-heif` is registered in `CoreConfig.ready()`, and `apps/core/signals.py` (a `pre_save` on every model, via `apps.core.utils.images.convert_heic_uploads`) stores any newly uploaded `.heic`/`.heif` file as JPEG — upright, metadata (incl. GPS) dropped — because only Safari displays HEIC. `Media.save()` converts first so its size/extension/MIME describe the JPEG. `docs/architecture/` has Mermaid diagrams of the intended app-dependency direction and FK ownership. Check them before adding cross-app foreign keys.

### Approval / moderation (`approval_system`)
User-submitted content inherits the `apps.approval_system.models.Approvable` mixin. It adds `approval_status`, priority, submitted/reviewed-by fields and an `ApprovalLog` audit trail. Admin classes add `ApprovableAdminMixin`. When filtering for public visibility, use `approval_status=ApprovalStatus.APPROVED`.
- `locations` models (Country, Region, City, POI) still carry the old `ReviewableMixin` (`status` field) next to `Approvable`. A migration from the old system is in progress (see `apps/approval_system/MIGRATION_GUIDE.md`). New code should use the `Approvable` fields. Both mixins define `approve()` / `reject()` / `request_changes()` and `ReviewableMixin` comes first in the MRO, so its versions set the legacy `status` and then call `super()` to reach `Approvable` (which owns `approval_status` and `ApprovalLog`). Keep that `super()` call, or approvals silently stop moving locations out of the pending queue.
- `Activity` also uses `Approvable`. App-level docs are in `apps/approval_system/*.md` and `apps/accounts/docs/`.
- **Catalogue notes** (`apps/catalogue_notes`, layer 3 after `events`; plan `docs/plans/catalogue-notes.md`): a
  `CatalogueNote` (`Approvable`; exactly one of `poi` / `activity` / `event` / `city` (catalogue_notes 0003; a city's
  form drops closed days and book ahead), `catalogue_note_one_target`; tone tip /
  warning / critical, text, `closed_weekdays` (0 = Monday), `book_ahead` + `book_ahead_unit`, `booking_url`,
  `checked_on`) is a fact a traveller should know about a place, activity or event. Members' notes are pending until
  approved in the "Catalogue notes" queue (catalogue_notes 0002); staff's are published. `services.notes_for(target,
  user)`: own, then inherited — an event's activity and venue (`Event.poi`), an activity's venue — each inherited one
  marked `from_name`; approved for everyone, plus a member's own pending ones, everything for staff. The **Good to
  know** card on place / city / activity / event pages is the shell partial `partials/_catalogue_notes.html` (loads
  `catalogue_notes:for_target` after the page, as reviews do, so the catalogue apps never import it); add / edit /
  delete (writer until approved, staff always) and report ("Out of date?", `content_reported` to staff). Listed in the
  staff dashboard's approvals; `/notes/` is disallowed in robots.txt.
- **Lifecycle:** an *activity* is an undated idea ("Go to Oktoberfest") with an optional catalogue place (`country` / `region` / `city`; a city fills in the other two on save; `suggested_location` is free text for unlisted places, `place_name` renders either) and `recurrence` (anytime / yearly / seasonal / once) plus `usual_months`. A recurring activity has **one event per occurrence** (Oktoberfest 2026, Oktoberfest 2027), never one repeating event: each year has its own dates, prices, approval, bucket items and trips (`Event.is_recurring` is unused). On an event of a yearly activity, "Add <next year> dates" opens `/events/add/?copy=<pk>` with the dates moved a year on (or links next year's event if it exists); for a several-times-a-year (`seasonal`) activity such as a team's home games it is "Add another date" (`?copy=<pk>&another=1`: same details, date blank) — `events.views._next_date_link`. An activity may name a `venue` (a POI; fills in its city), events have `poi` as their venue (on `EventForm`, pre-filled from the activity), and the CSV import has activity `venue` / event `place` columns. The activity page's Dates card groups events by season (`Activity.dates_by_season` / `season_label`: when `usual_months` wraps New Year a January game belongs to the season that started the autumn before, "2026–27") with past dates folded away. The region/city selects are filtered by country in the browser by `locations/country_filter.js` + `apps.locations.widgets.CountryTaggedSelect` (also used by the city admin). An *event* is a dated occurrence of it (`Event.related_activity`, e.g. Oktoberfest 2027; `/events/?activity=<slug>` lists an activity's dates and `/events/add/?activity=<pk>` pre-fills one); a *trip* is the plan for going. Activities and events share ONE category list (`activities.ActivityCategory`; `EventCategory` was removed in events 0005/0006, which copied categories across by name). An event with no category takes its activity's. The activity page links to its dates via the shell partial `partials/_activity_dates_links.html` (`url … as`), so activities doesn't depend on events. Tags are on activities only (`ActivityTag`; `EventTag` removed in TG1): an event shows and filters by its activity's tags; `?tag=` on the activity list, the event list and search; CSV `tags` column (`; `-separated names, existing tags only).
- **One look for activities, events and places:** detail pages (place pages since ux-consistency V4) use the shared `partials/_detail_header.html` (banner with picture or clay background, category, title, date/recurrence and place, approval badge with a one-line explanation) and the same layout (sections left; Quick Info and Actions cards right); list pages (`activity_list`, `my_activities`, `event_list`, `my_events`) use the shared `partials/_catalogue_card.html`. Change both through those partials. (`my_activities.html` used to be a symlink to `activity_list.html`; it is a real template now.)
- **Pictures:** activities and events have an optional `featured_media` (FK to `media_app.Media`, like places). Their forms use `apps.media_app.forms.PictureFormMixin` (`setup_picture()` in `__init__`, `save_picture(user)` after save; views pass `request.FILES`, templates use `enctype="multipart/form-data"` and `partials/_picture_field.html`): an upload becomes a `Media` row attached to the object, scaled to at most 2400 px (`apps.core.utils.images.shrink_image`), max 20 MB (nginx allows 25). A new event of an activity starts with the activity's picture (`Event.save()` on create, so the form, CSV import and admin all do it; the same `Media` row), and an event copied to next year keeps last year's picture instead; either is replaced for that event only by uploading one (or removed with "Remove the current picture"). **Shown picture:** templates use `display_media`, never `featured_media`, for activities and events: their own picture, else (events) the activity's, else the place's — venue, city, region, country (`PICTURE_PATHS`, walked by `apps.media_app.pictures.first_media`, images only). List views `select_related(*Model.PICTURE_RELATED)` so cards cost no extra query; edit forms still show only the object's own picture.
- `Event` uses `Approvable` too, plus `created_by`. Users submit events at `/events/add/` (staff publish directly); a submission is `pending` and visible only to its creator and staff (`Event.objects.visible_to(user)` / `event.is_visible_to(user)`, 404 otherwise) until approved in the "Events" approval queue (seeded by `events` migration 0003, with starter `EventCategory` rows). Creators can edit/delete until approval; editing a rejected or changes-requested event re-submits it.

### Users, roles and per-user settings
- **Sign-up** (site roadmap R14): `SIGNUP_MODE` (`.env`, default `invite`; `open` lets anyone register).
  In invite mode `accounts.views.register` needs a usable `accounts.SignupCode` (`?code=` / the form's
  `signup_code`; made in the admin, each sign-up uses one) or the session key `signup_allowed_until`, which
  the trips invite page sets for a signed-out visitor holding an open invite (a string contract — neither
  app imports the other); otherwise `accounts/register_closed.html`. Staff creating accounts are exempt.
  The sign-up form no longer has role boxes; Settings links **Request a role**. The dashboard's first-run
  **welcome** (`pages.views._welcome`: add a goal, start a trip, invite someone; hidden when all done or with
  Hide this → `User.welcome_dismissed_at`) links the `getting-started` guide.
- **Login history** (decided by James 2026-12-07; accounts 0021): `accounts.LoginEvent` (`login_events`: user, `at`,
  `succeeded`, `reason`, `ip`, `user_agent`) written by `accounts.services.record_login` from the `user_logged_in` /
  `user_login_failed` signals (`AccountsConfig.ready()`; a failed attempt only when the typed name matches one account
  — `account_for_failed_login`; never the typed text or the password; never raises). Settings → Recent sign-ins (10),
  the staff account page's Sign-ins (25 + failed in 24 h), a read-only superuser admin, `login_history.json` in Your
  data; `device` via `accounts/devices.describe`. Kept `LOGIN_HISTORY_DAYS` = 90: `manage.py prune_login_history`
  nightly. Tests `accounts/tests/test_login_history.py`. Plan `docs/plans/done/login-history.md`.
- **Changing your email** (decided by James 2026-12-06; no migration): `change_email` (`/accounts/email/change/`,
  `ChangeEmailForm`: new address — not the current one, not another account's, ignoring capitals — and the password;
  5 POSTs an hour per IP) → `accounts/services.request_email_change` mails a `django.core.signing` link
  (`{user, old, new}`, salt `accounts.change_email`, `EMAIL_CHANGE_DAYS` = 3) to the **new** address and shows
  `change_email_sent`; nothing changes yet. `change_email_confirm` (`/accounts/email/confirm/<token>/`, signed in or out;
  in `ANALYTICS_SKIP` and `legal.EXEMPT_PREFIXES`) → `confirm_email_change`: refuses expired / tampered (`invalid`),
  an account whose email is no longer `old` (`used` — so a link works once) and an address another account has taken
  meanwhile (`taken`); else saves the email and mails the old address a notice with the new one masked (skipped for
  `@noemail.invalid` placeholders; mail errors logged, never raised). Staff change it in the admin for someone locked
  out (`running-the-site`, Member accounts). Guide `your-account`. Tests `accounts/tests/test_change_email.py`.
- Roles are Django Groups: `Vendors` and `Content Providers`. Users request a role through `accounts.RoleRequest`, and approving the request adds them to the group. Staff are the `Staff` group, which carries the `accounts.can_access_staff_dashboard` permission (accounts 0020, S8, 2026-12-06; never give the permission to a person). Staff pages use `apps.core.staff.staff_only`; `apps/pages/tests/test_staff_pages.py` finds every such view and checks its gate and its help link. Check access with the `User` properties `is_vendor`, `can_access_staff` and `can_access_*_dashboard`.
- Per-user data is spread over `Profile`, `AccountSettings` (`user.settings`: units, currency, language, timezone, theme) and `TravelPreferences` (`user.travel_preferences`). `UserPreferences` is the older combined model and was split into these.
- Request-time plumbing:
  - `apps.core.middleware.UserTimezoneMiddleware` activates the zone chosen in Settings (`AccountSettings.timezone`,
    `user.settings` — the row UserThemeMiddleware also reads, so one query). Until R21 it read the deprecated
    `UserPreferences`, which nobody has, so every reader was UTC.
  - `UserThemeMiddleware` sets `request.theme` and the `ui_theme` cookie.
  - Context processors in `apps/core/context_processors.py` expose `user_units`, `user_currency`, `user_theme`, `user_travel_styles` and similar to every template.
  - `apps/core/templatetags/conversion_tags.py` provides unit and currency filters that use these values (`{% load conversion_tags %}` — tag libraries load by name, not path).

### Templates and styling
- Site-level templates are in `templates/`: `base.html` (Tailwind app shell with header, sidebar and messages), `base_marketing.html` (public pages), `partials/` and `components/`. App templates extend `base.html`. The one shared component is `components/feedback/empty_state.html`; see `templates/components/README.md`.
- App templates live in `apps/<name>/templates/<name>/` and are still referenced as `"<name>/…html"` (e.g. `trips/trip_detail.html`); the `apps/` directory never appears in a template name.
- Detail and list views pass `breadcrumb_list` (built with `apps.core.utils.breadcrumbs`); templates fill `{% block breadcrumbs %}{% include "partials/_breadcrumbs.html" with breadcrumbs=breadcrumb_list %}{% endblock %}`, which `base.html` renders above the messages. Pages without a `breadcrumb_list` (every trips page) write their trail in the template with `{% load breadcrumb_tags %}{% breadcrumbs %}<a href="…">Trips</a><a href="…">{{ trip.name }}</a><span>Bookings</span>{% endbreadcrumbs %}` (`apps/core/templatetags/breadcrumb_tags.py`, ux-consistency V2): the same partial, chevrons, hidden in the item panel (`data-panel-hide`); a trail ending at its parent keeps that last crumb a link. The old `<nav class="crumbs">` is gone. **One look for pages** (V2): page titles use `partials/_page_header.html` (`title`, `subtitle`, `actions_template`, `badge_template`; `sbl-page-title` / `sbl-page-subtitle`), a title inside a centred card (confirm, delete, small form pages) `sbl-dialog-title`, and trips' `page-title` / `hero-title` match `sbl-page-title`; every catalogue and bucket-list list page wraps its fields in `{% load filter_tags %}{% filter_bar count=… ignore="sort" keep="activity" %}…{% endfilter_bar %}` (`partials/_filter_bar.html`: applies on a select / tick-box change, Go, Clear while filtered, the count); empty lists use `components/feedback/empty_state.html` (icon, title, message, `action_url` / `action_text`, optional secondary, `card=False`; plain values, resolve URLs first); labels, buttons, headings and titles are sentence case ("Log in", "Add a city"); trips badges are `text-xs` sentence case. `pages/tests/test_page_style.py` walks every argument-free URL as a member and as staff and fails on an `<h1>` without one of the title classes (banner allowed: the public home page) and on a list page without the filter bar. Paginated lists use `{% include "partials/_pagination.html" %}` (needs `page_obj`; `{% querystring %}` keeps the filters).
- **Bootstrap is not loaded.** `base.html` dropped Bootstrap's CSS/JS in `ddd00d7`; any template still using its classes (`row`/`col-*`, `btn`, `card`, `list-group`, `badge bg-*`, `form-control`, `data-bs-*`) renders unstyled. Convert to Tailwind plus the shared `sbl-*` components in `styles.css` (`sbl-card`, `sbl-btn` + `-primary`/`-secondary`/`-accent`/`-danger`/`-outline`, `sbl-input`, `sbl-label`, `sbl-badge-*`, `sbl-alert-*`, `sbl-list`, `sbl-table`, `sbl-page-title`). Interactive bits use Alpine.js (loaded in `base.html`). All live templates are converted (site shell, `pages`, `locations`, `accounts`, `rewards`, `activities`); form widgets set `sbl-input` / `sbl-check` in `forms.py`. The unused Bootstrap-era templates were deleted.
- Tailwind source is `theme/static_src/src/styles.css`, using Tailwind v4 (`@import "tailwindcss"`) with the **typography** plugin loaded (`@plugin "@tailwindcss/typography"`, for the Help guides' `prose`). The forms plugin and DaisyUI are in `package.json` but deliberately not loaded (forms would restyle every input on the site). `@source` globs cover `templates/` and `apps/*/templates/`; the brand palette is a `@theme` block (`earth-*`, `warm-*`, and `accent-*` = clay, which the trips components use); there is no `tailwind.config.js` (v4 doesn't read one; deleted in ux-consistency V1 with the unused `core/css/design-system*.css` / `site.css`). **One warm palette** (V1): `.trips-ui` re-points every `--color-zinc-*` at the matching `--color-warm-*`, so the trips templates' and components' zinc classes (kept: tests assert them) draw warm; `warm-500` is `#786A5F` (4.9:1 on `warm-50`, 5.2:1 on white) for secondary text, `warm-400` is for decoration only (icons, chevrons, separators), and white-text buttons use clay, olive or `earth-ochre-dark` — never ochre, sage or tan (`sbl-btn-accent` is ochre-dark); `pages/tests/test_tokens.py`. The old hand-written `!important` utility block is gone (it overrode every `hover:`/responsive variant); don't add `!important` utilities back. The built `theme/static/css/dist/styles.css` is committed: rebuild with `python manage.py tailwind build` (dev only) after template or CSS changes. `base.html` / `base_marketing.html` link it with `{% static 'css/dist/styles.css' %}` (not django-tailwind's `{% tailwind_css %}` tag, so production needs no tailwind app); in DEBUG a `?v=` from the `site_branding` context processor defeats browser caching.
- **Trips pages are scoped.** (Since standards-alignment S3 the scoped `.btn`, `.card`, `.badge-*` and form-control rules share the `sbl-*` rules — see `AGENTS.project.md`.) Every trips template extends `trips/base_trips.html`, which sets `content_class` = `trips-ui` (and a default `wrap_class` width) on `base.html`'s content area. The itinerary component layer (`.card`, `.btn`, `.badge-*`, `.callout-*`, `.chip`, form controls) and its `@media print` rules are written as `.trips-ui …` in `styles.css`, so they never restyle other apps' templates. Tests assert those class names. Site header, sidebars and footer carry `print:hidden`.
- Icons: Bootstrap Icons (`bi bi-*`) and flag-icons, both loaded from a CDN.
- **CDN files are pinned with SRI** (R23): every external `<script src>` / stylesheet `<link>` names an exact
  version and carries `integrity="sha384-…"` (or sha512) and `crossorigin="anonymous"` — Alpine 3.17.4, Bootstrap
  Icons 1.11.0, flag-icons 7.2.3 (npm path), Leaflet; `apps/pages/tests/test_upkeep` fails otherwise. To update
  one: change the version, hash the exact file (`curl -s URL | openssl dgst -sha384 -binary | openssl base64 -A`)
  and, since the offline worker caches CDN files, bump the cache name in `core/sw.js` **and**
  `trips/partials/_offline.html` (now `sbl-offline-v3-` → `v4`; a test checks they match). Dependabot doesn't cover them.
  The worker never stores or serves an opaque (no-cors) copy, and Save for offline fetches CDN files with CORS: an
  opaque copy fails the page's SRI check, which stopped Alpine and every menu on trip pages (fixed 2026-11-15, v3).
- **Settings' selects** (was Edit trip) load each option list once per page (`trips.forms.share_choices`, R23; a
  ModelChoiceField re-queries on every render), so the page's count doesn't grow with rows
  (`test_upkeep.EditTripQueryTests`, pinned at 19; 60 with the formsets before edit-by-day E3, 23 with All stays &
  legs, which moved to Bookings in day-first P7).
- **Dates and times on forms always use the browser's pickers** (rule added 2026-10-23). Every form field
  that takes a date, a time or a date-and-time — model forms, plain forms, formsets, fields added in
  `__init__` — renders as a native picker, never a plain text box:
  - date → `<input type="date">`, value format `%Y-%m-%d`;
  - time → `<input type="time">`, format `%H:%M` (no seconds);
  - date and time in one value → `<input type="datetime-local">`, format `%Y-%m-%dT%H:%M`.
    Trip leg times (`LocalDateTimeField`, incl. the return trip's) use this widget for the wall-clock time
    and keep their zone select beside it; the field's lenient parser stays, so older typed formats and an
    explicit offset still parse.
  - A model that stores date and time separately (an event's `start_date` + `start_time`) gets two inputs
    side by side, not one `datetime-local`.
  Use the shared widgets in `apps/core/widgets.py` (`DateInput`, `TimeInput`, `DateTimeLocalInput`, which
  set the type, the format and the site's input class) rather than repeating `attrs={"type": "date"}`.
  Free-text "when" fields that aren't dates stay text (`BookingTask.due_note`, `target_season`, "mid-morning"
  in narrative). The Django admin keeps its own date widgets. `apps/core/tests/test_date_pickers.py` imports
  every `apps/*/forms.py`, builds each form (with the arguments its tests use, else from `base_fields`) and
  fails on any date / time / datetime field whose widget isn't one of these; a deliberate exception goes in
  its allow-list with a one-line reason. Converted 2026-10-23: every form uses them (trip forms with `styled=False`, since `.trips-ui` styles inputs by type); `LocalDateTimeField` renders `datetime-local` and seeds `2026-01-15T18:00`; the admin's own forms (`DayAdminForm`, `LodgingAdminForm`, `TransportLegAdminForm` date fields) are the allow-list.
- **Phones** (site roadmap R11 phone pass, checked at 390 px): every page fits without sideways scroll —
  tables scroll inside `.scroll-x` (which is `relative`, so absolutely positioned bits inside are clipped by
  it, and bleeds only 16 px into the gutter on a phone), `fieldset { min-width: 0 }` (a fieldset's default
  min-width is its content), grid/flex cards with one-line truncated text need `min-w-0`, and long words
  wrap (`overflow-wrap: break-word` on `body`). Below `sm`, buttons, form fields, clickable chips, menu,
  footer and breadcrumb links are at least 44 px tall (the phone block at the end of `styles.css`); the
  header's icon buttons are `min-h-11 min-w-11`. Keep both when adding pages or components.
- **Travel agent (`apps/agent_desk`; `docs/plans/travel-agent.md`, TA1–TA3):** the business is a `vendors.Vendor` of type Travel agent; an `AgentProfile` (one-to-one with the vendor and the agent's login, never a staff account) makes it our agent. `/travel-agent/` shows it: 404 until **Switched on**, except a staff preview. No address, phone or email is shown. **States served** (`states_served`, US codes) is shown, and with none the profile can't be switched on and isn't shown. `monthly_limit` (20) caps new requests. A host agency is mentioned only when filled in. Linked from About and the sitemap only while on; set up in the admin.
  **Requests** (TA2): `services.py` holds every operation and rule; views, the admin and `agent_desk_jobs` go through it. `offered_to(user)` is everyone once switched on, or the `pilot_members` before; `desk_of(user)` (that agent's own login, open the same way) is the only thing that opens the desk. A `HelpRequest` comes from a trip its member created or from their bucket-list goals (one open per trip; one open without a trip per member, `awaits_trip`), with three required fields, a home state the agent serves, an 18-or-older tick and the accepted notice version (`NOTICE_VERSION`, `_notice.html`). Stages new → working → quoted → booked, or closed with a reason; closed never reopens. A quote is a `Message` with a price, expiry date or PDF (private storage; removed by a `post_delete` signal). New requests pause while away or at `monthly_limit` in 30 days. The reply clock (`waiting_since`) is 2 business days, US Eastern. Alerts name the request by number only. Staff see `/travel-agent/staff/` without message text and give a reason (`ConversationView`) before reading one. Switching off with no pilot members closes open requests (`agent_left`, from the admin). `agent_desk_jobs` (hourly cron) alerts, closes booked requests 14 days after the trip and deletes closed ones after 12 months.
  **In the trip** (TA3): `TripRole.AGENT` gives view, comment and **book** (editors have book too). "book" opens adding journeys, stays, confirmations and documents and ticking off To book; editing or deleting needs `can_change_item` (edit, or book and `added_by` is you; `added_by` on `TransportLeg`, `Lodging`, `Confirmation`). The role is never invited or set (`INVITE_ROLE_CHOICES`): only `services.let_in` (the trip's creator) grants it, an existing role is left alone, and `services.end_access` removes it on every close route. Agents get no change emails, rating prompts or shared travellers, and the trip isn't in their data download or handed to them. Their trip page, booklet and tickets carry `X-SBL-No-Offline`, which `sw.js` never caches. A booked trip gets a "Travel agent" contact with the emergency number.
- **Bucket lists (`apps/bucketlists`):** a `BucketListItem` is the user's thread through the lifecycle, `item.stage` = idea → dated → trip → done. Its "what" is one of: an `activity`, a `city`, an `event` on its own, one or more `pois` (M2M; adding a POI makes it "an activity for them", with an optional `custom_title` as the goal's name), or a custom goal (`custom_title`); `item.kind`, `item.target`, `item.target_url` resolve it. An activity item is dated by picking one of that activity's events (`item.event`, must be `related_activity` of it); other items are dated by `target_date`/`target_end_date`. Adding an event whose activity is already on the list dates that item instead of starting a new one. "Plan a trip" (`bucketlists:plan_trip`) is open to any signed-in user, pre-fills from `item.dates`/`item.place`, creates the `Trip` with an editor grant and sets `item.trip` (the FK lives on the item, so `bucketlists` → `trips`, never the reverse); `item.live_trip` ignores soft-deleted trips. **Several goals can share one trip** (`item.trip` is a plain FK): "Plan a trip" also lists the user's current trips (overlapping dates first) to add the goal to (`bucketlists:add_to_trip`); the trip's Ideas shelf links (shell partial `partials/_trip_goals_link.html`, no query) to `bucketlists:trip_goals`, which lists the user's goals on that trip and lets them add or remove others (adding returns to the shelf); **a goal on a trip is an idea there** (day-first P6): `item.trip_idea` (bucketlists 0007, SET_NULL; `save()` sets `trip` from it) — `_attach` makes or reuses the trip's `TripIdea` about the same catalogue target (`item.idea_target()`: event, activity, city, first POI; else the title; never the personal notes), gives the owner a vote on it and `trip_cities.sync`s, but only when the user may comment (a viewer's goal gets `trip` only); 0008 made ideas for goals already on trips; `bucketlists:remove_from_trip` unlinks. Seeing the trip is enough (a traveller can attach their own goal to a family trip); it changes the goal, never the trip. Migrations 0003–0005 are hand-written (schema / data / drop `poi`) because Postgres refuses index creation after a data change in the same transaction. Items are private to their owner (other users get 404) and `is_public` defaults to False; `/bucketlists/u/<username>/` shows public items only when the owner's `profile_visibility` is `public`. Categories are per user (`item.categories`, through `BucketListItemCategory`). The "Add to bucket list" button is the shell partial `partials/_bucket_add_button.html` (`{% include … with kind="city" obj=city %}`); it uses `{% url … as %}` so catalogue apps render fine without bucketlists — keep lower-layer templates referencing it only that way. `signals.py` keeps `Activity/Event.bucket_list_count` recounted on every save and delete (old and new target, since an item can gain an activity or event after creation). **My dates** (`bucketlists:dates`, sidebar stage 3) lists the user's open goals by `item.dates`: coming up (with Plan a trip), needs a date (activity goals offer that activity's next 3 visible events, picked via `bucketlists:pick_date`), and date has passed. The sidebar (`partials/_sidebar.html`, also the phone drawer; ux-consistency V5) is Home, **Discover** (activities, events, places), then **Your journey** — a numbered rail, each step with its lifecycle stage as a caption: 1 Bucket list · Dream, 2 My dates · Pick a date, 3 Trips · Plan, 4 Adventures · Done, then Albums — then About and Help; nothing folds (the old `sbl-nav-*` localStorage folds are gone); the current link carries `aria-current="page"` and `data-nav` names each (`pages/tests/test_sidebar.py`). The header no longer repeats Dashboard / Bucket list / Trips; events/activities a user *submitted* are under "My contributions" in the header user menu. **Home** (`pages:dashboard`, `/dashboard/`; breadcrumbs start "Home") is `partials/_page_header.html` with the greeting and date and **Plan a trip** / **Add a goal** (`pages/partials/_home_actions.html`), a staff link row, the first-run welcome, then three cards — **Next trip** (`views._next_trip`: countdown or "Happening now", cities, to-dos done as a meter, "N more coming up"), **Bucket list** (`_bucket_card`: done of total, three open goals with their stage) and **Needs you** (`_needs_you`: open to-dos on trips that haven't ended by priority then due, unanswered `reviews.TripRatingPrompt`s, the member's activities / events / cities / places sent back — changes requested or rejected — in the last 90 days) — then Recommended for you (one `sbl-badge-primary` reason) and Badges; no Quick Access, Recent activity or Rewards card (Rewards lives in the Travel profile). 30 queries empty, 34 with data (`test_dashboard.QueryCountTests`). "Add a goal" suggests catalogue matches as the title is typed (`bucketlists:suggest`, JSON: public activities, upcoming visible events, approved cities/POIs), and a custom goal's edit page can link it to one (`bucketlists:link_item`): status, dates, notes and categories stay, `custom_description` is appended to `personal_notes`, `custom_title` is cleared except for POI goals, and a target already on the list is refused.
- **A visitor's list** ("Your list"; `docs/plans/done/visitor-shortlist.md` VS1): signed-out visitors add approved activities, cities, places and events, at most 25, kept in the session for 14 days from the last change. `apps/bucketlists/shortlist.py` owns it, and nothing else touches the session key. It stores (kind, id) only and re-checks visibility with `services.target_for` as an anonymous user, so a withdrawn item drops off (the header count, which makes no queries, catches up when the list is opened). `accounts.signals.account_registered` copies it to the new account at sign-up (not for accounts staff create) and keeps the session copy; `user_logged_in` merges it, then empties it. A claim that fails is logged and never blocks either. The shell gets `your_list` from `bucketlists.context_processors`. A daily `clearsessions` removes expired copies.
- **Help center** (`docs/plans/help-center.md`): guides are markdown files in `apps/pages/help/<slug>.md`
  with a header (`title`, `summary`, `audience` = everyone / editors / staff, `section` — one of
  `helpdocs.SECTIONS` — `order`, `updated` ISO date; no other keys), then a blank line and the body
  (its leading `# Title` is dropped; `##` headings become "On this page" anchors). `apps/pages/helpdocs.py`
  parses them (Python-Markdown: tables, fenced code, toc, sane lists; tables wrapped to scroll on a
  phone; cached by file names and mtimes), `pages:help` (`/help/`) lists them by section under the five
  steps and the FAQ, and `pages:help_guide` (`/help/<slug>/`) shows one with breadcrumbs, On this page
  (3+ `##` headings), the updated date and related guides. `staff` guides are only for
  `User.can_access_staff` (404 otherwise). Guides are trusted, committed content — never secrets,
  server names or deploy steps. Adding a guide is adding a file; `apps/pages/tests/test_help.py` parses
  every guide strictly and checks every link in it (other guides and their `#anchor`s, site paths via
  `resolve`). Lower apps link to a guide only with `{% url 'pages:help_guide' 'slug' as help_url %}{% if
  help_url %}…{% endif %}` — in practice through the shell partial `partials/_help_link.html` (`with
  slug=… anchor=… label=…` gives a round "?"; add `text="How this works"` for a text link; never printed).
  The trip page has "?" by Days (`#days-at-a-glance`), Reference and Download PDF (`reading-your-trip#…`); Settings,
  the day page, the leg page, the Confirmations and Contacts & info boxes and the tidy page have "How this
  works"; the account menu has Help. `apps/pages/tests/test_help_links.py` renders those pages and checks
  every `/help/` link and anchor. **A change to a user-facing feature updates its guide in the same PR and
  bumps its `updated` date.**
- **Your data** (site roadmap R13; `pages:my_data` at `/account/data/`, linked from Settings): **download**
  (`pages:data_export`, POST, once per 10 min) streams a zip built by `apps/pages/account_data.export_zip` —
  JSON per area plus `files/` (their uploads); trips as they see them, other people by name only, never
  another person's private profile. **Delete** (password + tick) sets `User.deletion_requested_at` (accounts
  0016), signs them out and emails the date; while pending their public bucket list and profile 404 and
  `notify()` sends them no email; signing in cancels it (`pages/signals.py`, `user_logged_in`).
  `manage.py purge_deleted_accounts [--dry-run]` (daily cron on production) purges accounts asked > 30 days
  ago (`account_data.purge`): shared trips they created go to the longest-standing other editor (else the
  longest-standing member, made editor), solo trips are deleted with their photos and tickets, personal
  `Media` is deleted **with its files** (pictures used as a catalogue `featured_media` stay), the `Traveler`
  is scrubbed and unlinked (deleted if no trip uses it), the role-request document is removed, then the
  user is deleted. `Activity.created_by`, `Media.uploaded_by`, `Review.user` and `trips.Comment.author` are
  SET_NULL (R13) so catalogue items, pictures, reviews and trip notes survive as "A former member"
  (`Review.author_name`, `Comment.author_name` — use these, never `.user.username` / `.author` directly).
  The staff dashboard lists accounts scheduled for deletion. It lives in `pages` because it reaches every app.
- **Abuse guards** (site roadmap R15): `apps/core/ratelimit.py` — `limit(scope, n, seconds)` per visitor IP
  (nginx `X-Real-IP`) on log-in (10/15 min), sign-up (5/h POST), password reset (5/h), wrong sign-up codes
  (10/h, `hit()`), invite links (60/h); over it a 429 page that names no account. Counts in the `ratelimit`
  file cache in prod; `RATELIMIT_ENABLED = False` in the test settings (`test_ratelimit` turns it on). A
  hidden honeypot field `website` on sign-up fakes success. **Storage:** `apps/media_app/quota.py`
  (`STORAGE_LIMIT_MB`, 1024; staff unlimited) sums `Media.file_size` plus registered providers (trips
  registers ticket files in its `ready()`); every upload helper calls `quota.check()` *before* saving and
  `apps.media_app.middleware.QuotaMiddleware` turns `QuotaExceeded` into a message and a redirect back
  (tickets turn it into a `files.Refused`). **Unsubscribe:** `notify()` emails carry a signed per-person,
  per-kind link and `List-Unsubscribe` / `List-Unsubscribe-Post` headers → `notifications:unsubscribe`
  (csrf-exempt; token is the credential) sets `UserNotificationPreference.email_enabled`; `wants_email(user,
  kind)` honours it. **Reports:** `reports:report` (`/report/<activity|event|place>/<pk>/`, `admin_tools/reports.py`,
  the old `ReportedContent` model; link via `partials/_report_link.html`) notifies staff (`content_reported`,
  notifications 0004); three open reports on a member-submitted, approved activity or event set it back to
  pending. **Suspend:** user admin actions set inactive + `suspended_at` / `suspension_reason` (accounts 0018).
  The staff dashboard shows open reports and accounts at 80%+ of the storage limit.
- **Terms versions** (site roadmap R16): `TERMS_VERSION` / `PRIVACY_VERSION` in `base.py` — **bump the date in
  the same change that edits `terms.html` / `privacy.html`**. Sign-up records them (`User.terms_version`,
  `privacy_version`, `legal_accepted_at`; `User.accept_legal()`); `apps.accounts.middleware.LegalAcceptanceMiddleware`
  sends a signed-in GET whose versions are out of date to `accept_legal` (`/accounts/legal/`), except the
  paths in `apps/accounts/legal.EXEMPT_PREFIXES` (legal pages, log-out, admin, help, Your data, feeds, JSON,
  app files). `LEGAL_ACCEPTANCE_REQUIRED = False` in the test settings (`test_legal_versions` turns it on).
- **Public pages stay honest:** the home page's stats are real published-catalogue counts (`pages.views._catalogue_counts`, cached an hour); no invented numbers, testimonials or features. Every footer link must resolve (`test_site_pages` walks them). `pages:contact` emails `LEGAL_CONTACT_EMAIL` with Reply-To the sender (honeypot field, 3 per session per hour, disabled while the address is a placeholder); `pages:help` explains the lifecycle.
- **Notifications:** `apps.notifications.services.notify(user, kind, title, message, url, obj)` creates a `Notification` and emails it unless `user.settings.email_notifications` is off or the address is a placeholder (mail errors are logged, never raised); `notify_staff(...)` reaches everyone with `can_access_staff`. Kinds (seeded by notifications 0002): `submission_reviewed` (from `Approvable.approve/reject/request_changes` → `_send_approval_notification`, to the submitter/creator, gated by `ApprovalSettings.notify_on_approval/notify_on_rejection`), `submission_received` (staff, from `Approvable.submit_for_review`, gated by `notify_on_submission`; the activity forms now call `submit_for_review` instead of setting PENDING by hand), `role_request_decided` (accounts sends the `accounts.signals.role_request_decided` signal; `notifications/receivers.py` reacts, because accounts may not import notifications), `trip_access_granted` (`trips/signals.py`, on a new `TripGrant` not granted to oneself), `trip_invite_accepted` (`trips/people.accept`, to the inviter; created on first use, not seeded). The header bell loads `notifications:unread_count` (JSON) after the page, so pages pay no query; `/notifications/` lists them, opening one marks it read. Cross-app notification tests live in `apps/pages/tests/test_notifications_flow.py` (pages may import everything). The app does in-app and email only; push, SMS, quiet hours, frequency, digests and editable templates were never built and were removed (notifications 0006, NC1). If batching emails is ever wanted, add `digest_sent_at` to `Notification` rather than a digest table.
- **Visitor counts:** `visitor_count` on POI, City, Region (locations 0011) and Country = distinct members who ticked off a goal there or travelled (with an account) on a finished trip naming the city (`Trip.cities` / `Day.city`); regions/countries roll up their cities. `apps/bucketlists/visitors.recount()` recomputes everything (bucketlists may read trips; locations may not); `bucketlists/signals.py` queues one recount per transaction (on commit) when a completed goal or a finished trip changes, and `manage.py recount_visitors` runs nightly on production (James's crontab) because trips finish by date. Pages show "Members who've been" only when non-zero; top attractions / a city's places sort by it. The same pass keeps each member's **profile stats** (`accounts.Profile.countries_visited_count` / `trips_completed_count` / `bucket_list_completed_count`, shown on the profile page as Countries visited, Trips completed, Goals ticked off) by the same rule, creating a `Profile` for members who have something to show (`visitors._store_profiles`); before this fix nothing wrote them.
- **Place types:** a POI's type is a `locations.PlaceType` row managed in the admin (Locations → Place types; locations 0012 seeded the 14 old `POI_TYPES`), deliberately separate from activity/event categories (a type is what a place *is*). `POI.poi_type` is a FK on `PlaceType.code` stored in the original `poi_type` column (locations 0013), so set it with `poi_type_id="sports"`; the code is read-only once saved, a type in use can't be deleted (PROTECT), and unticking Active retires it from choices while its places keep it (`forms.active_place_types`, `PlaceType.choices()`). The CSV `type` column takes a code or a name; export writes the name.
- **Country flags** (country-flags plan C1; locations 0016): `apps/locations/flags/<iso2>.png` are flag-icons 7.2.3's
  4:3 flags (MIT, `flags/LICENSE`) at 1200 × 900, rendered by the dev-only `scripts/build_flag_pngs.py` (`cairosvg`
  in requirements-dev; SVGs from `npm pack flag-icons@7.2.3` in a scratch folder, never package.json) and committed
  (9.4 MB; flags of 256 colours or fewer as lossless palette PNGs), so production needs neither Node nor cairo.
  `locations.flags.attach(country, replace=False)` stores one as a public, staff-side `Media` ("Flag of <name>", no
  uploader, under `site/flags/`, attached to the country; not through the quota) and sets `Country.flag_media`, and
  `featured_media` when the country has no picture. Called after a new country is saved by `import_countries`, the
  CSV import and the add page; `manage.py country_flags` does every country (`replace=True`). `COUNTRY_FLAGS_ENABLED`
  (off in the test settings, so no files land in `uploads/`; the flag tests turn it on with a temporary MEDIA_ROOT).
  `Media.is_flag` (staff-side, titled "Flag of …") tells templates to show a flag whole — `object-contain` on
  `warm-100` — never cropped: the country header and list cards, `_catalogue_card` and `_detail_header` (an event or
  activity falling back to its country's picture). The country edit page: choosing an image replaces the flag as the
  picture (`flag_media` stays); **Use the flag** (`use_flag`) puts it back. The share picture is `featured_media`, so
  the flag.
- **Pictures first:** the location lists (countries, regions, cities, places) and the regions/cities/places on a detail page sort the ones with a picture first, then their usual order (`locations.views.pictures_first`). Dropdowns, forms and "recently added" stay as they were.
- **Maps:** every map is `templates/partials/_map.html` (`with data_url=… height=… route=True`) fed by a GeoJSON view of ours and drawn by `apps/core/static/core/map.js` through the adapter named by `settings.MAP_PROVIDER` (`osm` = Leaflet 1.9.4 + markercluster from cdnjs with SRI, OpenStreetMap tiles; `MAP_TILE_URL` / `MAP_ATTRIBUTION`; `GOOGLE_MAPS_API_KEY` reserved). Never call a provider's API from a page: a new provider is one more adapter (`create`/`group`/`addPoints`/`addLegs`/`addRoute`/`toggle`/`fit`) in `map.js`. Popups are built with DOM methods (names are user-submitted). OSM tiles need a Referer: the site sends `Referrer-Policy: same-origin`, so the tile layer sets `referrerPolicy: "strict-origin-when-cross-origin"` (origin only); without it OpenStreetMap shows "Access blocked" tiles. Places map: `locations:poi_map` / `poi_map_data` (published places, same Search/Country/Type filters as the list via `views._place_filters`; List/Map switch `locations/partials/_list_map_switch.html`). Trip map: `trips:trip_map` / `trip_map_data` (`Day.city` = where you spend the day (Munich on Oktoberfest day even when staying in Augsburg; where you sleep is the stay): days' cities in date order, consecutive repeats merged, numbered; transport legs with both `origin_city` and `destination_city` (trips 0018; choices = the trip's cities first, then all) drawn as lines styled by mode — flights arc, trains solid, road dashed — via the adapter's `addLegs`; without mapped legs the stops are joined by a plain line; leg cities and other `Trip.cities` are plain pins; never public; separate page so the detail query pin holds). A travel day (Augsburg → Munich → Manchester → Liverpool) is the main place you end up on the day plus one leg per hop. The trip map has switches (Cities / Places of interest / Travel legs): features carry `properties.layer`, the partial takes `extra_urls` (more GeoJSON merged in) and `controls` (id of the element with `<input data-layer=…>` switches), and the adapter draws each layer into its own `group()` that `toggle()` shows or hides. Places of interest come from `bucketlists:trip_map_places` (the viewer's *own* goals linked to the trip: goal POIs, activity venue, event venue; approved only), linked from the trip template with `{% url … as %}` so trips doesn't depend on bucketlists. **Stays** are `trips.Lodging` (a private booking, never a POI) with an optional `city` and `latitude`/`longitude` (trips 0019): `Lodging.locate()` fills the coordinates from the address via `apps/core/geocoding.geocode` (OpenStreetMap Nominatim, `GEOCODER_URL`, one request per save, identifying User-Agent; `GEOCODING_ENABLED`, off under `manage.py test`) — called by the stay forms (`LocatingStayMixin`: the stay page and the admin), never on a plain save, and not repeated for an address already tried (`geocoded_address`); hand-typed coordinates win. `manage.py geocode_stays [--trip] [--retry] [--fill-days]` backfills at one lookup a second. Saving a stay with a city through those forms also fills the city of the days it covers (check-in up to, not including, check-out) that have none (`Lodging.fill_day_cities`; never overwrites; adds the city to `Trip.cities`; the page that saved it says how many). A day's city is where you spend the day, so the stay fill is a best guess: a day trip is the destination on the day (set by hand) plus out-and-back legs from the stay's city; an overnight flight is a blank-city day plus the leg. The map's `stays` layer (house pin) shows name, city and dates only — never confirmation number, rate or notes — at the coordinates or else the city centre.
- **Editing places:** country, region, city and place (POI) pages end their right-hand column with the same Actions card (`locations/partials/_actions.html`: Edit, shown to staff or the item's submitter, and Back to the list) (`locations.views.can_edit`, passed to the detail templates as `can_edit`). Region/city/POI use ModelForms in `apps/locations/forms.py` (with `PictureFormMixin`; the city's region select follows its country) and the shared `locations/location_edit.html`; the country edit page is older and hand-written. Edits keep the slug and the approval status.
- **Reviews (`apps/reviews`):** members review published activities, events, cities and places (`apps/reviews/services.TARGETS`, kind → model / `Review` field / detail URL; a city is `Review.location`, a place `Review.poi` from reviews 0002), one per member per item, editable. Visible (`is_approved`) reviews set the item's stored `average_rating` / `review_count` (`services.recount`, from `reviews/signals.py`); the shared detail header and catalogue card show them as stars. The Reviews card is the shell partial `partials/_reviews.html` (`{% include … with kind="city" obj=city %}`, only on approved items), which loads `reviews:for_target` after the page, so catalogue apps never import reviews and pages pay no query. "Mark done" can share the goal's rating and notes as a review (`bucketlists` → `reviews` is allowed; never the reverse); `bucketlists/signals.py` marks a review "Been there" (`is_verified_visit`) when its author ticked that item off. Report (`reviews:report`) notifies staff (`review_reported`) and lists on the staff dashboard; 3 open reports hide a review until staff decide in the admin. The vendor and trip review types are unused (kept: `vendors` stays for a future vendor feature); R19 removed the site type and the response/helpful models (reviews 0005).
- **Rating a finished trip** (site roadmap R17; reviews 0004, notifications 0005): lives in **reviews**
  (`reviews` may use `trips`, never the reverse). `reviews/trip_ratings.py`: `targets(trip)` = the trip's
  published cities (trip, days, stays) and its activities' places; `ask(today)` sends one `trip_rating`
  notification to everyone with a grant on a trip that ended (up to 30 days ago), once ever
  (`reviews.TripRatingPrompt`); `save()` upserts reviews (`visit_date` = trip start; "Been there" only for
  people on `trip.travelers`). `reviews:trip_rate` (`/reviews/trip/<pk>/rate/`), linked from a finished trip's
  About this trip by URL name. The daily `send_trip_digests` fires `trips.signals.daily_run`, which reviews
  answers by calling `ask()` (no extra cron); `manage.py ask_trip_ratings` runs it by hand.
- **Catalogue notes on a trip** (catalogue-notes plan N2; trips 0046): `apps/trips/trip_notes.attach(trip, days)`
  (trip page and booklet, after the prefetch) gives each meal / trip activity / section linked to the catalogue its
  approved notes in one query — a section's activity first, then that activity's venue, then its place — as
  `item.trip_notes` (a city's notes go on the first day of each `route.runs` run in it, `day.trip_notes`, under the
  stay line, and on a stay option with that `city`), and `item.hidden_trip_notes` for those an editor hid on this trip (`trips.TripHiddenNote`, unique
  trip + note; `trips:trip_note_hide`, POST, `show=1` to bring one back). Shown under the item
  (`partials/_trip_notes.html`, "From <place> · checked Mon YYYY", Not for this trip for editors) and printed in the
  booklet (`pdf/_notes.html`, hidden ones skipped; the snapshot fixture has two notes and a hidden one). Never in the
  public view. **Warnings** (N3): `itinerary.note_warnings(days, tasks, today)` (no queries, after `trip_notes.attach`
  and `overview`) sets `item.closed_warning` ("Moab Diner is closed on Mondays", the item's day is one of its
  note's `closed_weekdays`) and `item.book_ahead` (per note with a lead time: book-by = the day minus it via
  `relativedelta`, `overdue`, `soon` within `BOOK_AHEAD_SOON_DAYS` = 30, `covered` when a to-do carries the note's
  hidden `BookingTask.FROM_NOTE` line), adds pressing ones to `day.attention` and returns the banner's lists ("N closed
  on their days", "N to book ahead"). "Add as a to-do" opens `trips:task_new?from_note=…&due=…` pre-filled; saving
  appends the hidden line (`task_edit`, `note_ids()`, hidden by `visible_notes`). The booklet prints both warnings.
- **Trip items linked to the catalogue** (site roadmap R18; trips 0044, locations 0014/0015, activities 0014):
  `Meal.poi` (a notable restaurant: most meals stay typed text), `Section.poi` / `Section.activity` and (catalogue-notes N4,
  trips 0047) `Section.event` / `TripActivity.event` (`forms.catalogue_events`: approved events overlapping the trip, its
  cities first; a section named like an activity on a day its event runs is offered the event), optional,
  SET_NULL; choices are the trip's cities (`forms.catalogue_places` — Food & drink first for meals — and
  `catalogue_activities`: published activities in those cities or country-wide in their countries), on the day
  page's meal formset and the section page. `apps/trips/catalogue_links.py`: on "On this day" an unlinked meal /
  section whose name matches exactly one of them (`match_keys`: capitals, spacing, punctuation, accents, German
  ö/ä/ü = oe/ae/ue) gets "Looks like …
  — Link / Not this one" (`trips:catalogue_link`, editors; a dismissal is a `TidyDismissal` keyed `catalogue:…`);
  never automatic. The trip page shows the links (`partials/_catalogue_link.html`, select_related in the
  prefetch, so the pin holds), the booklet plain text (`pdf/_catalogue.html`). **Counts:** `POI.trip_count` / `Activity.trip_count` /
  `Event.trip_count` (events 0008) = distinct live trips using it (a trip linked to an event also counts for the event's
  activity and venue) (`apps/trips/catalogue_counts.recount()`, run by the nightly `recount_visitors`); pages show
  "On trips" only via `shown_trip_count` (≥ `locations.models.TRIP_COUNT_MIN` = 2), never which trips. The
  `food` place type (Food & drink) was seeded by locations 0015.
- **Catalogue search** (site roadmap R20; core 0002 enables `pg_trgm` + `unaccent`, trusted extensions the
  DB owner may create; `django.contrib.postgres` installed): `pages:search` (`/search/`, everyone, 120 GETs a
  minute per IP) over `apps/pages/search.py` (in `pages` because it reads every catalogue app). `ranked(qs, q)`:
  full-text `SearchVector` per model (`FIELDS`: A name, B where, C category/type, D description; config
  `english`, every column through `unaccent`, the query through `strip_accents`) + `TrigramWordSimilarity` on
  the name (≥ 0.45, ≥ 0.7 under 5 letters) + a bonus for an exact (2.0) or leading (0.6) name, plus a substring
  match from 3 letters. Published only: approved countries/regions/cities/places, `Activity.get_public_activities`,
  `Event.objects.visible_to(user)` upcoming unless `past`. Kinds `KINDS` (area = countries + regions, city,
  place, activity, event); `Filters` (kind, country slug, month — event start / activity `usual_months` —,
  category, past; month/category leave activities and events). `grouped()` = up to 8 per kind, one query per
  model, so the page is a fixed 8 queries; `?kind=` paginates one kind. The box is the shell partial
  `partials/_search_box.html` in both headers (`url … as`). Results reuse `_catalogue_card` / `_event_card`.
- **What's on** (site roadmap R21; no migrations): `apps/events/whats_on.py`. **Calendar** `events:calendar`
  (`/events/calendar/<y>/<m>/`; `events:calendar_today` redirects to the reader's month): events the reader may
  see (`visible_to`), country/category filters, `month_events` (one query; an event's dates are local, so a month
  is a date range — only "today" depends on the reader) and `month_grid` (Monday first, an event on every day it
  runs, `DAY_CAP` 3 then "+N more" → the day list, which is the whole view below `sm`). **What's on / Things to do**
  on country, region, city and place pages: the shell partial `partials/_whats_on.html` (`url … as`) loads
  `events:whats_on` (`/events/whats-on/<country|region|city|place>/<slug>/`, 3 queries) after the page, because
  `locations` may not import `events`/`activities`; `events_for` = upcoming visible events in the place (venue:
  `poi`), a city adding others within `NEARBY_KM` (50; bounding box in SQL on the event's / venue's / city's
  coordinates, haversine in Python, `distance_km` shown as "Nearby"); `things_to_do` = public activities there
  (venue for a place), most popular first; the card hides itself when both are empty. **Add to my calendar**
  `events:event_ics` (`/events/<slug>/calendar.ics`, anyone who may see the event, else 404): timed → `TZID` of
  `Event.timezone` (+1 h without an end), else all day with an exclusive end. `apps/core/ical.py` (`calendar`,
  `vevent`, `DOMAIN`) is shared with the trip feed (R4; its output unchanged).
- **Ownership signals** (James, 2026-12-12): the public home page carries `apps/pages/seo.site_jsonld()` (Organization
  with `parentOrganization` TAZ Holdings; WebSite with `creator` TAZ Computer, sharing tazcomputer.com's `@id`); every
  footer says "Built by TAZ Computer. Part of TAZ Holdings."
- **SEO basics** (site roadmap R22; no migrations): **place pages are public** — country / region / city / place
  lists, details and the places map need no login (add/edit still do); `locations.views.visible(qs, user)`: staff
  everything, members approved + their own submissions, visitors approved only (others 404); the lists' Status
  filter is staff-only (`_status_filter`). `/robots.txt` (`apps/pages/sitemaps.robots_txt`; `DISALLOW` = trips,
  public trip links, accounts, staff, admin, approval, notifications, bucket lists, search, What's on fragments,
  report, reviews; staging disallows all) and `/sitemap.xml` (`django.contrib.sitemaps`, `SITEMAPS`; on
  `SITE_URL`'s host, never the request's: public pages, everyone-guides, approved places, public activities,
  approved events from a year ago on). Every page: `partials/_seo.html` (in both bases' `{% block seo %}`) writes
  description, canonical (`CANONICAL_URL` = `SITE_URL` + path, no query), Open Graph + Twitter tags (default
  picture `DEFAULT_SHARE_IMAGE`, from `site_branding`) from the view's `seo` (`apps.core.seo.meta`); detail views
  pass `event_meta` / `activity_meta` / `place_meta` (`<app>/seo.py`), which carry schema.org JSON-LD (`Event` with
  local times + offset, `TouristTrip`, `TouristAttraction` / `City` / `AdministrativeArea` / `Country`) written by
  the `|jsonld` filter (`core/templatetags/seo_tags.py`, escapes `<` `>` `&`). `noindex` meta on search, public
  bucket lists and shared trips.
- **Profile "Recent activity"** (`apps/pages/activity_feed.py`, `pages:profile_activity` at
  `/people/<username>/activity/`, loaded after the profile page by the shell partial
  `partials/_profile_activity.html`, since `accounts` may not import what it reads): newest first, up to 10 —
  goals ticked off and added, badges earned, approved reviews, published activities / events / places the member
  added; the member also sees private goals and finished trips ("Only you"). Others see public items only; a
  private profile (or one waiting to be deleted) is the owner's only (404). Three or more of one kind on one day
  fold into one line ("Added 6 places: …", `_fold`).
- **Badges:** `apps/bucketlists/badges.py` defines them (code, title, icon, a counter and a target: goals added, ticked off, countries, events, trips, photos). `award_badges(user)` runs after every goal save (signal) and photo upload, records each new badge once as a `BucketListMilestone` (unique user + `code`, bucketlists 0006) and sends a `badge_earned` notification. `progress(user)` feeds the strip (`bucketlists/partials/_badges.html`) on the dashboard and My adventures; the public bucket list shows earned ones only. `manage.py award_badges` backfills silently (`--notify` to announce).
- **Recommendations:** `apps/recommendations/services.for_user(Goals)` scores public activities and upcoming events (new date for an undated goal > same category > same country > popular; one card per activity); `pages.views._goals` builds `Goals` from the user's bucket list because `recommendations` may not import `bucketlists`. The app has no models (R19 removed the unused ones, recommendations 0002).
- **Goal photos and My albums** (`apps/bucketlists/photos.py`): a goal has photos at any stage (`bucketlists:item_photos`, linked from its card and edit page; owner only; the dashboard and public cards show the first via `views._attach_first_photos`). A personal album is a `media_app.MediaAlbum` with no trip (`trip__isnull=True`; trip albums are `Trip.album`): `bucketlists:albums` (sidebar under Done, and My adventures), new/edit/delete, pick from your own goal and trip photos (`album_pick`), or upload straight in (that Media is attached to the album and deleted with it; borrowed photos stay on their goal or trip). `MediaAlbum.add()` / `items()` / `ensure_cover()` keep order and cover for both kinds. Albums are private, or public on the owner's public bucket list when their profile is public.
- **My adventures** (`bucketlists:adventures`, sidebar stage 5): completed goals by year with photos (uploaded on "mark done", up to 10, stored as `Media` attached to the item via `BucketListItem.add_photos` / `.photos()`), plus finished trips not tied to a goal. **Sharing a trip:** editors use Share / Stop sharing on the trip page (`trips:trip_share` / `trip_unshare` → `Trip.enable_public` / `revoke_public`).
- **Legal pages:** `pages:terms`, `pages:privacy`, `pages:safety` (templates in `apps/pages/templates/pages/legal/`, linked from `partials/_footer.html`). Company details come from `settings.LEGAL` (`LEGAL_*` in `.env`); while any is still a `[placeholder]` the pages show a draft banner. The wording is a starting template: when the site starts collecting new kinds of personal data, cookies or third-party services, update `privacy.html` to match, and have the text reviewed before public launch.

### Trips (`apps/trips`, merged from the itinerary project)

The itinerary project's `trips` app replaced ours in Phase 1. Its own CLAUDE.md
(`~/projects/itinerary/code/CLAUDE.md`) is the long-form reference; read the relevant section
there before changing section payloads, formsets or the dashboard. (That
project also kept its apps under `apps/`, so its paths line up with ours again.) The rules
that matter most:

- **Models:** `Traveler` (roster person, optional `user` link), `Trip`, `Day`, `Section`
  (`content` is JSONB; per-type shapes in the `apps/trips/models.py` docstring), `Meal`, `Lodging`,
  `TransportLeg`, `Confirmation`, `Contact`, `BookingTask`, `TripGrant`, generic `Comment`,
  `RewardsMembership`.
- **Access is per trip.** A `trips.TripGrant` row (one per trip and user) carries the person's
  `role` on that trip: `TripRole` viewer < commentor < editor; `role_capabilities()` is the rule.
  No grant, no access. **Creating a trip** is open to every active (email-verified) account unless
  staff ticked `User.trip_creation_blocked` (site roadmap R14; `can_create_trip`); `accounts.UserRole`'s
  `creator` is no longer checked (the staff trips dashboard still counts it). Creating a trip gives its
  creator an editor grant. Delete needs an editor grant *and* `created_by`; `restore` and `manage` (grant editing in the admin) are staff-only.
  Editors also have `invite` (site roadmap R1): the **People** page `trips:trip_people` (`/trips/<pk>/people/`,
  `apps/trips/people_views.py`, rules in `apps/trips/people.py`; linked beside Map · Budget · Photos and from
  Settings) lists everyone with a grant to anyone who can see the trip; editors invite (email + role),
  change roles and remove, never above their own role and never the creator (`people.can_set` /
  `can_remove`); anyone but the creator may leave. Inviting an address with an active account grants at
  once (`people.give_at_least`: creates or raises, never lowers; the usual `trip_access_granted`
  notification); otherwise a `TripInvite` (trips 0034: token, 14-day `expires_at`, one open per trip +
  email — partial unique `tripinvite_one_open`; Resend renews the token, Cancel sets `revoked_at`; 20
  sent per trip per 24 h) is emailed (`trips/emails/invite.txt`). `trips:invite_accept`
  (`/trips/invite/<token>/`, single use, any account may accept): signed out → login / register with
  `?next=` back (accounts' `register` keeps a safe `next` through the verification link and pre-fills
  `?email=`); signed in → **Join trip** (optionally adds their `Traveler` to `trip.travelers`), the grant
  is made quietly (`grant._quiet`) and the inviter gets `trip_invite_accepted`. The confirmation
  message is the same whether or not the address has an account. (The itinerary
  project had an app-wide role ladder; trips migration `0014` moved it onto the grants.) Views go through `Trip.objects.visible_to(user)` / `Trip.can(user, action)`
  / `Trip.capabilities_for(user)`: **404** with no grant, **403** when the trip is readable but
  the action is refused. `Trip.status`, `Trip.travelers` and booking-task names are never access
  checks. Staff/superusers get everything without grants. Trips are soft-deleted (`deleted_at`);
  `visible_to` hides deleted trips from everyone, recovery is an admin action.
- **Who can be picked as a traveller** (decided by James 2026-12-24): `apps/trips/services.traveller_circle`, meaning yourself, the travellers and access holders of trips you can open, and whoever is already on the trip; never the whole roster (staff can open every trip, so theirs is everyone on any trip). A typed name is matched only inside that circle: one match is reused, two or more ask you to tick the right one (unless exactly one is already on the trip), and none creates a new `Traveler`, even if someone outside the circle has that name.
- **Public sign-up** (`SIGNUP_MODE=open`; visitor-shortlist VS2): a self sign-up always gets a new `Traveler`, never one matched by name (`User._self_registered`, read by `trips.signals`). Accounts never verified are deleted after 30 days by `manage.py prune_unverified_accounts --apply` (`pages.account_data.unverified_due`: never logged in, no group, no trip grant).
- **Every account is a traveler.** `apps/trips/signals.py` links or creates a `Traveler` on every
  user save (unique exact-name match only). Travel-profile data (passport, loyalty numbers) is on
  `Traveler` and visible only to that person and staff (`Traveler.is_private_to`).
- **Public view:** `/public/<uuid:token>/` (`public_trip`) renders `apps/trips/public.py`'s
  allowlisted dict, never a `Trip`; sections, themes, lodging, transport, confirmations and
  travellers are omitted on purpose. `manage.py audit_public_leak` checks the real data (exit 1
  on a certain leak).
- **Rewards programs** (site roadmap R11; trips 0041/0042, rewards 0003): `trips.RewardsMembership` (per
  `Traveler`, private like the rest of the travel profile) is the only membership model; `catalogue_program`
  links an optional `rewards.RewardsProgram` (the form fills the name and kind from it; `?program=<id>` on
  `trips:traveler_profile` pre-picks it). trips 0042 copied `rewards.UserRewardsMembership` rows onto each
  account's traveller (matching an existing row by link, name, "company name" or a typed name containing the
  program's) and declares `run_before` rewards 0003 (which dropped that model), so `rewards`' history never
  depends on `trips`. `rewards` is now the catalogue only (browse / detail); its old membership URLs
  redirect to the travel profile by URL name.
- **Status badge and completion:** `Trip.status` is a hand-set planning stage (Starting → Fleshing out → Confirming → Ready to go). The badge (`trips/partials/_status_badge.html`, `Trip.badge`) shows that stage, or **Completed** once `end_date` has passed (`Trip.is_completed`, derived from the dates, never stored); the trip list puts finished trips under "Past trips". Saving a trip as Ready to go with open booking tasks shows a warning (as the admin already did). A finished trip's page shows the shell partial `partials/_trip_bucket_prompt.html` (`url … as`, no query, so the query pin holds), which posts to `bucketlists:trip_done`: the user's goal linked to the trip goes to its "mark done" page, or one is created for an unlinked trip. Tests that use the fixed 2026 fixture dates pin today with `mock.patch("apps.trips.models.django_timezone.localdate", new=…)`.
- **Places:** `Trip.cities` (M2M to catalogue cities) and `Day.city`. Every city field on the trips forms (a day's, a stay's, a leg's from / to, the route's stops, Settings' Cities) is a **type-to-search box** (day-first plan P1): `apps.locations.widgets.CitySearchInput` / `CitySearchMultiple` (Alpine, `locations/city_search.js`) over `locations:city_search` (`/locations/cities/search.json?q=&country=`, `apps/locations/city_search.py`: unaccent + trigram on the name + exact/leading bonus, like `pages.search`, which locations may not import; approved cities plus the member's own pending ones; up to 10; 120 GETs a minute), keeping the id in a hidden input that carries `data-tz` and fires `change` (the leg page's zone fill). Before typing it offers the **This trip** group as chips; without JavaScript it is hidden (`x-cloak`) and the old grouped select (**This trip**, then **Everywhere else**; `forms._leg_city_fields` / `_trip_city_choices`, built once per page and cached on the trip) in a `<noscript>` submits instead — the hidden input is named only by Alpine (`x-bind:name`), so the two never both submit. **Add “X” as a new city** in the box (or `locations:city_new`, `/locations/cities/new/`, the no-JS page; `NewCityForm`: name, country, optional region; 20 an hour) makes a **pending** city (coordinates from `core.geocoding`, else the country's centre; `submit_for_review`), returning one the member can already see instead of a duplicate. The trips forms accept approved cities, the trip's own and the signed-in member's pending ones (`forms._city_choices(trip)`, via `apps.core.current`). **Cities maintain themselves:** `apps/trips/trip_cities.sync(trip)` adds every city a day, stay, leg end, the catalogue place / event of a trip activity, meal or section, or an idea's place (P6) uses; never removes. Called by `SyncsTripCitiesMixin` (day, stay, leg, section, trip activity forms), `day_edit` (meals), Settings, the leg quick add, `travel_tables.apply`, `Lodging.fill_day_cities` and the route builder. Settings' Cities are chips; `TripForm.clean_cities` refuses to remove one something uses (`trip_cities.used_by`: "Munich is used by Day 3, Hotel Laimer Hof"). "Plan a trip" / adding a goal brings its city through the idea it becomes (P6). Recommendations count the countries of the user's upcoming trips. Cities are never in the public view. The free-text `destination` stays for display and the public title.
- **Route builder and strip** (day-first plan P1; `apps/trips/route.py`): `trips:trip_route` (`/trips/<pk>/route/`, editors; linked from the strip, Settings' Days and, on a trip with no day cities, "Set the route" on the trip page) — `RouteFormSet` rows of city + nights (three blank rows more after each Preview), starting from `route.initial_stops(days)`. `route.plan` lays them over the trip's dates (the travel day belongs to the next city, the last city also has the departure day; a longer route is cut at the end unless **Extend** moves `end_date`, a shorter one leaves the last days blank) and lists days to fill (missing `Day` rows are made), days kept because they have another city (unless **Replace**), legs and stays; Preview saves nothing. `route.apply` (one transaction, `changes.batch("Route set: …")`): days' cities, a planned leg per travel day (`mode` "other", cities, names and zones from the cities; skipped when that day already has a leg between them) and a placeholder stay per city ("Stay in Munich", no address, so it shows in Not booked yet; skipped when a stay overlaps those nights), then `trip_cities.sync`. The **route strip** above the Needs attention banner, "Munich (3) → Salzburg (2)", is `route.runs(days)` (consecutive days with one city, blank days skipped; no queries), each linking to `#day-N`, with Edit route for editors. Not in the booklet.
- **Budget in one currency** (site roadmap R10; core 0001, trips 0040): `core.ExchangeRate` (date, currency,
  `per_euro`) holds the ECB's daily reference rates, fetched by `manage.py fetch_rates [--history 90d|all]`
  (production cron after ~16:00 CET; outbound HTTPS to www.ecb.europa.eu). `apps.core.rates.Rates(currencies,
  dates, overrides)` loads what a page needs in one query (rates from 14 days before its earliest date or today, or
  from 14 days before the newest stored rate when that's earlier, so a stopped `fetch_rates` still converts at the
  latest, marked "(latest)", instead of nothing — fixed 2026-11-15) and `convert()` returns a `Conversion` (amount,
  rate, source ECB / trip / same, rate date, `latest` when a dated rate wasn't there) or None for an unknown
  currency (listed, never guessed). `trips.TripRate` (1 from = rate to) is the editor's override, both ways,
  edited on the Budget page under **Your own rates** (`trips:trip_rates`, POST, editors; everyone sees them; moved from Edit trip in E3). Budget page: `?in=XXX` (default the reader's
  `settings.preferred_currency`) converts each cost at its `spent_on` rate (`budget.in_one_currency`), shows
  "≈" totals and "Rates used"; `?settle=1` settles in it, otherwise settle-up stays per currency. About this trip:
  `budget_plan.planned_total(context, target)` (budget-estimates B1–B2; replaced `budget.estimate`, which counted an
  activity's estimate and its booking both) — the Budget page's Plan total and how much of it is booked, "≈ USD 14,200
  planned · USD 6,100 booked", from the same `budget_plan.plan`, so the two agree — in the reader's currency (two queries
  only when something is foreign); computed after `_trip_page_context`'s dict is built. `apps/core/utils/currency.py` (currency codes, `format_currency`, the catalogue's
  `|convert_curr` filter) converts with the same stored rates since R19 (`convert_currency(amount, from, to, on=None)`
  → `Rates`; unknown currency → None); the site makes no live exchange-rate calls and `requests` is gone from
  `requirements.txt`.
- **Currency choices** (edit-by-day plan E4; trips 0045): `Trip.home_currency` (Settings → The trip, `TripForm`'s
  select of the current one, the creator's, `HOME_CURRENCY_CHOICES` and Other…, no queries; `Trip.save()` fills a blank
  one from the creator's `AccountSettings.preferred_currency`, else USD; 0045 set existing trips from their creators).
  Every currency field on the trip's forms (stay, leg — also `LegEditForm` —, trip activity, task option, confirmation,
  cost, the Budget page's own rates) is `apps/trips/currencies.setup()`: a `CurrencyField` (three letters, uppercased;
  blank only where the model allows) with `apps.core.widgets.CurrencySelect` (the trip's home currency, then the local
  ones from `Country.currency_code` of the item's places — table in `currencies.py`'s docstring — then Other…, a typed
  box that Alpine hides until picked and that wins whenever it has text, so it works without JavaScript; a stored code
  outside the list is added and shown, never changed). Country codes and the trip's cities are cached on the trip
  object (`_currency_cache`), so formsets don't query per row. A new item starts on its one local currency, else home
  (`currencies.default_for`; also the leg quick add). The admin's own forms are unchanged.
- **Budget:** `TripExpense` (who paid, `shared_with` travellers; empty = everyone on the trip). `trips:trip_budget` (`/trips/<pk>/budget/`, linked from the trip header) shows totals per currency (no conversion), each traveller's paid/share/balance and a settle-up (`apps/trips/budget.py`: cents, payer absorbs odd cents, largest debtor pays largest creditor). Anyone who can see the trip sees it; editors add/edit/remove costs. Never in the public view; a separate page so the detail page's query count is unaffected.
- **Change digest** (site roadmap R7, trips 0037, notifications 0003): `apps/trips/changes.py` records a
  `TripChange` (trip, actor, kind added/changed/removed, item, `summary`, `digest_sent_at`) from
  `pre_save`/`post_save`/`post_delete` on legs, stays, activities, meals, sections, days and
  confirmations (only the fields in `TRACKED` that really changed, with readable before → after; leg times
  through `departure_local_str`), plus confirmation links and ticket files. The actor is the request's user
  via `apps.core.current` (set by `apps.core.middleware.CurrentUserMiddleware`; None in scripts). Removals
  only for the object deleted on purpose (the signal's `origin`), so cascades (a day's meals, a whole trip)
  aren't listed. `changes.batch(summary, trip=None)` writes one "… (N changes)" line per trip: wraps
  `travel_tables.apply`, `tidying.apply`. A leg's time/date change departing within
  `URGENT_DAYS` (7) notifies everyone at once (on commit). `manage.py send_trip_digests [--dry-run]` (daily
  cron on production) sends each person with a grant and `TripGrant.notify_changes` one `trip_changed`
  notification per trip, without their own changes, then marks the changes sent. ⋯ → Stop emails / Email
  me about changes (`trips:trip_notify`); the trip page gets the flag from the same query as its
  capabilities (`Trip.capabilities_and_grant`), so the pin holds at 28.
- **History and undo** (site roadmap R8, trips 0038): `TripChange.day` (for the day filter; `changes.day_id_of`)
  and `TripChange.before` (JSON): `{"before", "after"}` field values for a change, or for a removal a
  `changes.snapshot` taken in `pre_delete` (serialized row + M2M, confirmation links, contact/info links,
  booking tasks). `trips:trip_history` (`history_views.py`, anyone who can see the trip; Day / Person /
  Kind filters, 50 a page, lines link to `trip_detail#<anchor>`, linked beside People) and
  `trips:change_undo` (editors): `changes.undo` only for the item's newest change (`latest_change_ids`) and
  only if its fields still hold the "after" values, saved normally so it is recorded; `changes.restore`
  brings back a removed leg, stay, activity, meal or section (`RESTORABLE`) with its original pk and links
  under `changes.quiet()`, refuses when its day or trip has gone, and records "Restored …". Days,
  confirmations (files are deleted) and trips aren't restorable. `send_trip_digests` also prunes sent
  changes older than 180 days.
- **Checklists** (site roadmap R9, trips 0039): `Checklist` (trip, title, kind packing / documents / before /
  other, order), `ChecklistItem` (text, `per_person`, order; a shared item's `done_at` / `done_by`) and
  `ChecklistTick` (per-person: item + traveller, unique). `apps/trips/checklists.py`: `attach` (from the trip
  page's `checklists__items__ticks` + `travelers` prefetch, no query: `item.boxes`, `is_done`, list
  `done`/`total`), `attention` (empty boxes on documents lists from 14 days before the start to the end →
  the Needs attention banner's "N documents not ticked"), `trips:checklist_tick` (`comment`; form POST, 204 for Alpine's
  background `X-Requested-With: fetch`), and editors' `checklist_new` / `_edit` (items formset) / `_delete` /
  `_from_template`, reached from Settings' Checklists section. Per-person items use `trip.travelers`
  (none → acts shared). Templates: `apps/trips/checklist_templates/*.md` (header `title` / `kind` /
  `summary`, then `- item` lines, `- [each] …` per person; parsed strictly by the tests). Shown in
  Reference (`partials/_checklist.html`) and the booklet's Reference. Not in the change history. Never public.
- **Offline trip page** (site roadmap R6): a service worker `apps/core/static/core/sw.js`, served at
  `/sw.js` by `apps.core.pwa.service_worker` (no-cache) and registered only by the trip page
  (`trips/partials/_offline.html`) with **scope `/trips/`** and `?u=<apps.core.pwa.offline_cache_key(user)>`
  (an HMAC, per person; `&debug=1` in DEBUG so unhashed static isn't cache-first). It saves only
  `/trips/<pk>/`, `/trips/<pk>/booklet.pdf` and `/trips/<pk>/files/<id>/` (network first, 4 s, then the
  saved copy, whose `data-sbl-offline hidden` banner it switches on) plus `/static/` and the CDN files
  (cache first); never edit pages or anything with a query string. A new key deletes other
  `sbl-offline-*` caches. ⋯ → **Save for offline** (Alpine `offlineSave`) stores the page, booklet,
  the page's `/files/` links and its CSS/JS. `templates/partials/_offline_cache.html` (both bases: the
  manifest link + theme colour) deletes the caches and unregisters the worker on every signed-out page
  (only when `request` is in the context, so the context-less 500 page doesn't) and before the logout
  form submits. `/manifest.webmanifest` (`apps.core.pwa.manifest`): start `/trips/`, branding icons.
  Manual check list in `docs/plans/site-roadmap.md` (R6).
- **Calendar feed** (site roadmap R4, trips 0035): **Add to calendar** in the trip page's ⋯ menu (now shown
  to everyone who can see the trip) → `trips:trip_calendar` (`/trips/<pk>/calendar/`, `calendar_views.py`):
  the viewer's own `TripCalendarToken` (made on first visit; one live per trip + user, partial unique
  `tripcalendartoken_one_live`; Reset sets `revoked_at` and makes a new one), subscribe how-tos, "Only the
  things I'm on" (`?mine=1`). The feed `trips:trip_calendar_feed` (`/trips/calendar/<token>.ics`, no login)
  re-checks on every fetch that the token is live, the owner active and `trip.can(owner, "view")` (404
  otherwise) and is built by `apps/trips/calendar.py` (`icalendar`): timed legs in UTC, timed activities and
  reserved meals as **floating** local times (+1 h without an end), planned legs and untimed activities
  all-day, stays check-in → check-out; descriptions carry operator, service number and **confirmation
  numbers** (James's decision) and a link to `trip_detail#<anchor>`; stable UIDs `leg-<pk>@sharebucketlist.com`.
  `mine`: activity travellers, else (an item on a split group's track, day-first P5) its option's travellers, else the
  day's (`options.on_it`); legs/meals by their track, else the day's; blank = everyone; stays always unless on another
  person's track. 13 queries per fetch with the undecided groups and their options (P4) and who takes each split option
  (P5; `test_calendar.FeedTests.test_fixed_query_count`). Never public.
- **Photos:** each trip has one shared album (`Trip.album`, a `media_app.MediaAlbum`, made on first upload by `Trip.add_photos`; trips 0017; the first photo is the cover). `trips:trip_photos` (`/trips/<pk>/photos/`, linked from the trip header): anyone who can see the trip sees them, `comment` capability adds, the uploader or an editor removes (`Trip.remove_photo` moves the cover on), editors pick the cover. Photos are `Media` attached to the trip, privacy private; never in the public view; a separate page so the detail query count holds. My adventures shows the album cover. The multi-photo upload field (`MultipleImageField`, `MAX_PHOTOS`) lives in `apps.media_app.forms`.
- **Leg times** are stored UTC with an IANA zone per endpoint; render with the model's
  `*_local_*` helpers or the `trip_time` filters (`|at_zone:`…), never `|date` after them.
- **Planned legs:** a leg has a `date` and its times are optional (trips 0020): with no times it is
  *planned* (`TransportLeg.is_planned`), shown as "planned · no times yet" and drawn fainter on the map;
  times, once booked, set `date` from the local departure (`save()`). Forms need both times or neither,
  and a date when there are none. Legs order by date, then time. **Logistics tables → legs** (`apps/trips/travel_tables.py`, trip-items plan Phase C): one
  plan, three callers — "Turn into legs" on a table (`trips:section_to_legs`), the trip-wide review
  (`trips:trip_travel_review`, `/trips/<pk>/travel-tables/`, linked from an editors' banner on the trip
  page while any table still has an arrow row; `travel_tables.has_pending` reads the prefetched
  sections, no query) and `manage.py convert_travel_tables --trip <pk> [--apply]` (dry run by
  default). `apps/trips/logistics.py` (pure) reads each travel row: mode from its words, operator
  from a Train/Mode/Operator column, `duration` from a Time column or the first "~35 min" in the
  row, a leading verb dropped ("Depart ABQ → SLC" is ABQ → SLC), and a `strength` — `arrow` rows are
  ticked, `possible` ones (found only by the word "to", or "Via A → B") start unticked, so day
  schedules ("Continue to Angel Fire") are left alone. A row that is already a leg on that day (same
  wording, same city pair, or each end naming the other's: "Depart ABQ" / "ABQ") **links**: the leg
  is placed in the section and only gains an empty rough time / operator / notes; otherwise a
  planned leg is created (`est_duration`, `order` = row order, cities matched by name, trip's
  first). Each table with a ticked row becomes a `travel` section: converted rows and "Total…" rows
  go (their non-time text joins the last leg's notes, `logistics.total_notes`), other rows stay as
  reference rows. Nothing is saved before confirming; times are never guessed. A table's page offers "Turn into legs" and
  "Make it travel notes" (the day page no longer offers the logistics table type, E6). The section
  editor lists a travel section's legs ("Legs shown here", Edit links that come back to it) with the
  quick add (`leg_quick_add` honours `next`), and a logistics table with arrow rows links to "Turn
  into legs".
- **One leg, two views (trip-items plan, Phase A):** a leg is shown once in the trip-wide
  **Getting around** list and once on its day, both through `trips/partials/_leg_row.html`
  (mode, A → B, operator, local times or "planned · ~45 min", stage badge, editors' Edit link).
  On its day it sits in the `travel` section it's placed in (`TransportLeg.section`, a `travel`
  section of the day whose date is the leg's `date`: checked in `clean()`, cleared by `save()` if
  the date or section type no longer fits, so the leg falls back instead of vanishing), else in the
  day's automatic "Getting around" block; legs on a date that is no day of the trip are flagged for
  editors. `itinerary.place_legs` does the grouping in Python from the existing `transport` /
  `days__sections` prefetch (`section.placed_legs`, `day.auto_legs`, `day.travel_total` "2 legs ·
  ~3 h 15 min") — no new queries. `stage` is derived ("planned" without times, "scheduled" with,
  "booked" once a confirmation covers it); `est_duration` holds the rough time (`logistics.rough_duration`
  parses "~45 min", "2.5 hrs", "1:15"); `order` sequences same-day legs without times. A `travel`
  section's payload is `{"intro"?, "columns"?, "rows"?}` — rows are reference rows only, never hops.
  **Zones from cities** (E5): on save a blank origin / destination zone takes its city's `City.timezone`, and a
  blank origin / destination text its city's name (`TransportLegForm.fill_from_cities`, before the local times are
  converted; a zone typed in is kept); the leg page's script fills a blank zone as a city is picked (`data-tz`);
  `leg_quick_add` sets the zones from the cities it matched.
  Editing: `trips:leg_edit` (grouped Route / Schedule / Details / Placement / Return, `next`
  checked with `url_has_allowed_host_and_scheme`), `trips:leg_delete`, `trips:leg_quick_add` (a
  planned leg typed like a table row on a day, cities matched by name), `trips:day_add_travel`.
  Bookings lists every leg read-only under Getting around & stays (E3 on Edit trip; moved in P7).
- **Round trips:** a leg's own page (`LegEditForm`, extending `TransportLegForm`) has "Also add the return trip"
  plus the return's local departure/arrival; saving creates a second, independent leg with the ends,
  cities and zones swapped (return departs in the destination's zone, arrives in the origin's) and
  mode/operator/currency copied, but not service number, cost or notes. **Same booking as the way out**
  (`same_booking`, booking-todos K1; initially ticked when the way out has an open to-do or a confirmation) links the
  return to the way out's open to-dos and confirmations; unticked, it shares neither. The fields are
  added in `__init__` (`LocalLegTimeMixin` rebuilds `declared_fields`). The admin stays one-way.
- **Confirmations attach like comments** (trips 0026–0028): a `Confirmation` holds the booking's own
  details (number, provider, optional `label`, `url` manage-booking link, `booked_on`, `cost` + `currency`
  for the whole booking, notes, `travelers` — blank = everyone); what it covers is `ConfirmationLink`
  rows, each a generic link (content type + id) to one item of the same trip: a leg, a stay, an activity, a day's
  section or a meal (`models.CONFIRMABLE`; `link()` checks the trip, once per
  item; each item model's `confirmation_links` GenericRelation deletes its links with it). One record can
  be linked many times (GCH7JS on four legs). Adding happens **on the item**, on edit pages only:
  `trips:item_confirmations` (`/trips/<pk>/confirmations/<kind>/<id>/`, editors; the leg edit page shows
  the same block, `partials/_item_confirmations.html`): type a number (`Confirmation.attach_number`: a
  number the trip already has, trimmed and case-insensitive, links to that record; else creates it), pick an existing one, or remove it from the item (never deletes
  it). `confirmation_edit` edits a confirmation's own details and lists what it covers;
  `confirmation_new` is for loose ones (insurance). The trip page prefetches the links (with content
  type) and `views._attach_confirmations` resolves them against the legs, stays, sections and meals it
  already has: chips on each item, `leg.stage` "booked", and Quick reference → Confirmations generated
  (`confirmation_groups`: Flights / Trains / Stays / Activities (sections) / Meals / Other by
  `Confirmation.kind`, each ordered by `first_date`). `audit_public_leak` takes numbers from
  `trip.confirmations`; confirmations are never public.
- **Tickets and documents** (site roadmap R5, trips 0036): `ConfirmationFile` on a confirmation, in
  `private_storage` at `trips/<trip>/<uuid>.<ext>` (never under `MEDIA_ROOT`; backed up with
  `private_uploads/`). `apps/trips/files.py` accepts by **contents** (PDF `%PDF-`; Pillow PNG/JPEG;
  HEIC/HEIF stored as JPEG), 10 MB a file, 200 MB a trip; `confirmation_file_add` / `_delete` for
  editors (on the confirmation page's Tickets & documents card and under each confirmation in an item's
  Confirmations block, `partials/_confirmation_files.html`), `confirmation_file` (download, `view`; inline
  under the original name, nosniff, `no-store`, CSP `sandbox`). Chips show "📎 n", Reference rows link
  the files, the booklet lists names only. A `post_delete` signal removes the stored file (also on a
  confirmation's cascade). Never public.
- **Activities on a day** (`TripActivity`, trips 0029; named so because the catalogue has `Activity`):
  `kind` (tour / timed entry / ticket or pass / table reservation / car hire / other), `title`,
  `provider`, local `start_time` / `end_time` (wall clock on the day, no zone), `poi` (a catalogue place
  in one of the trip's cities — `TripActivityForm` limits it) or `place_text`, `travelers` (blank =
  everyone), `est_cost` + `currency`, `notes`, `order`. Added and edited from the day page ("Activities",
  `trips:activity_new` / `activity_edit` / `activity_delete`); a new one lands on its own page so its
  confirmation can be added at once (it's a `CONFIRMABLE` kind, "activity"). Shown on its day (an
  "Activities" block, `#activity-<pk>`), in the PDF; never public. Booking
  tasks may cover it (a `TaskLink`, with legs and stays too — booking-todos K1), suggestions match an activity whose title the task names, and "Not booked yet" includes
  bookable kinds (not "other") with no confirmation and no task.
- **One page to read and edit; trip-wide pages are views; Settings holds trip-level things** (day-first plan
  P2–P7, replacing edit-by-day E3's "the view page is for reading"). On the trip page a click on an item opens it in
  the **item panel** (P2), each open day ends with **+ Add** (P3), "choose one" groups sit in their days (P4–P5) and
  ideas wait on the **Ideas shelf** (P6). Stays, legs, activities, meals, notes and to-dos are added there (or on the
  day page, `day_edit`, the no-JS fallback, whose Add to this day starts with the same one-line + Add, posting
  `next` back to itself — `quick_add` honours `next`, P7) and edited on their own pages, where their confirmations and
  contacts are added too. **Settings** (`trips:trip_settings`, `/trips/<pk>/settings/`, editors; `views.trip_settings`;
  the old `trip_edit` URL redirects; template `trip_form.html`, shared with New trip) has The trip (a save that moves
  the dates so the days don't fit goes to `trips:trip_days_fit`, `apps/trips/day_fit.py`: `plan` = dates without a day
  and days outside the dates with what's on them; `apply(trip, add, remove)` makes / deletes them (empty ones ticked,
  journeys and stays aren't tied to a day) and `renumber`s every day in date order, one history line), Days (`#days`),
  a pointer to Bookings, **Loose confirmations** (`#loose-confirmations`), Contacts & info and Checklists; the header
  button is **Settings** (`data-settings-link`). The **trip-wide views** are read-only and open items on the trip
  page: a link `trip_detail?item=<anchor>#<anchor>` opens the item's day (hash script) and the item itself in the panel
  (`panel.js` reads `?item=`): **Bookings** (`trips:trip_bookings`, `/trips/<pk>/bookings/`, anyone who can see the
  trip; the page context plus `views._edit_trip_stays_and_legs`: the confirmations (`partials/_confirmation_groups.html`,
  shared with Reference, `elsewhere=True`), Not booked yet (the To book rows with no to-do, `partials/_to_book.html`
  `mode="bookings"`, read-only; K2) and **Getting around
  & stays** (`#stays-legs`: every stay and leg in date order with its day and confirmation chips, strays flagged, the
  "Turn “A → B” table rows into journeys" link)); **To do** (choices, then the to-dos by priority and due date — "what
  do I book next?" —, the done ones folded, then **No plan yet**: the To book rows no to-do covers, `mode="todo"`, with
  Add a to-do · Add confirmation · No booking needed linking to pages with `next` back; booking-todos K2; to-dos keep
  their own pages; Mark done in place); the map page's lists; the calendar feed's links. The **tab bar** (`trips/partials/_trip_tabs.html`, ux-consistency V3: Overview · Bookings · To do · Map · Budget ·
  Photos · People · History, `aria-current` from the URL name, on the trip page and each of those pages, whose breadcrumbs end at
  the trip; counts only from what the page already has — `to_book`, the annotated `outstanding_task_count`, the To do page's
  `open_tasks` — never a query) links them; the jump bar gains **Ideas** while the shelf has any. Budget keeps its own costs and rates.
  The booklet has no links.
- **Booking tasks cover their items** (trips 0025, Phase E; booking-todos K1, trips 0056–0058): a to-do covers any
  number of legs, stays and trip activities through `TaskLink` (`trip_task_links`: task + generic item, once per pair,
  `TaskLink.link` / `task.link(item)` refuse another trip's item; `models.TASKABLE`; each item's `task_links`
  GenericRelation deletes its links, never the to-do; `BookingTask.covered()` / `BookingTask.for_item(item)`); 0057
  copied the old one-item `leg` / `stay` / `activity` FKs into links and 0058 dropped them with `bookingtask_one_item`.
  `apps/trips/booking_tasks.py` works from the trip page's prefetches (`booking_tasks__links`, one query): `attach`
  gives every covered item `open_tasks` ("Still to book: …" on the leg row, stay card and activity row) and each task
  `items` (date order), `item` (the first) / `item_day` / `item_info`, `cover_label` ("Augsburg → Munich and back" for a
  leg and its reverse, "PIT → ATL → FRA" for legs chained on one date, else "Hotel Laimer Hof + 1 more"; the rest in
  `more_labels`, shown as a `title`), and for editors a `suggestion` when a task covering nothing names exactly one
  stay (by name) or one leg (first word of each end): "Looks like: … — Link / Not this one" (`trips:task_link` **adds** a
  link; a dismissal is a "Not about: <item>" line in the task's notes, hidden by `visible_notes`). `partners(item, legs)`
  (pure): a leg's way back (the first later leg with its ends swapped — cities when both set, else first words) and the
  legs chained to it that day; **Covers** on the to-do page (`BookingTaskForm`: grouped checkboxes by day,
  `forms.cover_choices` cached on the trip object) is pre-ticked from `?leg=` / `?stay=` / `?activity=` (repeatable)
  plus those partners ("Also ticked: …") — offered, never linked on their own. `not_booked` is the derived "Not booked
  yet" list: flights, rental cars, trains with an operator or service number, stays and bookable activities with no
  confirmation and no covering task. A confirmation added to an item (`trips:item_confirmations`) whose open to-do covers
  other unconfirmed items first offers **Also attach <number> to:** (`trips:confirmation_spread`, each ticked, **Not
  these** skips), then `trips:task_offer` lists the to-dos all of whose items are now confirmed (`offer_after` /
  `offer_for`) — offered, never automatic. History snapshots keep a removed item's `task_links` and Restore links them
  back (a pre-K1 snapshot's `tasks` too); the admin shows a read-only Covers; Your data lists each to-do's covers.
- **The detail page** holds a fixed query count (38 here — K1 what each to-do covers; D2 removed the decision to-dos' options; P6 the Ideas shelf and its votes (the page only; the day fragment stays at 36); P5 who takes each option of a split; P4 the "choose one" groups, their options and votes; N2 the catalogue notes of linked items, one query, none when nothing links to the catalogue; R5 added the confirmations' files, R9 checklists, their items and ticks, R10 the rates and the trip's own rates when a cost is in another currency; R11 removed the rewards context processor's query, R21 the time-zone middleware's own one — 2 of them from this site's
  middleware/context processors; one is the trip's cities; two are the confirmations' links and
  travellers; two are the days' activities and their travellers; two are item links and info notes;
  one is the tasks' options; three are the "choose one" groups, options and votes (P4: 35) — fixed per page, not per item); `test_detail.QueryCountTests` pins it (it warms the
  content-type cache first, so the count doesn't depend on test order).
- **The web trip page is laid out for the web** (trip-page UX plan, U2; the booklet does the printing,
  so add no print styling): a header (title, dates · nights · status; Settings (outline, gear) and Download PDF
  (a split outline button, chevron "More PDF choices"); then the tab bar; a More actions menu (`bi-three-dots`), Alpine, with Add to calendar, Tidy suggestions (editors), Share /
  the shared link / Stop sharing and Delete), the **Needs attention** banner (`#needs-attention`, only when
  something does: to book, other to-dos (K2), decisions, documents not ticked, not on any day, tables to convert,
  each linking to its list), a sticky jump bar (Days · Reference), then:
  - **The days are the overview** (`docs/plans/trip-days-as-overview.md`; the web Overview table is gone,
    the booklet's "Days at a glance" page is unchanged). Each day's `<summary>` has line 1 (Day N · date ·
    city — theme) and line 2, `.day-glance` (`data-day-glance`), from `itinerary.overview` and
    `attach_stays`, each part only when it has something: 🛏 the stay (linked to `#stay-N`; "(check in)" on
    its first night, "(check out)" on a last morning with no stay that night), "✈ overnight" (a leg that
    day arrives a day later), travel (mode icons + "A → B" or the travel total), up to two highlights
    (activity titles only: the theme is already on line 1), and ⚠N (not-booked items and open tasks that
    day) linking to the banner. Links inside a `<summary>` follow without toggling it. Above the days:
    **About this trip** (`<details class="about-fold" id="about">`, closed unless the trip has no days;
    not touched by Expand all): travellers, cities, destination, goals, the bucket prompt, Rate the
    places, trip notes and the estimated cost (`#cost-estimate`, with its Budget link); then "Journeys
    not on any day" (`#stray-legs`) and "Stays outside the trip's days" in full, for everyone
    (`#not-on-any-day`). The hash script maps `#overview` (old bookmarks and emails) to `#days`.
  - **Days** (`#days`): each a `<details class="day-fold" id="day-N">`, open on arrival only for
    `itinerary.open_day` (today's during the trip, Day 1 before it, none after; `localdate()`); an
    inline script opens the `<details>` holding any `#target` (on load, on hashchange and on a click
    to the current hash) and drives Expand all / Collapse all (`data-days-toggle`). Inside a day (U3):
    the **stay line** (check-out first, then the stay's full card `partials/_stay_card.html`
    `#stay-N` on its check-in day, or "Sleeping: <stay>" linking to it on other nights), then the
    **timeline** (`itinerary.timeline`: legs by local departure — never the reader's zone —
    activities by `start_time`, meals by `Meal.reserved_time` (trips 0030), then **Any time**:
    untimed legs in `order`, then untimed activities), rows `_leg_row.html` with `compact=True`,
    `_activity_row.html`, `_meal_row.html` (`#leg-N`, `#activity-N`, `#meal-N`); then the
    **narrative** in section order (travel sections show only their intro and reference rows —
    their placed legs are in the timeline); then **Food ideas** (meals with no reservation time).
  - **Comments** (called "notes" until the help refresh, renamed so they don't clash with + Add's Note items):
    anyone with the `comment` capability can start one on a day (**Add a comment to this
    day**, at the end of the open day), on a section or on a task in Reference (**Add a comment**), each
    shown only while it has none; once it has comments, its thread's **Add a comment** takes over.
    Posting or editing a comment returns to `trip_detail#comment-N` (one anchor — the comment sits
    inside its day, so the page opens it).
  - **Reference** (`#reference`): the home of confirmations (one row each, `#confirmation-N`, number
    in monospace, linking to its first item via `confirmation.anchor`), **To book** and Contacts. Confirmation
    chips on items are links to their row. **To book** (booking-todos K2; `#to-book`, the old `#still-to-book` and
    `#not-booked` map to it in the hash script): `booking_tasks.to_book(trip)` (no queries, after `attach` and the
    confirmations) — each item with no confirmation and not `no_booking` that is bookable (Not booked's rule) or has an
    open to-do, in date order, **No plan yet** or its to-dos (items covered by exactly the same open to-dos are one
    row: "Augsburg → Munich and back"), then **Other to-dos** (`#other-todos`: open to-dos with no row — covering
    nothing, or only confirmed items — with their Looks like suggestion); `views._to_book_urls` adds each row's links.
    Rows carry `data-panel` (editors: the to-do's page, or the item's own page on a No plan yet row; others
    `item_panel`, which gained kind `task`, read-only); editors get **Mark done** (`data-mark-done`, `trips/to_book.js`:
    `fetch`, `task_done` answers 204, the row greys into "Done today" until reload) and on No plan yet rows **Add a
    to-do** (`task_new?leg=…`, partners pre-ticked) · **Add confirmation** (both in the panel) · **No booking needed**
    (`trips:item_no_booking`, POST, `undo=1`). `panel.js` swaps the list for `trips:to_book_fragment` after every save
    (the page's context, like `day_fragment`). Needs attention's "N not booked" / "N to do" became "N to book" (rows)
    and "N other to-dos"; the day summary's ⚠ counts as before. **Nothing left to book**: `booking_tasks.nothing_left(task,
    items)` — an open to-do every item of which is `no_booking` or confirmed, at least one `no_booking`, and not a "Change
    booking" one (`booked_for()`) — set as `task.nothing_left` by `attach`, which puts it in the items' `closable_tasks`
    instead of `open_tasks` (shown as `partials/_closable_tasks.html`, "… nothing left to book · Close this to-do", a
    plain POST to `task_done`), keeps it out of the day's ⚠ and the banner (`to_book["other_live"]`), and gives it the
    note and **Close this to-do** in To book and on the To do page. Marking an item (`item_no_booking`, or ticking it on
    the leg / stay / activity page) first offers closing those to-dos on `task_offer` (`reason=no_booking`;
    `booking_tasks.closable_after`); offered, never closed. **No booking needed** (`no_booking`, trips 0059) on
    `TransportLeg`, `Lodging`, `TripActivity`: on their forms (a leg's Details), tracked in history ("booking"), the
    item shows "no booking needed" instead of its stage, and `not_booked` / `to_book` skip it. One partial,
    `partials/_to_book.html` (`mode` page / todo / bookings).
- **The item panel** (day-first plan P2; mechanism: plain `fetch` in `apps/trips/static/trips/panel.js`, no htmx, so no
  new CDN file): on the trip page a click on an item (rows and cards carry `data-panel` = the edit URL for editors, else
  `trips:item_panel`; Edit / Edit this day links carry `data-panel-link`) opens its page in `#item-panel` (a side panel from
  `sm`, a full-screen sheet below). Any trips page renders without the site chrome with `?panel=1`: `base_trips.html`
  extends `trips/_panel_base.html` then (content + messages, `data-panel-title`). The panel opens `<edit url>?panel=1&next=
  <same>?panel=1`, so a save redirects back into the panel ("Saved", stays open); forms and `/trips/` links inside stay in
  it (a link to the trip page closes it; files, PDF, iCal and `_blank` links don't), a 404 (deleted) closes it, inline
  scripts are re-run (the leg page's zone fill is written to run once per page) and `locations/city_search.js` is loaded by
  the trip page for editors so the city box works inside. Tabs are built from `data-panel-tab` markers (`details` /
  `booking` / `people` / `contacts` / `comments`; an element may list several; a tab exists only when something is marked
  with it alone): `_form_fields.html` marks `travelers` as people; the leg, stay, activity and meal pages wrap to-dos and
  Confirmations as booking and Contacts & info as contacts; the section and day pages add their comments (`views._target_comments`)
  in panel mode only, and the day page in the panel is just its details and meals (no workshop). After a save the item's
  day, and any other day showing the item's anchor (a stay's nights), is swapped for `trips:day_fragment`
  (`/trips/<pk>/days/<day_pk>/fragment/`: `trips/partials/_day.html` alone, open, from `views._trip_page_context` — the
  page's context, shared with `item_panel`; `request.path` is set to the trip page so its links' `next` are right; pinned at
  the page's 32 queries, `test_detail.DayFragmentQueryTests`); an item gone from every day (a leg given another date)
  reloads the page at its anchor. `trips:item_panel` (`/trips/<pk>/panel/<kind>/<id>/`, kinds leg / stay / activity / meal
  / section / day, anyone who can see the trip): the item read-only through the page's own partials (`_section.html` is
  now a partial too) with `can_edit` off, plus Comments for a day or section. A **meal has its own page** now,
  `trips:meal_edit` / `meal_delete` (`/trips/<pk>/days/<day_pk>/meals/<id>/`; confirmations and contacts & info like a
  leg's; the day page's Meals formset still edits them together). `section_edit` / `section_delete` honour `next`.
  Panel URLs carry a query string, so the offline worker never caches them; every item page still works on its own.
- **Short item forms** (short-forms F1, `docs/plans/short-forms.md`; no migration): the journey, stay, trip activity,
  meal and choice-option forms use `forms.MoreDetailsMixin` — `MORE` names the fields that fold under a closed **More
  details** (`_form_fields.html`; the leg page's `grouped_more()` with sub-headings; **More about this option** per row on
  the choice page), everything else is up front, so a new field shows up front. Never folded: `travelers` (the panel's
  people tab) and the cost amount. The summary lists what's filled (`more_summary`: "provider, notes", "a, b, 2 more";
  `order` never listed); it opens by itself only on an error (`more_open`). With `cost_split` the cost block
  (`partials/_cost_fields.html`) keeps Cost, Currency and the preview up front and `partials/_cost_more.html` puts Cost
  is / People / Rooms in the fold; the preview reads them from the nearest `[data-cost-scope]` (an option row's
  fieldset), else the form. A stay's pin (latitude / longitude) is in its fold (was "Adjust the pin"); a leg's return
  trip is its own closed fold (`return_open`). The day page's Meals formset and the other trip forms are unchanged.
- **+ Add and five kinds** (day-first plan P3): each open day on the trip page ends, for editors, with **+ Add to Day N**
  (`partials/_day.html`, a form with `data-quick-add`): one line, Enter (an `sr-only` first submit button, no kind) or a
  kind button (Travel / Stay / Do / Eat / Note; Options comes with P4) → `trips:quick_add` (`/trips/<pk>/days/<day_pk>/add/`,
  POST, editors). `apps/trips/quick_add.py` is pure (reuses `logistics`' arrow / mode / rough time): `parse(text, kind)` →
  `travel` (mode, origin / destination — "Train to X" leaves from the day's city —, `duration`, a typed time only as
  "Around 09:15" in its notes: a planned leg has no times), `stay` (name, `nights`), `eat` (meal type from the first word,
  else from the time; `time` = `reserved_time`), `do` (activity kind from the first word; `time` = `start_time`), else
  `note`. The view makes it on the day (cities matched like `leg_quick_add`, currency `default_for`, `order` last + 1,
  `trip_cities.sync`) and answers `{"url", "anchor"}` to `fetch` (`panel.js` refreshes the day and opens the item in the
  panel) or redirects to the item's page with `next` = the day. A new meal's page offers its catalogue match ("Looks like
  the catalogue place …", `catalogue_links.attach_suggestions`; `catalogue_link` now honours `next`), never links it.
  **Notes:** `Section.Type.NOTE` (trips 0048, choices only): title = optional heading, payload `{"tone": "" | tip | warning
  | critical, "paragraphs"}` (`NotePayloadForm`; a "• " paragraph is a bullet), drawn as a callout of `note_style`
  (`Section.NOTE_TONE_STYLES`: tip → info) or else like free text, on the page and in the booklet. Add to this day offers
  Note and Travel notes (`views._add_section_types`; `section_create` 404s for any other type). **Phases, callouts, free
  text and choose your adventure are retired** (retire-old-section-types S2, trips 0051: `Section.Type` is logistics
  table, travel and note; the migration converted any phase / callout / free text left with a frozen copy of the mapping
  and refuses to run while a choose-your-adventure is left). The Word parsers still emit them as dicts;
  `apps/trips/day_first.py` holds the one mapping, on plain `(section_type, title, content)`: `note_from` (a phase's
  heading → title, summary and highlights as "• " paragraphs; a callout's tone kept, info → tip, text → paragraphs; free
  text's paragraphs; other payload keys kept), `make_group` and `adventure_note` (prompt as heading,
  summary, "• title — description (duration · cost)"). `changes.restore` brings a
  pre-S2 snapshot of a retired type back as a note (`as_note`). **Tidy** reads notes directly (`tidy._is_callout`: a toned
  one-paragraph note reads as a callout; `_is_heading_only`: a heading with no paragraphs as a phase; other notes'
  paragraphs as narrative lines; kind names and keys unchanged, so old dismissals still match). The booklet snapshot's
  fixture makes its notes through the same mapping (the choose-your-adventure with a confirmation as its note).
- **"Choose one" groups and votes** (day-first plan P4; trips 0049, which depends on accounts 0019): `OptionGroup`
  (trip, day — a stay group on its first night —, `prompt`, `notes`, `start_time` (places it in the timeline), `order`,
  `state` open / picked / split, `decided_by` / `decided_at`; `pick(option, user)` / `reopen()`, and an open group's
  `save()` clears its chosen option), `Option` (group, title, notes, url, `est_cost` + currency, order, `chosen` — one
  per group, `option_one_chosen` —, `travelers` — who takes it in a split) and `Vote` (user + option, `vote_once_per_option`). Every leg,
  stay, trip activity, meal and section has an optional `option` FK (SET_NULL: deleting a group leaves its items on the
  day). **What counts:** an item outside any option or in a chosen one (`options.counts`; `models.counts_q()` as a
  filter). `apps/trips/options.py` `attach(trip, days, viewer)` (3 queries: groups, options, votes with users) runs first
  in `_trip_page_context` and `trip_pdf` and takes the other items out of the prefetched lists (`trip.transport` /
  `lodging` caches, `day.ordered_*`), so the timeline, Not booked yet, the estimate, the day summary and everything after
  see only what counts; it gives each option `items`, `vote_count`, `voters`, `voted`, `cost` (option + activities +
  legs, in their currency when one, else home via `budget.rates_for`) and `duration`, each day `open_groups` /
  `picked_groups`, and chosen items `chosen_from`. `count_on_days` adds an open group to the day's ⚠; the banner's
  "N decisions" = open groups (links to the first group). The calendar feed, the map, the public
  view and `audit_public_leak` filter with `counts_q`; the feed adds one all-day "Undecided: A / B" per open group. The
  trip page pin is 36 (groups, options, the options' travellers (P5), votes; an option mixing currencies adds the two
  rate queries once); the estimate adds chosen and split-taken options' own `est_cost`. **Page:** `partials/_option_group.html` (a box: options, their
  items through the usual rows, cost, time, 👍 for `comment`, Pick for editors; timed groups sit in `itinerary.timeline`
  as kind "group", others after it as `day.untimed_groups`) and `_picked_group.html` ("Chosen from: … — X", Considered,
  Reopen). **Views:** `trips:option_vote` (POST toggle, `comment`, 204 for fetch), `option_pick` / `group_reopen`
  (editors), `group_new` / `group_edit` (`/trips/<pk>/days/<day_pk>/choices/new/`, `/trips/<pk>/choices/<id>/`:
  `OptionGroupForm` + `OptionFormSet`, then per option its items and a one-line add into it — `quick_add` with `option=`)
  / `group_delete`; `+ Add`'s **Options** button and the day page's **+ Choose one** make a group. Items join an option
  from their own form's **In option** (`forms.InOptionMixin`: the options of its day's groups; the field is dropped when
  the day has none, so pages that had no groups keep their query counts; the meal page uses `MealPageForm`, the day's
  Meals formset doesn't). `OptionGroup` is in `changes.TRACKED` ("choice": prompt, decision, time); undoing a pick
  reopens, undoing a reopen isn't offered. The To do page lists open groups first. **Booklet:** an open group prints "Prompt — undecided" with each
  option and its items; a picked one prints "Prompt: chosen (cost — notes)" and its items with the day's. (S1 converted
  choose-your-adventure sections into groups — or a note on the same row when one had a confirmation — before S2
  retired the type; decision to-dos were converted into groups, merging into a matching one, by retire-decision-todos
  D1 and removed in D2: trips 0054 wrote any options left on done to-dos into their notes, "Options considered: A;
  B (chosen)", and refuses while an open one has options; 0055 dropped `TaskOption` and `BookingTask.kind`. Every
  to-do is a booking to-do; `convert_day_first`, `trips:trip_convert`, `task_options` and `option_add` are gone.)
- **Typed choices** (typed-choices plan T1; trips 0052): `OptionGroup.kind` any (default; choices before T1) / stay /
  eat / do / travel, with the kind's shared fields `nights` (stay), `meal_type` + `start_time` (eat), `start_time` /
  `end_time` (do), `mode` (travel). `Option` gains a catalogue link (at most one of `poi` / `activity` / `event` /
  `city`, `option_one_target`, SET_NULL), `place_text`, `nights` (a stay override; blank = the group's), `from_text` /
  `to_text`, `mode` (a travel option's own mode, trips 0063; blank = the group's — its line and Pick use it), and `made` (generic, the item Pick creates — T2). For a stay `est_cost` is per night: `Option.own_cost` =
  its `costs.estimate` total (B1: nightly × `stay_nights`, × 1 while unknown, unless its basis says per room / per
  person; people from `options.attach`'s `option._people`) feeds `options._costs` and the trip estimate;
  `Option.kind_line()` is the box's and the booklet's line ("EUR 95.00/night × 3 = EUR 285.00 · Maximilianstraße",
  "Augustiner Keller · EUR 40.00", "Hacker-Festzelt · 11:00–16:00", "Train · Augsburg → Munich") — on the default basis
  with no rooms / people exactly as before T1's wording (so the booklet snapshot holds), otherwise `costs`' line. `OptionGroupForm` (**What is this choice
  about?**, the kind's fields shown by Alpine, the others cleared in `clean`) and `OptionForm(kind=…)` (`KIND_FIELDS`;
  catalogue pickers from `catalogue_places` — Food & drink first for eat —, `catalogue_activities`,
  `catalogue_events`, the city box for a stay, built once per trip object `_option_pickers` and shared by
  `share_choices`, so the page's count doesn't grow with rows; the formset takes the posted kind, and saving a changed
  kind stays on the page). `quick_add.choice_kind(prompt)` (pure) guesses the kind — stay / meal words / travel words
  (not "walk") / else do — for + Add's **Options** and `group_new` (`?prompt=`, `?kind=` overrides). `options.load`
  select_relates the option's catalogue link, so the trip page's pin holds.
  **Pick makes the item** (T2): `options.make_item(option)` (the one place) copies a typed option once into a
  `Lodging` (check-in = the day, + `stay_nights` or 1, city / address / nightly rate / notes + link, then
  `fill_day_cities`), a `Meal` (`meal_type`, `reserved_time` = the choice's time, `poi`), a `TripActivity` (kind from the
  title, ticket for an event; place = option's place, event venue or activity venue, else typed; start / end from the
  choice) or a planned `TransportLeg` (mode, from / to matched to cities like + Add, zones), saved **inside the
  option** (`item.option`) and remembered in `option.made`; `make_for(group)` does the chosen option, or every taken
  option of a split; an option with items put in by hand makes nothing, `made` set → reused (picking again), a deleted
  item is made again. `option_pick` then redirects to `trip_detail?item=<anchor>` (the panel opens it; JSON `{"url",
  "anchor"}` for fetch); `group_split` makes one per track. Reopen deletes nothing (the item stays in its option, not
  counting). History: the pick's own "choice" line (undo reopens) and an "Added …" line for the item, not batched,
  so the pick stays undoable.
  **Ideas, map and notes** (T3): `ideas.fits(idea, group)` (a typed choice takes ideas of its kind —
  `ideas.choice_kind` —, "Anything" any); the shelf's **Add as an option** lists only fitting open choices
  (`idea.fitting_groups`, set in `trip_detail`), `idea_option` refuses one that doesn't fit, a new choice from an idea
  gets its kind, and on a typed choice `ideas.fill_option` copies the idea's notes and catalogue link into the option's
  own fields (no item; Pick makes it) — on "Anything" the item still comes along. The trip map's **Choices** layer
  (`options.map_features`, one query in `trip_map_data`, switch off by default): a faint pin per option of an open typed
  choice with a place, "Day N · prompt: undecided · 👍 n". Catalogue notes reach an open choice's options in the trip's
  one notes query (`trip_notes.items_of` adds `day.open_groups`' options; `options.load` select_relates the event's
  activity and venue), folded under the option "ⓘ N notes from the catalogue".
- **Split** (day-first plan P5; no migration): `OptionGroup.split(tracks, user)` (option → travellers; state `split`,
  nothing `chosen`) from `trips:group_split` (`/trips/<pk>/choices/<id>/split/`, editors; `forms.SplitForm`: a radio row
  per person on `day.roster`, everyone placed once, at least two options taken — else "pick it instead"; prefilled, so
  it also changes a split; linked as **Split** on an open box and the group page, **Change who goes** on a split one).
  An option someone takes in a split counts (`options.taken`; `counts_q()` adds `group.state == split` with an `Exists`
  on its travellers), so Not booked yet, the estimate and the map add every track. `options.attach` gives a split group
  `tracks` (taken options, `who` "Debbie, John") and `considered`, files the tracks' items in `option.items` and marks
  them `item.track`, moves a track's notes out of `day.ordered_sections`, and sets `day.split_groups`.
  `itinerary.timeline` keeps tracked items out of the shared timeline / Any time / Food ideas and adds the group as one
  entry (kind "split", at its `start_time` or its earliest item's; else `day.untimed_splits`); `itinerary.tracks(group)`
  gives each track `track_timeline` / `track_any` / `track_food`. `attach_stays` shows a tracked stay in its track on
  check-in and as `day.track_stays` ("Sleeping (Debbie, John): …") on other nights, never as `day.stay`. Page:
  `partials/_split_group.html` (columns from `sm`, stacked on a phone). Booklet: `pdf.booklet_context` sets
  `day.shared_legs` / `shared_activities` / `shared_meals` (tracked items out of the day's tables) and
  `pdf/_track.html` prints each track — a two-column `.tracks` table for two, stacked `.option`s for more; the
  snapshot fixture splits Day 4's afternoon between Ada and Bo. History: summary "split: Debbie → Castle; …"; undo
  reopens.
- **Ideas shelf** (day-first plan P6; trips 0050, bucketlists 0007/0008): `TripIdea` (trip, `title`, `notes`, at most one
  of `city` / `poi` / `activity` / `event` — `tripidea_one_target` —, `kind_hint` travel / stay / do / eat, `added_by`,
  `placed` = generic link to the item or `Option` it became; on the shelf while `placed_id` is null). `Vote` now has
  `option` or `idea` (`vote_one_target`, `vote_once_per_idea`). `apps/trips/ideas.py`: `load(trip, viewer)` (two queries,
  `trip_detail` only, so the day fragment's pin is unchanged), `idea.kind` (its hint, else from the link: a `food` place
  → eat, event / activity / place → do, else note), `fill(idea, item)` (catalogue place — venue for an activity or event
  —, event, city and notes onto the item), `counted(trip)` (ideas placed on something that counts, P4/P5's rule),
  `return_to_shelf` (a `post_delete` on legs, stays, activities, meals, sections and options clears `placed`),
  `map_features` (the map's **Ideas** layer: faint `marker: "idea"` pins for shelf ideas with a place, switch off by
  default). Views in `idea_views.py`: `idea_add` / `idea_vote` (`comment`), `idea_edit` / `idea_delete` (its adder while
  they may comment, editors any), `idea_place` (editors; a day and a kind → `views._make_on_day`, + Add's builder, then
  `fill`; JSON for fetch like + Add), `idea_option` (editors; `target` = `group-<id>` an open group or `day-<id>` a new
  "<title> or …" group; a catalogue-linked idea also gets its item inside the option), `idea_from_catalogue`
  (`/trips/ideas/from/<poi|city|activity|event>/<pk>/`: the member's unfinished trips they may comment on; one idea per
  target per trip). Page: `trips/partials/_ideas.html`, the fold after About this trip (`#ideas`, `#idea-N`); goals'
  owners through the shell partial `partials/_idea_goals.html` (loads `bucketlists:idea_goals` JSON after the page:
  "Debbie's goal"); **Save for someday** (shell partial `partials/_save_idea.html` → `bucketlists:save_idea`, on shelf
  ideas and Considered options: the target, else the title; refused when already on the list); **Add to a trip** on
  place / city / activity / event pages (shell partial `partials/_trip_add_button.html`, `url … as`). Ideas join
  `changes.TRACKED` ("idea": title, notes) and the Your data export; never public, not in the booklet or calendar.
  `bucketlists:trip_done` offers only goals whose idea is `counted` (or linked without an idea).
- **Edit this day** (trip-page UX plan, U5): each day on the trip page has an "Edit this day" link for
  editors to `trips:day_edit` (opened in the panel, P2), the day's workshop and the no-JS place where things on a day
  are added: **Add to this day** (first the one-line + Add, as on the trip page (P7); then a leg via the inline quick add, a stay, an activity, a meal via the meal formset
  `#meals`, a section — Note, Travel notes (P3; S2) —, + Choose one, and a contact or note for
  the whole day; a to-do from its item's page), **On this day** (`views._day_workshop`: the day's stays — Check out / Check in / Sleeping —
  then the day's items in the trip page's order —
  `itinerary.timeline`, then sections, then food ideas — each with its confirmation numbers and linked
  contacts/notes and Edit / Confirmations / Contacts & info, via `partials/_workshop_row.html`; every
  link comes back to the day page), then the day details and meals form. Saving the day returns to
  `next` when it's on this site (Settings' days table passes its own address), else to
  `trip_detail#day-N`, which opens that day (`views._day_back`). Saving a section returns to the day
  page's `#on-this-day`.
- **Tidy suggestions** (trip-page UX plan, U7; trips 0033 `TidyDismissal`): `apps/trips/tidy.py` is pure
  (no Django) and takes a plain snapshot (`tidying.snapshot(trip)`); it suggests where text repeats
  something that has a home: a narrative line naming the day's leg / stay / meal / activity
  (`repeats_item`), a "Book…" callout repeating an open task (`callout_task`: delete it, or keep it as an
  info note on the task's item), a phone number in text or trip notes (`phone` → a contact linked to the
  named meal/section; a "name / notes / Phone:" block in the trip notes becomes one contact), trip notes
  repeating legs/stays or listing numbered options (`notes_repeat`, `notes_options` → a "choose one" group on the day its heading or lines name, else Day 1 flagged "check it"; never a decision to-do),
  a logistics table titled like an activity (`table_activity` → an info note on it), "Day N" written
  on another day (`day_slip`, flag only) and an empty phase that is only "<time> — Dinner" next to the day's
  one meal of that type (`meal_phase`: give the meal that `reserved_time` — `tidy.clock_time`, am/pm from the
  meal type when missing — and delete the phase; review only) and a callout naming a place / activity / event linked on
  that day — the items' own links plus an event's activity and venue and an activity's venue (`catalogue_note`,
  catalogue-notes N5: "Move it to the catalogue" creates a `CatalogueNote` on it — pending and submitted for review,
  published when staff apply it; tone from the callout — and deletes the section; `tidying.apply(…, user)`; review
  only). **High confidence** only for kinds 1–2 when the item *leads*
  the line (after an optional "Lunch:" label, followed by a dash/bracket/end — not "Borough Market →
  Tate Modern") or the callout's title says Book/Reserve/Critical. **Suggestions only**: the review page
  `trips:trip_tidy` (`/trips/<pk>/tidy/`, editors; linked from the trip page's ⋯ menu) shows them by
  day, unticked, with before → after; `tidying.apply` runs the ticked ones in one transaction,
  re-checking each against the current text (a stale one is skipped and reported); "Not this" stores a
  `TidyDismissal` (the suggestion's stable key). `manage.py tidy_trip --trip <pk> [--apply]`: dry run
  lists everything; `--apply` applies only high-confidence kinds 1–2, never phones, notes, tables or
  slips. No detection runs on the trip page.
- **Contacts and info notes link to items** (trip-page UX plan, U4; trips 0031): `TripInfo` (trip-wide
  know-how: title, body paragraphs, url, order) and `Contact` (now with `address`, `url`) are the
  *sources*; `ItemLink` links one to a *target* of the same trip — a leg, stay, activity, meal, a
  day's section, or the day itself (`models.LINK_SOURCES` / `LINKABLE`; generic keys on both ends,
  `ItemLink.link()` checks the trip, once per pair; `GenericRelation`s on both ends delete links with
  either). `itinerary.attach_links` resolves the trip's prefetched `item_links` (two fixed queries
  with `infos`): `item.refs` (a one-line ☎ with tel:/mailto:, or an ⓘ that expands, via
  `partials/_refs.html`, on each item's row/card; a stay's contact also on every "Sleeping" line),
  `day.good_to_know` (linked to the day or its sections) and each source's `on` ("On: Day 5 · …"
  links). Reference → Contacts (`#contact-N`) and Info (`#info-N`) are their homes. The booklet prints
  them in full where they surface and in Reference (Contacts, Info). Editing: the **Contacts & info**
  block (`partials/_item_links.html`, `trips:item_links` `/trips/<pk>/links/<kind>/<id>/`: attach one
  the trip has, create a contact or note on the spot, or remove — never deletes) on the leg and
  stay and activity pages and reached from the day page (sections, meals, the whole day)
  and the section page; each contact/note has its own page with ticks for its items
  (`trips:contact_new/edit/delete`, `trips:info_new/edit/delete`, `forms.linkable_choices`); Settings
  lists them under Contacts & info. Never public;
  `trip_leak_finders` also forbids contact phones and emails.
- **Day assembly is shared** (`apps/trips/itinerary.py`, trip-page UX plan U1): pure functions over
  the trip page's prefetch, used by both the web page and the booklet — `place_legs` (legs per day,
  placement, `travel_total`, stray legs), `timeline` (U3: a day's timed items, Any time, Food
  ideas), `attach_links` / `anchor` (U4), `overview` / `open_day` (U2) and `attach_stays` (`day.stay` = where you sleep that night,
  `checking_in` / `checking_out`). Put new per-day derivations there, not in a view or a template.
- **The booklet is snapshot-guarded:** `tests/test_booklet_snapshot.py` renders the booklet HTML for a
  fixture with every item kind and compares it to `tests/snapshots/booklet.html` (whitespace
  collapsed; no database ids in it). Web changes must leave it alone; when a phase deliberately
  changes the booklet, rerun with `UPDATE_SNAPSHOTS=1 python manage.py test
  apps.trips.tests.test_booklet_snapshot`, review the diff and commit the snapshot.
- **PDF booklet:** "Download PDF" on the trip page → `trips:trip_pdf` (`/trips/<pk>/booklet.pdf`), anyone
  who can see the trip, never public (it has confirmation numbers). Its own print template
  `trips/pdf/booklet.html` (US Letter, running header with trip and day, page X of Y; cover, days at a
  glance, one section per day with its stay, legs, sections and meals, then confirmations / stays /
  contacts / still to book) rendered by WeasyPrint (`apps/trips/pdf.py`), from the same prefetch as the
  trip page (`views._trip_page_queryset`). WeasyPrint needs `libpango-1.0-0 libpangoft2-1.0-0
  libharfbuzz-subset0` on the server; without them the view says so and redirects (`PdfUnavailable`)
  instead of a 500. Pictographic emoji are stripped (no emoji font on the servers).
  **Budget version** (booklet-budget BB1; no migration): `trip_pdf?budget=1` (header: Download PDF ▾ **PDF with
  budget**; without JavaScript both links show; same access, never public; file `<slug>-booklet-budget.pdf`; the offline
  worker keeps only the plain one, no query strings) adds `item.to_pay` under legs, stays (on their check-in day),
  activities, meals and track items — `budget_plan.to_pay(item, payments)` (`payments_by_key(expenses)`, the For keys):
  "To pay: €48 (booked €96, paid €48)" (a costed booking, printed once on its first covered item, "… for 4 journeys"),
  "To pay there: ≈ €48" (an estimate, unbooked or no booking needed), "Paid", or nothing when the site doesn't know; in
  the item's own currency, never converted (another currency's payment is named) — and `pdf/_budget.html` at the end:
  `budget_plan.booklet(trip, days, groups, expenses)` = `plan` in the trip's home currency (per category and total:
  planned, of which booked, paid, left to pay; rates used; not converted; undecided choices as one line), no per-person
  figures. Built from the booklet's own prefetch plus one expenses query (`test_booklet_budget` pins plain + 1, fixed
  per page); the plain booklet runs none of it and its HTML is unchanged (the budget CSS is behind `{% if budget %}`).
  Snapshot `tests/snapshots/booklet_budget.html` (the plain fixture plus a part-paid booking, a paid one, a no-booking
  estimate and a CHF amount with no rate; `UPDATE_SNAPSHOTS=1 … test_booklet_budget`).
  **Cover photo** (trips 0053): `Trip.cover_photo` (FK `Media`, SET_NULL; always one of the album's photos, separate
  from the album's own cover) — Settings' and New trip's **Booklet cover** (`#cover`, inside the trip's own multipart
  form, saved with it: `forms.CoverPhotoForm` = `PictureFormMixin`'s `picture` / `remove_picture` through the shared
  `partials/_picture_field.html`, upload → `Trip.add_photos`, plus `choose`, a radio grid of the trip's photos; upload
  wins, then remove, then choose) and Photos' **Use on the booklet** (`trips:trip_photo_booklet`).
  `pdf.cover_image(trip)` embeds it as a JPEG `data:` URI scaled to `COVER_SIDE` (1800 px), so WeasyPrint never
  fetches a private file; unreadable → plain cover, logged. Never public.
- **URLs:** `trips:` at `/trips/` (list, `<pk>/`, `new/`, `profile/`, days, sections, comments);
  `trips_staff:dashboard` at `/staff/trips/`, gated by `User.can_access_staff`. The user admin
  with role and trip-access inlines is registered from `apps/trips/admin.py`.
- Management commands: `dedupe_travelers`,
  `audit_public_leak`, `unescape_html`. Tests: `python manage.py test apps.trips` (the whole suite, in parallel, takes
  about 70 seconds).


## Rules carried over from the itinerary project

These bit that project once each; they apply here from Phase 1 on.

- **A migration whose FK points at the user must depend on accounts 0002 or later**, not only on
  `swappable_dependency(settings.AUTH_USER_MODEL)` (which means accounts 0001): the user table became
  `users` in 0002, and without it the migration's SQL names `accounts_user` (caught in R13 with `sqlmigrate`).
- **Read every `makemigrations` proposal for `RemoveField` / `DeleteModel` before applying it**,
  and confirm with `sqlmigrate` that a rename is a `RENAME`, not a `DROP`.
- **`manage.py shell` runs against the real database.** Take a `pg_dump` before any shell command
  that writes or deletes.
- **Never chain `|date` / `|time` after a time-zone filter.** Leg times render through their
  `at_zone` filters. Here it is worse than in itinerary: `UserTimezoneMiddleware` activates each
  reader's zone, so the mistake renders in the reader's zone instead of UTC and is harder to spot.
  Add a test with a non-UTC user.
- **Trip access goes through `Trip.objects.visible_to(user)` / `Trip.can()`** — 404 for no grant,
  403 for a refused action. `Trip.status` and `Trip.travelers` are never access checks.
- **A Django template comment or tag must not wrap onto a second line**; it is emitted verbatim.
