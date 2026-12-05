# Standards alignment

Status: S1 built (branch `standards-v2-phase1`, PR #10); S2 built (branch `standards-v2-s2`, awaiting review). Brings the code in line with shared web
standard v2 (`AGENTS.md`). Source: **Known gaps** in `AGENTS.project.md`. One branch per phase, in order; stop at
the end of each phase. Remove a gap from `AGENTS.project.md` when its phase is merged.

## S1 — Agent files and docs (done on the branch)

`AGENTS.md` (shared v2), `AGENTS.project.md`, `CLAUDE.md` as an import shim; feature notes to
`docs/architecture/README.md`, plan status to `docs/plans/STATUS.md`, `docs/decisions.md` started; references to
`CLAUDE.md` in code comments, scripts, CI and plans updated (applied migrations left untouched).

## S2 — Settings and tooling (built on the branch)

- `manage.py` defaults to `config.settings.prod` (`test` for `manage.py test`); add `.envrc` with
  `DJANGO_SETTINGS_MODULE=config.settings.dev`; check every script and unit sets the module explicitly.
  James runs `direnv allow` on the dev machine. Done: `manage.py`, `.envrc`, the dev-side scripts
  (`sync_dev_from_prod.sh`, `restore_check.sh`, `runreset.sh`, `sbl_notify`'s fallback) and the docs.
- Move the ruff config from `ruff.toml` to `pyproject.toml` (no rule changes).
- CI: check that `AGENTS.md` matches the `web-standards` tag its header names (done: first CI step).

## S3 — Trips component layer, step 1

Redefine `.trips-ui .btn`, `.btn-quiet`, `.btn-danger`, `.card`, `.chip`, `.badge-*` and the form styles on top
of the shared `sbl-*` classes (CSS only; tests that assert class names keep passing). Check the trip page, a day
page and the booklet snapshot.

## S4 — Templates and front end

- Remove inline colours from the location add/edit pages, the approval dashboard and bucket-list item cards; add
  a test that page templates carry no colours.
- Replace browser `confirm()` on trips and album pages with inline confirmation.
- `beforeunload` unsaved-changes warning on long forms; `loading="lazy"` on image grids.

## S5 — Django patterns audit

`transaction.atomic()` around form + formset saves; `on_delete=PROTECT` for shared assets with a clear message;
`.filter().first()` where a missing record is normal; "only one may be X" in `save()`; upload type and size limits.
Report findings first; fix in small commits.

## S6 — CSV import

`-` clears a cell; unknown columns and unmatched lookups are errors; choice columns by code or label; read
Windows-1252, write UTF-8 with BOM; confirm re-validates the stored upload; a row error refuses the whole file;
`import_catalogue --apply` command (dry run by default). **Ask James** before turning unknown-column warnings into
errors (existing spreadsheets may carry extra columns).

## S7 — Deploy script

Lock against concurrent runs; refuse a dirty checkout; `pip install` only when requirements changed; health check
against Gunicorn directly as well as through nginx; deploy log; print rollback commands on failure. James runs
the first deploy with it.

## S8 — Media and staff

Move the remaining file fields in `accounts`, `trips` and `rewards` onto `media_app.Media` (its own plan first —
data moves); confirm `can_access_staff_dashboard` is only granted through a group; decide on a read-only staff
tier; every staff page has a help entry (test).

## S9 — Migrations habit

No code: one model change per migration from now on (already in `AGENTS.md`). Nothing to build.
