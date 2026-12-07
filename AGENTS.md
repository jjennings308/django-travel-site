# AGENTS.md — Web Project Standards

<!-- Shared web standard v3 (2026-12-06). This file is identical in every project.
     Master copy: github.com/jjennings308/web-standards. Do not edit it here: change the master copy, tag a
     version, and run scripts/sync_standards.sh in each project. CI fails if this copy differs from its tag. -->

Standard practices for James's Django web projects. This file is the same in every project and applies to any
coding agent (Claude Code, Codex, Cursor, …). Placeholders: `<project>` is the project's short name; `<app>` is a
Django app.

## Read the project file first

Before starting, read **`AGENTS.project.md`** at the repository root. It names this project's apps, servers, paths
and commands, holds the rules that only apply here, and lists the project's **Deviations** from this file.

- A rule in `AGENTS.project.md` overrides this file **only if it is listed under Deviations**. Any other
  conflict between the two files, or between either file and the code: stop and ask.
- A deviation records: what this file says, what the project does instead, why, and who decided it and when.
- **Known gaps** in the project file are places where the code doesn't follow this file yet. Don't copy the
  old pattern into new code; follow this file for anything new.
- Agent-specific files (`CLAUDE.md` and similar) only import or point to these two files. They hold no rules.

## Technology

- Python 3.13, Django 6, PostgreSQL in every environment (dev, tests, CI, staging, production) — no SQLite.
- Tailwind CSS v4, design tokens in an `@theme` block (no `tailwind.config.js`). How Tailwind is run (standalone
  CLI, npm or `django-tailwind`) is a project choice named in the project file. Alpine.js 3. No webpack or other
  JavaScript bundler.
- Gunicorn behind Nginx on a Debian VPS, run by a systemd service as `www-data`.
- `python-dotenv` + `os.environ` for settings from `.env`. `ruff` for linting and formatting, configured in
  `pyproject.toml`.
- Images: Pillow. Rich text (django-ckeditor-5) only where a project needs it.

## How to work

- Make small, focused changes. Don't refactor or reformat unrelated code.
- If a plan, the docs and the code disagree, stop and ask rather than picking one.
- Before asking to commit, run the checks in *Testing and code quality*. **Ask before committing**, before adding
  a dependency, and before deleting data, records or files.
- Grep the whole codebase before renaming or removing anything (fields, templates, URL names, CSS classes tests
  assert, settings).
- If something can't be verified here (browser-side JavaScript, a server step that needs sudo), say so instead of
  claiming it works. Server-side sudo steps are run by James.

## Plans and decisions

- Large features get a plan in `docs/plans/<feature>.md` before any code, split into phases. One branch per
  phase, built in order. Open questions are marked "Ask James" and answered before the step that needs them.
  Stop for approval at the end of each phase.
- **One plan file per feature, and it is the source of truth.** It overrides chat prompts, older copies and notes
  kept outside the repo. When the direction changes, update the plan in place: never start a second file for the
  same feature. If anything disagrees with the plan, stop and ask.
- Every plan starts with a **status line** (`Status: draft | approved | in progress (phase N) | done YYYY-MM-DD`)
  and links to any mockups.
- A plan keeps a short **design log** of choices made within the feature, newest first: date, decision, who
  decided, and status (current / superseded / not chosen). Superseded and rejected options stay, struck through,
  with a one-line reason, so they aren't reintroduced. Decisions that affect the whole project go in
  `docs/decisions.md` instead ("decided by James 2026-12-05").
- The plan holds only the **current** spec plus a **Next task** section. Before starting, read the code and
  confirm what's already built; don't redo finished work.
