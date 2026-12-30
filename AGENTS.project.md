# AGENTS.project.md — ShareBucketList

Project facts, project-only rules, deviations from the shared standard (`AGENTS.md`, v3) and known gaps for
`jjennings308/django-travel-site`. Read `AGENTS.md` first; this file adds to it. Feature-level detail (how each app
works, the rules behind it and their history) is in `docs/architecture/README.md`, and plan status is in `docs/plans/STATUS.md`.

## Project facts

- **Site:** ShareBucketList (`SITE_NAME`) — bucket lists, trips, activities, locations and events.
  Production https://sharebucketlist.com; staging https://staging.sharebucketlist.com (basic auth).
- **Server:** shared Debian 13 VPS (`james@tazcomputer.com`, also hosts SoHo and others). Repo at
  `/var/www/travel_site`, owner `www-data`, group-writable; `james` deploys as a member of group `www-data` with
  `umask 002`. Service `travel_site.service` (gunicorn, 2 workers, Unix socket
  `/run/travel_site/travel_site.sock`). Staging: `/var/www/travel_site_staging`, service `travel_site_staging`.
  Sudo there needs a password, so service and nginx changes are run by James.
- **Database:** PostgreSQL 17 everywhere. Dev uses the machine's own Postgres on `127.0.0.1:5433`; the role needs
  `CREATEDB` for the test databases. Dev data is replaced from production nightly (`scripts/sync_dev_from_prod.sh`).
- **Tailwind:** `django-tailwind` (dev only), app `theme/`. Source `theme/static_src/src/styles.css`; built
  `theme/static/css/dist/styles.css` (committed). Commands: `manage.py tailwind start` / `tailwind build`.
  Templates link `{% static 'css/dist/styles.css' %}`, not `{% tailwind_css %}`.
- **Settings:** `manage.py` defaults to `config.settings.prod` (`test` for `manage.py test`); `.envrc` sets
  `config.settings.dev` on the dev machine (per machine, git-ignored; servers have none). Dev-side scripts (`sync_dev_from_prod.sh`, `restore_check.sh`,
  `runreset.sh`, `sbl_notify`) set the dev settings themselves.
- **Requirements:** `requirements.txt` (production), `requirements-dev.txt` (`-r requirements.txt` + tailwind,
  browser-reload, tblib, ruff).
- **Mail:** smtp2go in production. Errors through `apps.core.alerts.AlertEmailHandler`; job emails through
  `apps.core.job_mail.report`, `manage.py notify_admins`, `sbl_notify` and `scripts/run_job.sh`.
- **Analytics:** self-hosted Umami; token URLs listed in `core.context_processors.ANALYTICS_SKIP`.
- **Backups:** on the homelab box (daily, 14 / 8 / 12 retention), monthly restore drill
  (`scripts/restore_check.sh`). Set-up in `scripts/README.md`.
- **Help guides:** markdown in `apps/pages/help/<slug>.md` with a fixed header.

## Dependency layers

The goal is that any app can be lifted into another project by taking it plus the layers below it.
What makes that possible is the direction of imports. Apps live in `apps/` and import each other
as `apps.<name>`; James's other Django projects (e.g. SoHo) use the same `apps/` convention, so a
lifted app dropped into another project's `apps/` keeps working without import rewrites.

**Imports only point down this list.** An app may import from its own layer only when the order
inside the layer allows it (listed left to right; a later app may import an earlier one). Names
in the table are app labels; the code is at `apps/<label>/`.

| Layer | Apps | May import |
|---|---|---|
| 0. Base | `core` | nothing local — Django and third-party only |
| 1. Identity | `accounts` | `core` |
| 2. Platform services | `notifications`, `media_app`, `approval_system`, `rewards` | layers 0–1 (`approval_system` → `notifications` is allowed) |
| 3. Catalog | `locations`, `activities`, `vendors`, `events`, `catalogue_notes` | layers 0–2; within the layer: `activities` → `locations`; `vendors` → `locations`; `events` → `locations`, `activities`; `catalogue_notes` → `locations`, `activities`, `events` |
| 4. User content | `bucketlists`, `trips`, `reviews`, `recommendations`, `agent_desk` | layers 0–3; within the layer: `bucketlists`, `reviews` and `recommendations` → `trips`; `bucketlists` → `reviews`; `agent_desk` → `trips`, `bucketlists` |
| 5. Site | `pages`, `admin_tools` | anything |

