# Standards alignment

Status: S1–S5 and S7 merged (S7 2026-12-06); S8 built (branch `standards-v2-s8`, awaiting review). S6 to do; S9
has no code.

## S1 — Agent files and docs (merged)

`AGENTS.md` (shared v2), `AGENTS.project.md`, `CLAUDE.md` as an import shim; feature notes to
`docs/architecture/README.md`, plan status to `docs/plans/STATUS.md`, `docs/decisions.md` started; references to
`CLAUDE.md` in code comments, scripts, CI and plans updated (applied migrations left untouched).

## S2 — Settings and tooling (merged)

- `manage.py` defaults to `config.settings.prod` (`test` for `manage.py test`); add `.envrc` with
  `DJANGO_SETTINGS_MODULE=config.settings.dev`; check every script and unit sets the module explicitly.
  James runs `direnv allow` on the dev machine. Done: `manage.py`, `.envrc`, the dev-side scripts
  (`sync_dev_from_prod.sh`, `restore_check.sh`, `runreset.sh`, `sbl_notify`'s fallback) and the docs.
- Move the ruff config from `ruff.toml` to `pyproject.toml` (no rule changes).
- CI: check that `AGENTS.md` matches the `web-standards` tag its header names (done: first CI step).

## S3 — Trips component layer, step 1 (merged)

Redefine `.trips-ui .btn`, `.btn-quiet`, `.btn-danger`, `.card`, `.chip`, `.badge-*` and the form styles on top
of the shared `sbl-*` classes (CSS only; tests that assert class names keep passing). Check the trip page, a day
page and the booklet snapshot.

Built: the SITE COMPONENTS block moved in front of TRIPS in `styles.css`, and each trips class is listed on its
shared rule — `.btn` / `.btn-quiet` / `.btn-danger` on `sbl-btn-primary` / `-outline` / `-danger`, `.card` on
`sbl-card`, `.badge-*` on the `sbl-badge-*` colours (ready → success; draft, high → warning; critical → danger;
medium → info; done, mode, low → neutral), form labels and controls on `sbl-label` / `sbl-input` / `sbl-check`.
`sbl-btn` gained `cursor-pointer` (buttons showed the arrow cursor). Visible changes on trips pages: badges lose
their outline; inputs get the site's focus ring; labels are semibold; buttons lose their small shadow. Full suite
passes, booklet snapshot unchanged; not looked at in a browser here.

## S4 — Templates and front end (merged)

- Remove inline colours from the location add/edit pages, the approval dashboard and bucket-list item cards; add
  a test that page templates carry no colours.
- Replace browser `confirm()` on trips and album pages with inline confirmation.
- `beforeunload` unsaved-changes warning on long forms; `loading="lazy"` on image grids.

Built: the location add/edit pages' Bootstrap-era `<style>` blocks (hex colours with `!important`) gone, their
picture tiles use utilities; the detail header's dark gradient is an overlay element and flags use classes; the
home heading's shadow is a utility. `partials/_confirm_button.html` replaces all nine `confirm()` calls.
`core/unsaved.js` + `data-unsaved-warning` on trip settings, leg, stay, location edit, event, activity and account
settings forms. `loading="lazy"` on the location lists, detail grids, dashboard and picture pickers.
`apps/pages/tests/test_template_colours.py` keeps colours, `confirm()` and `alert()` out of page templates, with an
allow-list (members' category colours and staff-set queue colours: kept as data, a recorded deviation — James,
2026-12-05). The unused Bootstrap-era `rewards.js` deleted (James). Browser-side behaviour not checked in a browser here.

## S5 — Django patterns audit (merged)

`transaction.atomic()` around form + formset saves; `on_delete=PROTECT` for shared assets with a clear message;
`.filter().first()` where a missing record is normal; "only one may be X" in `save()`; upload type and size limits.
Report findings first; fix in small commits.

Findings and fixes (James chose all four, 2026-12-05):
- Atomic saves: `checklist_edit` (checklist + items), `trip_rates` (rate rows), `trip_budget` (cost + who shares
  it) now save in one transaction; the other form + formset views already did.
- PROTECT: bucket-list goals (activity / city / event), reviews (activity / event / city / place) and events
  (city) no longer cascade. Three migrations, no SQL, depending only on their own app's previous migration so the
  migration tests needn't pin them. The event and activity delete views show what's in the way.
- `.get()`: saving an item's contacts & info no longer crashes on a link deleted meanwhile.
- Uploads: 20 MB on the profile avatar and cover; role-request documents must be a PDF or a photo (by contents),
  up to 10 MB (`apps/core/uploads.py`).
- Not changed: `vendors` contact `is_primary` (app unused).

## S6 — CSV import

`-` clears a cell; unknown columns and unmatched lookups are errors; choice columns by code or label; read
Windows-1252, write UTF-8 with BOM; confirm re-validates the stored upload; a row error refuses the whole file;
`import_catalogue --apply` command (dry run by default). **Ask James** before turning unknown-column warnings into
errors (existing spreadsheets may carry extra columns).

## S7 — Deploy script (merged)

Lock against concurrent runs; refuse a dirty checkout; `pip install` only when requirements changed; health check
against Gunicorn directly as well as through nginx; deploy log; print rollback commands on failure. James runs
the first deploy with it.

Built: `scripts/deploy.sh` runs from a `main()` function (so a pull that changes the script can't mix old and new
lines), takes a `flock` on `/tmp/deploy-<service>.lock`, refuses tracked local changes, installs requirements only
when `requirements.txt` changed (or with `--force`), checks `/` and `/healthz/` on Gunicorn's socket
(`/run/<service>/<service>.sock`, through `sudo curl`) before the public checks, appends one line per run to
`logs/deploy.log` (git-ignored), and on failure prints the rollback commands with the pre-migration dump.
`deploy_staging.sh` passes the commit from before its `reset --hard` and always uses `--force`. Tested here
against a stand-in server (normal, requirements + migration, nothing new, dirty checkout, failed health check,
concurrent run); not yet run on the VPS.

## S8 — Media and staff (built on the branch)

Move the remaining file fields in `accounts`, `trips` and `rewards` onto `media_app.Media` (its own plan first —
data moves); confirm `can_access_staff_dashboard` is only granted through a group; decide on a read-only staff
tier; every staff page has a help entry (test).

Decided by James 2026-12-06 and built:

- **One staff gate:** the `Staff` group. Accounts 0020 (data only) creates it with the permission, puts in it
  everyone who had the permission directly and every active `is_staff` user, then removes the direct grants. Every
  staff page uses `apps.core.staff.staff_only`: the approval pages and event city-linking used to need only
  `is_staff`; the accounts pages redirected members to sign in (now 403). The user admin no longer shows
  individual permissions. Staff privileges inside member pages still check `is_staff` (known gap).
- **Read-only tier:** not now (deviation).
- **Media:** no move (deviation). Avatars and covers can't point up from `accounts` to `media_app`, the reward
  logo is in `media_app`'s own layer, and the two private file fields must stay out of the public library.
- **Help:** new sections in `running-the-site` (trips overview, approvals expanded, role requests, member
  accounts, staff access); a "?" on all 13 staff pages; `apps/pages/tests/test_staff_pages.py` finds every
  `staff_only` view and checks the gate (visitor, member, the `is_staff` flag alone) and the help link.

## S9 — Migrations habit

No code: one model change per migration from now on (already in `AGENTS.md`). Nothing to build.