- **When a feature ships:** set the status to done, move any rule that should outlive the feature into
  `AGENTS.project.md` (and `docs/decisions.md` if it's a decision), then move the plan to `docs/plans/done/`.

## Project layout

```
manage.py
config/                     # project package (not an app)
    settings/base.py        # shared settings, loads .env
    settings/dev.py  test.py  prod.py   (+ staging.py where there is a staging site)
    staticfiles.py          # static storage class + collectstatic ignore rules
    urls.py  wsgi.py
apps/<app>/                 # every Django app; imported as apps.<app>, label pinned to <app>
    models.py views.py forms.py urls.py admin.py
    services.py             # multi-step actions (see Where code goes)
    templates/<app>/        # app templates, namespaced
    templatetags/  management/commands/  static/<app>/
    tests/                  # test_<area>.py files
templates/                  # site shell only: base.html, partials/, components/
scripts/                    # deploy.sh, check scripts, sync/backup scripts
docs/plans/                 # active feature plans, one per feature, each with a status line
docs/plans/done/            # shipped plans
docs/decisions.md           # decision log
AGENTS.md                   # this file (shared)
AGENTS.project.md           # project facts, project rules, deviations, known gaps
```

The Tailwind source and built-CSS paths and the requirements files are named in the project file.

## Dependency layers

- Apps are layered so a lower app never needs a higher one. Imports only point down. The project's layer table
  lives in `AGENTS.project.md`, and a check script enforcing it runs in the test suite.
- Same-layer imports only where the project file allows them.
- An FK pointing up a layer is a design error: put it on the higher model, or use a signal / generic relation.
- Never import the concrete `User` outside `accounts`; use `settings.AUTH_USER_MODEL` / `get_user_model()`.
- Pin `label` in every `apps.py`; set `db_table` explicitly on new models. Import other apps absolutely
  (`apps.<name>`).

## Settings and environment

- Settings are split: `base.py` → `dev.py` / `test.py` / `staging.py` / `prod.py`.
- `manage.py` and `wsgi.py` default to `prod`, so a forgotten setting fails safely. `manage.py test` defaults to
  `test`. Dev machines use `direnv`: a `.envrc` at the project root exports
  `DJANGO_SETTINGS_MODULE=config.settings.dev` (run `direnv allow` once). An explicit `DJANGO_SETTINGS_MODULE`
  always wins; systemd units set it explicitly.
- All secrets and per-machine values come from `.env`. `.env` is never committed. Keep `.env.example` up to date
  with every variable, a comment on what it's for, and no real values.
- `prod.py` refuses to start without a real `SECRET_KEY` (≥ 50 characters, not `django-insecure…`) and
  `ALLOWED_HOSTS`. `DEBUG` is always off in production.
- **Do not modify production settings** without being asked.
- Time zone: `TIME_ZONE` is the business's zone, with `USE_TZ = True`. Store UTC; in code and templates use
  `timezone.localdate()` / `timezone.localtime()`, never `date.today()` or naive datetimes.

## Static files and CSS

- **Tailwind runs only on dev machines.** Commit the built CSS with any template or CSS change. Production never
  runs Node.
- Production runs `collectstatic`, which writes content-hashed copies through a **strict**
  `ManifestStaticFilesStorage` subclass in `config/staticfiles.py`. A `{% static %}` path that doesn't exist is a
  500, so a test checks that every `{% static %}` reference in templates exists. `{% static %}` links to the hashed
  name, so every deploy busts browser caches. No `?v=` query strings outside `DEBUG`.
- Run `collectstatic` **without `--clear`** so the still-running app keeps its old hashed files; the deploy script
  prunes unused hashed files after a week. Restart after `collectstatic`.
- Exclude the Tailwind source from `collectstatic`. Never commit `STATIC_ROOT`.
- CI fails if the committed CSS doesn't match a fresh Tailwind build.
- Third-party front-end files (Alpine, icon fonts, small libraries) are **vendored** under `static/` at a pinned
  version. Never load an unpinned version from a CDN.

## Templates and design system

- **Colours are design tokens** in the Tailwind `@theme` block. Admin-editable colour fields store token slugs
  (`bg-primary`), never hex values.
- **Page templates never contain colours.** No `style="color:…"`, `background-color`, hex codes or
  `var(--color-…)` in page templates. Colour and presentation live in shared component classes and reusable
  component templates (`templates/components/…`). Structural layout (grid, flex, padding) may appear in pages.
  Emails and PDFs are allowed exceptions. A test (or the grep
  `grep -n "background-color\|color:\|var(--color-" <template>`) keeps page templates clean.
- One shared set of component classes (buttons, cards, inputs, badges, alerts) named in the project file. Never
  inline-style a button. Don't add `!important` utilities.
- If a component can't do what a page needs, extend the component — don't work around it inline. Ask if unsure.
- One look for pages: shared partials for page titles, breadcrumbs, filter bars, empty states and pagination.
  Labels, buttons and titles are sentence case.
- Forms: date, time and datetime fields use the browser's pickers through shared widgets; a test enforces it.
- Keep business logic out of templates: compute in views, model methods/properties, services or template tags.
- Separate content from presentation where staff edit copy: editable text lives in content models; components
  hold colours, images and layout. Use `display_name`-style fields for public labels and keep `name` internal.
- Phones: every page fits at 390 px without sideways scroll; tap targets at least 44 px below `sm`.
- Accessible markup: alt text on images, real `<button>`s for actions, `loading="lazy"` on image grids.

## Alpine.js and front-end behaviour

- Alpine is loaded once in `base.html`. Small behaviour is inline `x-data="{…}"`. Larger behaviour is a plain
  global function (`function itemPage() { return {...} }`) in a script under `apps/<app>/static/<app>/`, used
  with `x-data="itemPage()"`. Don't use `alpine:init` listeners.
- Partial updates: forms post with `fetch()` sending the CSRF token and an `X-Requested-With: fetch` header; the
  view returns a partial (or JSON). Without that header the same view redirects with a flash message, so
  everything works without JavaScript.
- Never use browser `alert()` / `confirm()`. Confirm destructive actions inline ("Remove? Yes / No") or on a
  confirm page.
- Warn on leaving a page with unsaved form changes (`beforeunload`), comparing against a snapshot taken on load.
- Remember UI state (open sections, dismissed popups) in `sessionStorage` unless it must persist longer.

## Django code

- Follow Django's own conventions unless this file says otherwise.
- Before writing something new, search for an existing helper, component, widget or service and extend it.
  Choose one shared system across the site over a per-app copy.
- Names say what a thing is in the site's own words, not `data`, `obj`, `tmp`, `x`. Booleans read as questions
  (`is_`, `has_`, `can_`). Use the same name for a thing in the model, form, URL name and template.
- Comments explain why, not what; give the plan step or date behind a non-obvious rule.
- Use the Django ORM. Raw SQL only with a comment saying why the ORM can't do it, always parameterised, never
  built from user input. Hand-written SQL in migrations is fine.

### Where code goes

- **Views handle the request only:** permissions, read input, call a form or a service, choose the response.
- **Data-integrity rules stay on the model** (`clean()`, `save()`, constraints). They must hold however the data
  changes (admin, shell, imports).
- **Simple questions about one record are model methods or properties.**
- **Multi-step actions with side effects go in `apps/<app>/services.py`** as plain functions — anything that
  touches several models, sends email, calls an outside API or writes an audit trail. Views, admin actions and
  management commands call the same function.
- Small shared helpers that aren't actions go in modules named for what they do (a `utils/` package of named
  modules is fine; a catch-all `utils.py` isn't).

### Patterns

- Class-based views for new apps; in existing code, follow the surrounding app. POST/redirect/GET after every
  successful form submit.
- Validation lives in models and ModelForms. Imports and other bulk paths validate through the same forms.
- Save multi-part forms (form + formsets) together in one `transaction.atomic()` only if all are valid;
  otherwise re-render with errors and the user's typed values.
- Abstract bases live in `apps/core/models.py` (at least `TimeStampedModel`; the project file lists the rest).
  Inherit from them.
- "Only one may be X" rules are enforced in the model's `save()`, which demotes the previous holder.
- Slugs are generated from the name only when empty (`-2`, `-3` on collision) and **never change on rename**.
- Use `.filter(...).first()` rather than `.get()` where a missing record is a normal state; templates handle
  `None`.
- Counts are computed (annotations or properties), not stored, unless a signal keeps them current.
- Avoid N+1 queries: `select_related` / `prefetch_related`, annotate counts. Key pages have query-count tests.
- `on_delete=PROTECT` for references to shared assets, with a clear message listing what uses it when deletion is
  blocked. `SET_NULL` for optional links.
- Site-wide values live in a singleton settings model, injected by a lazy context processor.
- Preserve the user's place with `?next=`, validated with `url_has_allowed_host_and_scheme`.
- Prefer deactivating or soft-deleting over hard deletes. Deleted user-visible files move to a `deleted/` folder.
- Mark deprecated code clearly ("DEPRECATED — do not extend") and keep it until its replacement is verified.

## Media and private files

- One media library model is the single source of truth for images, videos and documents. Other models reference
  it; none store their own files.
- Public uploads are served by nginx from `MEDIA_ROOT`, in per-owner subfolders. Sensitive uploads use a private
  storage outside `MEDIA_ROOT` and are served only through access-checked views.
- Uploads are validated by type and size and converted on save where needed (metadata and GPS dropped).
- Files placed on the server are registered by an idempotent `import_*` command that skips files already recorded
  and the `deleted/` folder. Reference data is loaded by idempotent commands in dependency order.
- Keep storage swappable (local disk now, S3-compatible later) as a settings-only change.

## Email

- Mail settings come from `.env`; never hard-code a provider or put credentials in settings files. Always send
  with Django's mail functions, so the backend is a settings-only swap. Never set `EMAIL_BACKEND` in `.env`.
- Backends by settings file: dev console, test locmem, staging console, production SMTP.
- `DEFAULT_FROM_EMAIL` must be an address the provider is allowed to send as (the SMTP user or a verified domain).
- Server errors go to `ADMINS` through a scrubbed handler: no locals, POST data, cookies or headers; one email
  per distinct error per hour.
- Emails from scripts and scheduled jobs go to `ADMINS` through one shared helper — never a per-script address or
  a crontab `MAILTO`. No secrets or personal data in bodies.
- Mailing lists use double opt-in (confirm link only) and a separate signed unsubscribe token.

## Staff tools and permissions

- Day-to-day operations happen in a purpose-built, mobile-first staff portal (`/staff/`). Django admin is for
  configuration and deeper edits.
- Access tiers are Django groups; a group carries the permissions. Never assign permissions to individual users.
  Read-only tiers see the same pages without edit controls; every POST from them returns 403. Hide nav items a
  tier can't use.
- Django admin is open only to staff with explicit model permissions and to superusers. Site-wide configuration,
  user accounts, layout components and credentials stay with superusers.
- Every portal page has short, task-based help, and a test fails if a page has none or a help link doesn't
  resolve.

## Security

- **Secrets** come only from `.env` or the environment — never in code, settings files, tests, templates, URLs,
  logs, emails or commit messages. API keys go in headers, not query strings.
- **Input**: every user input goes through a form or ModelForm, server-side, even when the browser checks it too.
  Never build SQL, file paths or redirects from raw request values.
- **CSRF** stays on. Every form that changes data is a POST with `{% csrf_token %}`; `fetch()` sends the token.
  The only allowed `@csrf_exempt` is one-click unsubscribe (RFC 8058), protected by a signed token, with a comment
  saying so.
- **Permissions** are checked on the server in every view that shows or changes private data, never only by
  hiding a button. No access → 404 (so the record's existence isn't revealed); can see but not act → 403. Tests
  cover both.
- **Escape** user content. `|safe` only on trusted content (sanitised rich text, rendered help markdown), never on
  raw user input.
- **Private data** (passport, phone, account numbers and the like) never goes in logs, error emails, job emails or
  analytics. Pages whose URL holds a secret token are excluded from analytics. Staging gets disguised copies of
  production data only.
- **Production hardening** stays on: `DEBUG` off, HTTPS redirect, secure and HttpOnly cookies, HSTS,
  `check --deploy` clean (documented silences only).
- **Dependencies**: `pip-audit` in CI fails on any known vulnerability; an unfixable one goes in
  `.pip-audit-ignore` with a reason.

## CSV import / export

- Upload → preview (new / update / error per row) → confirm. Nothing is saved until confirmed; confirm
  re-validates from the stored upload. One transaction per import: any row error refuses the whole file. Imports
  never delete.
- One file per kind, imported in dependency order. Export writes the same columns, so an export re-imports with no
  changes. Rows match existing records on a stable key (slug or a natural key named in the project file).
- Blank cell = keep the existing value; `-` = clear it. Booleans accept yes/no, y/n, true/false, t/f, 1/0, x.
  Choice columns accept the code or the label. Unknown columns and unmatched lookups are errors, never silent
  creates.
- Dates are `m/d/yyyy` (what Excel shows); ISO also accepted; never `d/m/yyyy`. Times accept 24-hour and
  12-hour. Write UTF-8 with BOM; read UTF-8 or Windows-1252.
- Management commands (`export_<x>`, `import_<x> --apply`, dry run by default) alongside the portal pages.

## Migrations

- One model change per migration step, each committed separately so it can be reverted on its own.
- Add fields nullable or with safe defaults first; migrate data; switch code; remove old fields last, only after
  verifying. Data moves get a dry-run-capable management command.
- Postgres refuses index creation after a data change in the same transaction: keep schema and data migrations
  separate.
- Review every generated migration before running it. Flag anything that drops columns or tables; confirm a
  rename is a `RENAME` with `sqlmigrate`.
- Never edit an applied migration. The deploy script takes a `pg_dump` before migrating.
- `manage.py shell` against a real database: take a `pg_dump` before any write.

## Testing and code quality

- Tests go in `apps/<app>/tests/test_<area>.py`, using Django's runner. Cover permissions (each tier, 404 and
  403), validation failures and the main paths. Mock full module paths.