`theme` (django-tailwind) and `config` sit outside the ladder and outside `apps/`.

Rules that follow from this:

- **Never `from apps.accounts.models import User` outside `accounts`.** Models use
  `settings.AUTH_USER_MODEL` in the FK; code uses `django.contrib.auth.get_user_model()`. An app that
  imports the concrete `User` can only ever run inside this project.
- **A cross-layer FK pointing up is a design error, not an import problem.** A string reference like
  `"trips.Trip"` hides the import but still makes the lower app's migrations depend on the higher one.
  If a lower model needs to know about a higher one, put the FK on the higher model, or use a
  `GenericForeignKey`, or a signal.
- **Pin `label` in every `apps.py`** (`name = "apps.trips"`, `label = "trips"`). The label decides table
  names, content types and migration history; pinning it is what made the move into `apps/`
  data-neutral, and keeps any later move data-neutral too. Most models here already set `db_table`
  explicitly — keep doing that for new models.
- **Always import other apps absolutely as `apps.<name>`.** Relative imports are fine inside one
  app; no `sys.path` tricks, no bare `from trips…`.
- **Each app ships its own templates** under `apps/<app>/templates/<app>/`; only the shell
  (`base.html`, `partials/`, `components/`) lives in the top-level `templates/`.
- Keep `docs/architecture/app_dependencies.md` (arrows mean "imports") and the `LAYERS` /
  `SAME_LAYER_ALLOWED` tables in `scripts/check_layers.py` in step with this table.

### Checking it

```bash
python scripts/check_layers.py      # exits 1 and lists each violation
```

It parses every app's imports under `apps/` with `ast` (migrations skipped) and flags upward imports,
same-layer imports not listed above, concrete `apps.accounts.models.User` imports outside `accounts`,
bare (un-prefixed) imports of a local app, and any Django app directory at the repo root other than
`config` and `theme`. `apps.core.tests.test_layers` runs it, so `manage.py test` fails on a violation.

The violations found at commit `ddd00d7` (`core` → `accounts`/`trips`/`bucketlists`, `accounts` →
`locations`, ten concrete `User` imports) were fixed in Phase 0.5.

A migration with an FK to the user depends on `accounts` 0002 or later. Lower-layer templates reach higher apps
only through shell partials using `{% url … as %}`.

## Project rules

- **Abstract bases** (`apps/core/models.py`): `TimeStampedModel`, `UUIDModel`, `SlugMixin`, `SoftDeleteModel`,
  `PublishableModel`, `FeaturedContentMixin`. Slugs via `generate_unique_slug`.
- **Moderation:** user-submitted content inherits `Approvable` (`approval_status`, `ApprovalLog`); public filters
  use `approval_status=ApprovalStatus.APPROVED`. Locations also carry the legacy `ReviewableMixin` — keep its
  `super()` call. Staff submissions publish directly; members' wait in the queue.
- **Trip access** always goes through `Trip.objects.visible_to(user)` / `Trip.can()`. Never use `Trip.status` or
  `Trip.travelers` as an access check. A new trip URL needs its answer for the travel agent's role in
  `apps/agent_desk/tests/test_access.py` ("book" is what that role may do; "edit" stays editors only).
- **Trip leg times** are wall-clock times with their own zone, rendered through the `at_zone` filters — never chain
  `|date` / `|time` after a zone filter. Test with a non-UTC user.
- **Units and currency** follow each user's settings (metric and USD stored; converted with `conversion_tags`).
- **Staff:** staff are the `Staff` group (it carries `accounts.can_access_staff_dashboard`; never give the
  permission to a person; the user admin has no permissions field). Every staff page is wrapped in
  `apps.core.staff.staff_only` (visitors sign in, members get 403) and has a "?" link to its section of the
  `running-the-site` guide; `apps/pages/tests/test_staff_pages.py` finds every `staff_only` view and fails on a
  missing gate or help link. Tests make staff with `apps.core.testing.make_staff`. `/staff/` dashboard
  (`pages:staff_dashboard`). New staff to-dos go in `_attention()`. Member roles are groups
  (`Vendors`, `Content Providers`) granted by approving a `RoleRequest`. `SIGNUP_MODE` decides
  who may register: `invite` is the default in code; production is `open` (2026-12-29).