- While iterating: `manage.py test apps.<app> --keepdb --noinput`. Before asking to commit: the full suite with
  `--keepdb --parallel --noinput`. A test that fails only in parallel is an isolation bug — report it, don't drop
  the flag.
- Before asking to commit, all must pass: the full suite, `ruff check`, `ruff format --check`,
  `makemigrations --check --dry-run`, the layer check, and a Tailwind build if templates or CSS changed.
- Don't say a feature works until its tests pass; say what was run and name anything untested.
- CI (GitHub Actions) runs on pushes and pull requests to `main`: `pip-audit`, ruff, the layer check,
  `makemigrations --check`, `check --deploy`, the full suite on PostgreSQL, and the committed-CSS check.

## Git, staging and deploy

- `main` is what's deployed. Work happens on a feature branch (one per plan phase or fix) merged into `main` by a
  pull request once CI passes, with a merge commit that summarises it. Never commit directly to `main`; never
  rewrite its history.
- Commit logical chunks separately with descriptive messages. Never commit secrets, `.env`, `STATIC_ROOT`, media
  or private-upload folders, or `node_modules/`.
- **Code flows up, data flows down:** code goes dev → GitHub → server; production data is copied down to dev and
  staging (personal data disguised on staging), never the other way.
- **Never edit files on the server.** Every change goes through git and the deploy script.
- A staging site (basic auth, mail to console) deploys any branch through the same deploy script.
- `scripts/deploy.sh` (on the server): lock against concurrent runs → refuse a dirty checkout → `git pull
  --ff-only` → `pip install` only if requirements changed → `check --deploy` → `pg_dump` + `migrate` when
  migrations are pending → `createcachetable` if the database cache is used → `collectstatic` (no `--clear`) →
  restart → health check against Gunicorn directly and through nginx (home page, stylesheet, `/healthz/`; exit 1 on
  failure) → prune old hashed static files. Log every deploy; on failure print exact rollback commands (rollback
  stays manual because of migrations).
- On the server, run management commands as the app user with the venv's python:
  `sudo -u www-data /var/www/<project>/.venv/bin/python manage.py <command>`. Media is owned by `www-data`.
- Production is backed up daily off the server, with a restore drill at least monthly.

## Important

- Do not modify production settings.
- Do not commit secrets or passwords.
- Ask before adding new dependencies.
- Ask before committing, and before deleting data, records or files.
- Never commit directly to `main`.
- Keep `AGENTS.project.md` (rules, deviations, known gaps) and `docs/` up to date. Never edit this file inside a
  project; changes go to the master copy in `jjennings308/web-standards`.