- **Public sign-up:** a self sign-up is never linked to a `Traveler` by name (`User._self_registered`), and nothing
  that matches a stranger to existing private data by name may be added. Accounts never verified are deleted after 30
  days (`prune_unverified_accounts --apply`, daily).
- **A visitor's list** ("Your list") is owned by `apps/bucketlists/shortlist.py`; nothing else reads or writes its
  session key. It holds (kind, id) only, shows only what a signed-out visitor may see, and is never sent to analytics.
- **Components:** `sbl-card`, `sbl-btn` + `sbl-btn-primary` / `-secondary` / `-accent` / `-danger` / `-outline`,
  `sbl-input`, `sbl-label`, `sbl-badge-*`, `sbl-alert-*`, `sbl-list`, `sbl-table`, `sbl-page-title`. Page shell
  partials: `partials/_page_header.html`, `breadcrumb_list` / `{% breadcrumbs %}`, `{% filter_bar %}`,
  `components/feedback/empty_state.html`, `partials/_pagination.html`. Date widgets in `apps/core/widgets.py`.
  Palette `earth-*`, `warm-*`, `accent-*`; `warm-500` for secondary text, `warm-400` decoration only; white-text
  buttons use clay, olive or `earth-ochre-dark` (`test_tokens.py`).
- **Confirming and unsaved changes:** destructive buttons use `partials/_confirm_button.html` (asks inline, Yes /
  No; no `confirm()`); long forms carry `data-unsaved-warning` (`core/unsaved.js`, loaded by `base.html`). A test
  keeps colours, `confirm()` and `alert()` out of page templates.
- **Deleting catalogue items:** members' bucket-list goals and reviews, and a city's events, `PROTECT` what they
  point at; delete views catch `ProtectedError` and show `apps.core.protect.in_use_message`. Shared upload checks
  (size; PDF or photo by contents) are in `apps/core/uploads.py`.
- **Business logic:** don't add more to `apps/trips/views.py`; move what you touch into a service when practical.
- **Private files:** `apps.core.storage.private_storage` (`private_uploads/`), served through access-checked views.
  HEIC/HEIF uploads are converted to JPEG on save (`pillow-heif`).
- **Offline:** a service worker caches trip pages; CDN files are fetched with CORS (never opaque copies).
- **CSV import/export** (`/staff/import/`, `admin_tools`, `manage.py export_catalogue`): kinds in order countries,
  regions, cities, places, activities, events. Natural keys: country by ISO code; region by name in country; city by
  name + region in country; place by name in city (ignoring capitals); activity by name; event by name + start
  date. The upload waits in the session between preview and confirm.
- **Reference data** order: `import_countries` → `import_regions` → `import_cities` → `import_national_parks` /
  `import_sports_venues` → `populate_flag_emojis` → `country_flags`.
- **Tests:** tests needing real transactions subclass `apps.core.testing.RestoringTransactionTestCase`. After adding
  a migration, drop the parallel test copies (`test_travel_site_1…N`) or run once without `--keepdb`.
  `manage.py perf_report` times key pages.
- **Deploy:** `bash /var/www/travel_site/scripts/deploy.sh` (`--force` re-runs every step); staging
  `scripts/deploy_staging.sh [branch]`. One line per run in `logs/deploy.log`; on failure it prints the rollback
  commands. Details in `scripts/README.md`.

## Deviations

| Shared rule | What SBL does | Why | Decided |
|---|---|---|---|
| Time zone is the business's zone | `TIME_ZONE = "UTC"`; each user's zone (`AccountSettings.timezone`) activated by `UserTimezoneMiddleware` | Users and trips span many zones | James, 2026-12-05 |
| Front-end files vendored | Alpine, Bootstrap Icons, flag-icons and Leaflet from a CDN, pinned to an exact version with SRI; a test enforces it. Updating one means bumping the offline worker's cache name | Already built and tested this way with the offline worker | James, 2026-12-05 |
| Dev email backend is console | Dev sends real SMTP to the dev mailbox | Checks real delivery and formatting | James, 2026-12-05 |
| Page templates never contain colours; colour fields store token slugs | Members' bucket-list category colours and staff-set approval-queue colours are stored as hex and applied inline (`categories.html`, `_item_card.html`, the approval dashboard), allow-listed in `test_template_colours.py` | They are data the member or staff choose, not design | James, 2026-12-05 |
| Read-only staff tier | None: one Staff group, and every staff page can act | Nobody needs to look without acting yet | James, 2026-12-06 |
| One media library holds every file | Avatars and cover photos (`accounts`), reward logos (`rewards`) and the private role-request documents and trip confirmations keep their own file fields | `accounts` is below `media_app` and `rewards` shares its layer, so neither may point at `Media`; private files must stay in private storage, outside the public library | James, 2026-12-06 |
| `?v=` only in DEBUG | `site_branding` context processor adds `?v=` in DEBUG only | Matches the rule; listed for clarity | — |

## Known gaps

Where the code doesn't follow `AGENTS.md` yet. Fix through `docs/plans/standards-alignment.md`; don't copy these
patterns into new code.

- **Trips component layer** (decided by James 2026-12-05, option C): trips pages use a second, scoped set of
  classes (`.trips-ui .btn`, `.btn-quiet`, `.btn-danger`, `.card`, `.chip`, `.badge-*`, form styles) ported from
  the itinerary project, and `.trips-ui` re-points `zinc-*` to `warm-*`. Step 1 (done in S3): those classes now sit
  on the same rules as the shared `sbl-*` classes in `styles.css`, so trips looks like the rest of the site; the
  trips block keeps only its extras (card padding, badge marks, select arrow). Step 2: rename the trips
  templates to `sbl-*` classes and `warm-*` colours when touched or in one cleanup phase, then remove the layer.
  New trips templates use `sbl-*` classes.
- `vendors.VendorContact.is_primary` doesn't demote the previous primary in `save()` (contacts are unused;
  the app itself now holds the travel agent's business record; fix if contacts come into use).
- CSV: no `-` to clear; unknown columns are a warning, not an error; choice columns by code or label, Windows-1252
  input, UTF-8 BOM output, re-validation on confirm and the whole-file refusal on a row error — check;
  no `import_<x> --apply` command.
- Migrations: one model change per migration — not yet the habit.
- Staff privileges inside member pages (auto-approving their own submissions, seeing pending catalogue items, the
  header's staff links) still check the `is_staff` flag, not the Staff group. Accounts 0020 put every active
  `is_staff` user in the group, so today they match; move a check to `User.can_access_staff` when you touch it.
- **Complex functions** (ruff `C901`, limit 10; decided by James 2026-12-24): these scored over 15 and are marked
  `# noqa: C901  # revisit` to be simplified. Functions scoring 11–15 carry a plain `# noqa: C901`. Don't add
  either mark to new code.
  - 32: `_convert` (`apps/admin_tools/importers.py`)
  - 30: `_apply_one` (`apps/trips/tidying.py`)
  - 23: `handle` (`apps/locations/management/commands/import_regions.py`)
  - 22: `parse` (`apps/admin_tools/importers.py`)
  - 20: `plan` (`apps/trips/budget_plan.py`)
  - 19: `shift` (`apps/trips/reschedule.py`)
  - 18: `shift_plan` (`apps/trips/reschedule.py`)
  - 18: `attach` (`apps/trips/options.py`)
  - 18: `build` (`apps/trips/calendar.py`)
  - 17: `plan` (`apps/trips/route.py`)
  - 17: `trip_people` (`apps/trips/people_views.py`)
  - 16: `restore` (`apps/trips/changes.py`)
  - 16: `_published` (`apps/pages/search.py`)

## Visual UI Review
- Do not use `curl` for authenticated staging or public UI checks.
- Run `~/.claude-browser/ui-shot.sh <staging|public> <route> [out_file]` to capture screenshots.
- Open the resulting PNG with the `Read` tool before reporting layout, contrast, overflow, or login-redirect issues.
- Re-run `~/.claude-browser/ui-shot.sh` after CSS/template fixes to verify.
