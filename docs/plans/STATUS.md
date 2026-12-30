# Plan status

Moved from `CLAUDE.md` ("Work plan") on 2026-12-05. Each plan's own file in this folder is the spec;
this file is the running status and history. Completed phases describe the code as it was at the time.

Two pieces of work, in this order: tidy the dependency layers (Phase 0.5), then merge the
itinerary app into this project (Phases 1–4), with the move into `apps/` (Phase 3.5) between
styling and integration. Work on a branch; do one phase per branch/PR. Completed phases below are
kept as history and describe the flat layout as it was at the time; their paths are not current.

**Decisions** (1–3 answered 2026-10-07: 1 = nothing to keep, drop and replace; 2 = no outside users or production database, migration history may be reset; 3 = move the role onto `TripGrant` per trip, as its own step after Phase 1). **Still open — stop and ask James before the step that depends on it:**

1. Does anything in this project's current `trips*` tables need keeping? (Decides whether
   Phase 1 is drop-and-replace or needs a data migration.)
2. Does this project have outside users or a production database? (Decides whether
   migration history can be reset in Phase 1.)
3. ~~Trip access model~~ — done on branch `phase-1b-grant-roles`: role per `TripGrant`;
   `creator` stays app-wide; sharing (grant management) stays staff-only for now.
4. ~~Rewards~~ — answered 2026-10-18 (R11): one membership model, `trips.RewardsMembership` keyed to
   `Traveler`, linked to the `rewards` catalogue (`rewards` can't point at `Traveler`: it's a lower layer).
   Phase 4 only.

### Phase 0 — prep

Status: done. Django is on 6.1.2; both databases were dumped to `~/db_backups/*_20261007-133218.dump` (custom format, restore with `pg_restore`).

- `pg_dump` both databases before anything else (this one's container, and `itinerary` on
  `localhost:5432` — command in the itinerary CLAUDE.md under "Database").
- Upgrade Django 6.0.1 → 6.1.x (itinerary is on 6.1.1); `manage.py check` clean.

### Phase 0.5 — dependency layers

Status: steps 1–6 done on branch `phase-0.5-layers`; `check_layers.py` is clean.

Smallest useful set; each is independent and can be its own commit.

1. Create `pages` (`python manage.py startapp pages`); move the views from `core/views.py` that
   touch other apps, with their URLs and templates. Keep URL names working (namespace `pages:`
   plus redirects or updated `{% url %}` tags — grep templates for `core:`).
2. Replace the `Country`-based currency choices in `accounts/forms.py`.
3. Switch the ten concrete `User` imports.
4. Pin `label` in every `apps.py`.
5. Add `scripts/check_layers.py`: encode the layer table above, parse imports with `ast`
   (skip `migrations/`), exit 1 on an upward import. Run it from a test in `core` too, so
   `manage.py test` fails on a violation.
6. Update `docs/architecture/app_dependencies.md`.

Leave the bigger decoupling (catalog apps, `approval_system` ↔ `notifications`) until after the
merge, when there are tests to lean on.

### Phases 1–4 — merging the itinerary app

The itinerary project (`~/projects/itinerary/code`, repo `jjennings308/itinerary`) is a separate
Django 6.1 app whose `trips` app is far more developed than ours: real trip data (Taos, Europe
2027), 13 migrations, and a full test suite. **Its `trips` app replaces ours.** Its CLAUDE.md is the
reference for how that app works; read its sections on access, the public view, time zones and
transport legs before changing anything in them, and carry those sections into this file when the
merge lands.

Why the two cannot simply coexist:

- **App label `trips` in both.** Table names don't clash (ours use `db_table` = `trips`,
  `trip_days`, …; theirs are `trips_trip`, `trips_day`, …), but one project cannot have two apps
  with one label or two migration histories under it.
- **App label `accounts` in both.** Theirs holds only `UserRole`.
- **User model.** They use stock `auth.User`; we use `accounts.User`. Every user FK on their side
  (`TripGrant.user`/`granted_by`, `Trip.created_by`, `Comment.author`, `Traveler.user`,
  `UserRole.user`) must point at `settings.AUTH_USER_MODEL`. Check their migrations for a literal
  `'auth.user'`.
- **URL namespace `trips:`** and template names (`trips/trip_detail.html`, `trip_form.html`,
  `dashboard.html`) in both.
- **CSS.** DaisyUI here already defines `.card`, `.badge`, `.btn`, `.hero`, `.avatar`, `.alert`,
  `.stat`, which their component layer also defines.

**Phase 1 — replace `trips` (lift and shift).** Status: done on branch `phase-1-trips`; dev
DB migrated, all 518 tests pass. Auth tests moved to `accounts/tests/test_auth.py`; password
change pages added to `accounts`; staff-lands-on-dashboard login behaviour dropped.


- Remove our `trips` app. What imports it today: `reviews/models.py` (FK; and
  `reviews/0001_initial` depends on `('trips', '0001_initial')`), `recommendations/models.py`,
  and the views that move to `pages` in Phase 0.5. Repoint them at the new `Trip`.
- Copy their `apps/trips` in as `trips/` (flat). Rewrite `apps.trips.` → `trips.` in imports
  **and** in serialized paths inside migrations (e.g. `apps.trips.models.validate_timezone_name`).
  Leave `to='trips.day'`-style references alone — they resolve by label. (Phase 3.5 reverses the
  prefix rewrite.)
- Move `UserRole` into our `accounts` as a new migration; rewrite `from apps.accounts` imports.
  Their rule that `accounts` never imports `trips` still holds and matches the layer table.
- Their `ItineraryUserAdmin` re-registers contrib's user admin to add inlines. Instead, add the
  role and trip-grant inlines to our `User` admin — registered from `trips/admin.py` (unregister,
  subclass ours, register), so `accounts` still does not import `trips`.
- Drop their `RoleAwareLoginView` and `registration/` templates; use our login
  (`EmailOrUsernameBackend`). Keep the behaviour that `?next=` wins. Repoint their password
  reset/change tests at our URLs.
- Their staff `/dashboard/` moves under `/staff/` and is gated by `can_access_staff_dashboard`,
  not `is_staff`.
- Their `/profile/` (traveler profile) must not clash with our account pages; mount it under
  `/trips/profile/` or link it from account settings.
- Templates extend our `base.html`.
- Migration history (dev DB, assuming Decision 1 = nothing to keep): drop our `trip*` tables,
  delete `django_migrations` rows for app `trips`, apply their `0001`–`0013`. `reviews` and
  `recommendations` then need fresh migrations because their FK constraints point at the old
  `trips` table. Run `remove_stale_contenttypes` afterwards.
- Their management commands come along unchanged: `import_itinerary`, `dedupe_travelers`,
  `audit_public_leak`, `unescape_html`.
- Done when their whole test suite passes under `config.settings.dev`.

**Phase 2 — move the data.**

Status: done 2026-10-07. 250 objects loaded (2 trips, 7 travelers, 7 grants, 6 roles, no
comments); accounts debbie, henry, john, regan and sara created with their itinerary password
hashes. Accounts with no email got `<username>@noemail.invalid` placeholders (`User.email` is
unique here) — replace them in the admin. Row counts match, both detail pages render,
`audit_public_leak` exits 0; neither trip had a public token. Backup taken first:
`~/db_backups/travel_site_pre_phase2_20261007-145050.dump`.


- Create `accounts.User` rows for their six people and `admin` with the **same usernames**.
- `dumpdata trips accounts.userrole --natural-foreign --natural-primary` from itinerary,
  `loaddata` here. Natural keys carry `Comment.content_type` and user FKs by username.
- Do **not** rebuild from `.docx` with `import_itinerary` — that discards every admin edit made
  since the original import.
- Verify: row counts per table match, every trip detail page renders, the detail page stays at
  19 queries (see the Trips section), `audit_public_leak` exits 0, existing `public_token` links resolve.

**Phase 3 — styling.** Status: done on branch `phase-3-styling` (scoped under `.trips-ui` rather than renaming classes, so no test changes). Remaining: compare a browser-printed trip PDF against the itinerary site by eye; the itinerary's own npm build and `app.css` retire with that repo (Phase 4).


- Port their component layer (`.card`, `.chip`, `.callout*`, `.badge-*`, …) and the
  `@media print` rules into `theme/static_src/src/styles.css`; map their `accent` tokens onto the
  earth palette. Their print output is the deliverable (trips are printed to PDF) — compare a
  printed trip before and after.
- Resolve the DaisyUI class collisions by prefixing one side. Their tests assert some class names
  (`callout-warning`, `badge-critical`), so a rename updates those tests too.
- Add the trips templates to the Tailwind `@source` globs; retire their standalone npm build and
  `static/css/app.css`.

**Phase 3.5 — move every app under `apps/`.** Status: done on branch `phase-3.5-apps-dir`. All step 10 checks hold: no migration changes, `showmigrations` identical, no stale content types, CSS hash unchanged, `audit_public_leak` 0, layer check clean (it now also flags root-level apps and unprefixed local imports). The `staticfiles/` refresh it turned up (Django 6.1 admin CSS, rebuilt Tailwind, one never-collected SVG) is committed separately; none of it came from the move.

Do it before Phase 4: Phase 4 adds cross-app FKs and imports, and every one of those would
otherwise need rewriting. The move is a **code-only change**. Labels are pinned (Phase 0.5 step 4)
and most models set `db_table`, so table names, `django_migrations` rows, content types,
permissions, `AUTH_USER_MODEL`, `"label.Model"` FK strings, URL namespaces, template names, tag
libraries and management command names all stay the same. Only Python module paths change
(`trips.views` → `apps.trips.views`). If any step suggests a database change, stop and ask James.

What moves: every directory at the root with an `apps.py` — `core`, `accounts`, `notifications`,
`media_app`, `approval_system`, `rewards`, `locations`, `activities`, `vendors`, `events`,
`bucketlists`, `trips`, `reviews`, `recommendations`, `pages`, `admin_tools`, plus any other app
found. What stays at the root: `config/`, `theme/` (django-tailwind finds it by
`TAILWIND_APP_NAME = "theme"`), `templates/`, `scripts/`, `docs/`, `staticfiles/`, `manage.py`.

1. **Baseline.** Start from a clean tree on the new branch. Take a `pg_dump` to
   `~/db_backups/travel_site_pre_phase3.5_<timestamp>.dump` (nothing should write, but it's cheap).
   Record, for comparison at the end:
   - `python manage.py showmigrations > /tmp/sbl_showmigrations_before.txt`
   - `sha256sum theme/static/css/dist/styles.css`
   - `python scripts/check_layers.py` is clean and the full test suite passes (518 tests).
   - Confirm every `apps.py` has an explicit `label`. If one doesn't, stop and ask — moving
     it would change its label.
2. **Move.** `mkdir apps && touch apps/__init__.py`, then `git mv <app> apps/` for each app.
   Commit this as a pure-move commit (the tree won't run yet) so `git log --follow` keeps history.
3. **`apps.py`.** In each, change `name = "<x>"` to `name = "apps.<x>"`. Do **not** touch
   `label`.
4. **Settings** (`config/settings/base.py`, and check `dev.py` / `prod.py`). Prefix module paths
   with `apps.`: `INSTALLED_APPS` (keep whichever form each entry uses — `"apps.trips"` or
   `"apps.trips.apps.TripsConfig"`), `MIDDLEWARE`, `TEMPLATES[...]["OPTIONS"]["context_processors"]`,
   `AUTHENTICATION_BACKENDS`, and any other dotted path (logging handlers/filters, form renderer,
   third-party settings). Leave `AUTH_USER_MODEL = "accounts.User"`, `TAILWIND_APP_NAME`,
   `ROOT_URLCONF`, `WSGI_APPLICATION`, and URL-name settings (`LOGIN_URL` etc.) alone.
5. **Imports and dotted-path strings in code** (everything except migrations). List hits with:
   ```bash
   APPS="core|accounts|notifications|media_app|approval_system|rewards|locations|activities|vendors|events|bucketlists|trips|reviews|recommendations|pages|admin_tools"
   grep -rnE "^\s*(from|import) ($APPS)(\.|\s|$)|[\"']($APPS)\.[a-z_]+(\.[a-z_]+)*[\"']" \
     --include=*.py --exclude-dir=migrations --exclude-dir=.venv --exclude-dir=node_modules apps config scripts
   ```
   - Rewrite `from <x>…` / `import <x>…` to `apps.<x>…`, including `AppConfig.ready()` signal
     imports, `include("<x>.urls")` in `config/urls.py` and any app `urls.py`, and
     `mock.patch("<x>.…")` targets in tests.
   - For quoted strings, rewrite **only module paths** (Django imports them):
     `"trips.urls"`, `"core.middleware.UserTimezoneMiddleware"`. **Leave label lookups alone**:
     `"trips.Trip"`, `apps.get_model("trips", "Trip")`, permission strings such as
     `"accounts.can_access_staff_dashboard"` (lowercase, but a label + codename, not a module),
     `"pages:home"`, `"trips/trip_detail.html"`. Decide each string by what Django does with it,
     not by its shape; don't run a blind `sed`.
   - Relative imports within one app stay as they are. Add no `sys.path` changes.
   - The grep above misses path segments that start with a digit: `test_planning.py` loads
     `"trips.migrations.0004_…"` with `importlib.import_module`, and only the test run caught it.
     Also grep for `import_module(` / `import_string(`.
6. **Migrations.** Grep `apps/*/migrations/*.py` for serialized module paths and rewrite them
   to `apps.<x>.…`:
   ```bash
   grep -rnE "^\s*import ($APPS)\.|\b($APPS)\.(models|utils|validators|fields|managers|storage)\b" apps/*/migrations/
   ```
   Typical hits: `import trips.models` with `trips.models.validate_timezone_name` (Phase 1 rewrote
   these from `apps.trips.` — this reverses it), `upload_to=` / `default=` callables, custom fields,
   `managers=[…]`, and non-model mixins in `bases=(…)`. Leave `to="<label>.<model>"`,
   `dependencies=[("<label>", "…")]` and `swappable_dependency(settings.AUTH_USER_MODEL)` alone.
   Do **not** regenerate, squash or reset migrations, even though Decision 2 allows it — it isn't
   needed, and it would put the data loaded in Phase 2 at risk.
7. **Tailwind.** In `theme/static_src/src/styles.css`, change the per-app `@source` globs to
   cover `apps/*/templates` (paths are relative to that file, so mirror the existing pattern, e.g.
   `@source "../../../apps/*/templates";`). Keep the top-level `templates/` glob. Run
   `python manage.py tailwind build`; the dist CSS should hash the same as the baseline. A
   difference means a template directory is no longer scanned — fix the glob and don't commit until
   the hash matches (or the diff is explained).
8. **Tooling, scripts and docs.**
   - `scripts/check_layers.py`: discover apps under `apps/`; map imports of `apps.<x>` to `<x>`
     for the `LAYERS` lookup (keep `LAYERS` keyed by label); match the concrete-`User` rule on
     `apps.accounts.models`; flag bare `import <x>` / `from <x>` of a local app; and flag any
     Django app directory (one with `apps.py`) at the repo root other than `config` and `theme`.
     Its test is now `apps.core.tests.test_layers`.
   - Grep `pyproject.toml`, `setup.cfg`, `.coveragerc`, `.pre-commit-config.yaml`, `.vscode/`,
     `scripts/*.sh` and `Makefile` (whichever exist) for app names, and update first-party
     settings (e.g. ruff/isort `known-first-party = ["apps", "config"]`).
   - Update paths in `docs/architecture/app_dependencies.md` and any app-level docs that link to
     other apps' files (`apps/approval_system/*.md`, `apps/accounts/docs/`).
9. **Static files.** `python manage.py collectstatic --noinput`, then `git status staticfiles/`.
   Expect no changes, since app static files are namespaced inside each app's `static/` folder.
   Investigate any change before committing.
10. **Verify** — all of these must hold:
    - `python manage.py check` is clean.
    - `python manage.py makemigrations --check --dry-run` says *No changes detected*. If it
      proposes anything, stop: a label or `db_table` changed.
    - `python manage.py showmigrations` diffs empty against `/tmp/sbl_showmigrations_before.txt`.
    - `python manage.py remove_stale_contenttypes` finds nothing to remove. If it lists anything,
      answer **no** and stop.
    - `python scripts/check_layers.py` is clean.
    - The full test suite passes (518 tests, about 12 minutes), including
      `QueryCountTests` at 19 queries.
    - `python manage.py audit_public_leak` exits 0.
    - The step 5 and step 6 greps return nothing.
    - `runserver` smoke test: log in, then open the home page, dashboard, a trip detail page, the
      staff dashboard and the admin. Existing dev sessions are logged out by the move — each stores
      the old auth backend path `accounts.backends.EmailOrUsernameBackend` — so logging in again is
      expected, not a bug.
11. **Close out.** Set this phase's status to done in this file, remove the "if there is no
    `apps/` directory" note at the top, and confirm the paths in this file match the tree.

**Phase 4 — integrate (incremental, each its own PR).**

- `Trip` destination and `Day` city as FKs to `locations.City` / `Country`;
  `audit_public_leak` must stay green.
- Optional links from `Meal` / `Section` to `activities`, `vendors`, POIs.
- ~~Rewards consolidation (Decision 4)~~ — done in R11 (see Trips → Rewards programs); `TripExpense`
  reinstated on the new `Trip`; post-trip rating feeding `reviews`.
- ~~"Plan this" from a bucket-list item to a new trip~~ — done ("Plan a trip", branch `bucket-lifecycle`).
- ~~Retire the itinerary site~~ — R11 (2026-10-18): it never ran anywhere but this machine (no nginx
  site or service on tazcomputer; neither trip had a public link, so nothing to redirect). Nothing wrote to
  its database after the 2026-10-07 merge; final dump `~/db_backups/itinerary_final_20261018-182819.dump`.
  James decides on dropping the local `itinerary` database and archiving the GitHub repo.

### Trip items and confirmations

Plan: `docs/plans/trip-items-and-confirmations.md` (one record per trip item, shown in the
trip-wide lists and on its day; confirmations attached to the items they confirm). Phases A–F,
one branch each, in order; "Ask James" decisions there must be answered before the phase that
needs them. Status: Phase A (legs evolve in place, shown once in each view) done on branch
`phase-a-legs-in-place`; Phase B (confirmations attached to items, Quick reference generated) done
on branch `phase-b-confirmations`; Phase C (convert logistics tables into linked legs, trip-wide)
done on branch `phase-c-convert-tables`; Phase D (new itineraries start as legs) done on branch
`phase-d-new-itineraries-as-legs`; Phase E (booking tasks point at what they're about) done on
branch `phase-e-booking-tasks`; then confirmations were reworked to attach like comments
(`confirmations-generic`) and Phase F was replaced by `TripActivity` (`trip-activities`). Done.

### Trip page UX

Plan: `docs/plans/trip-page-ux.md` (the web trip page redesigned for the web — Overview,
collapsible days with a timeline, Reference — while the PDF booklet keeps its layout behind a
snapshot test; contacts and info notes linked to items; decisions as tasks; a content clean-up
review). Phases U1–U7, one branch each, in order. Decisions answered 2026-10-16. Status: U1–U7 done
(2026-10-16, branches `u1-booklet-guard` … `u7-tidy`); the plan's "Data to fix by hand" list remains.

### Help center

Plan: `docs/plans/help-center.md` (user guides as markdown files in `apps/pages/help/`, listed on
`/help/` and shown at `/help/<slug>/`; staff guides gated; "?" links from the trip and edit pages).
Phases H1–H4, one branch each, in order. Status: H1 (the machinery; `adding-a-day` moved in) done on
branch `h1-help-machinery`; H2 (`reading-your-trip`, `sharing-and-access`, `bookings-and-confirmations`)
done on branch `h2-help-machinery`; H3 (eight more guides, `adding-a-day` re-checked) done on branch
`h3-help-guides`; H4 (help links on the trip and edit pages) done on branch `h4-help-links`. Complete.

### Site roadmap

Plan: `docs/plans/site-roadmap.md` (editors invite people, production backups, error alerts and a
health check, calendar feed, tickets on bookings, offline trip page, change digest and history,
checklists, budget in one currency, phone pass and Phase 4 loose ends; plus James's no-code
checklist). Phases R1–R11, one branch each, in order; "Ask James" decisions there come first.
Status: R1 (editors invite people; the People page) done on branch `r1-trip-invites`; R2 (production backups on popsicletoes.us, restore drill) done on branch `r2-prod-backups`; R3 (error emails, `/healthz/`) done on branch `r3-alerts-health`; R4 (calendar feed) done on branch `r4-calendar-feed`; R5 (tickets and documents) done on branch `r5-booking-files`; R6 (offline trip page) done on branch `r6-offline-trip`; R7 (change digest) done on branch `r7-change-digest`; R8 (history and undo) done on branch `r8-change-history`; R9 (checklists) done on branch `r9-checklists`; R10 (budget in one currency) done on branch `r10-budget-currency`; R11 (phone pass, one rewards model, itinerary site retired) done on branch `r11-phone-pass`. The roadmap is complete.

### Trip days as the overview

Plan: `docs/plans/trip-days-as-overview.md` (drop the web trip page's Overview table; each folded day's
summary carries stay, travel, highlights and ⚠; Needs attention becomes a banner; travellers, cities,
notes and cost move to an "About this trip" fold; the booklet is unchanged). One branch,
`v1-days-as-overview`. Status: done (2026-10-23).

### Edit by day

Plan: `docs/plans/edit-by-day.md` (Edit trip keeps only trip-level things; stays, legs, to-dos and their
confirmations and contacts are added from the day or the item's own page; currency selects offer the trip's
home currency plus the local one; leg time zones and city choices filled from the catalogue; logistics tables
fold into travel notes). Decisions answered 2026-10-25. Phases E1–E6, one branch each, in order. Status:
E1 (stays added and edited from the day: `trips:stay_new` / `stay_edit` / `stay_delete`, `stay_form.html` with the
Confirmations and Contacts & info blocks and an "Adjust the pin" fold; the stay card's Edit link; option → new
stay) done on branch `e1-stays-from-day`; E2 (the To do page `trips:trip_todo` — open by priority then due date, done
folded, for everyone who can see the trip — and `task_new` / `task_edit` / `task_delete` / `task_done` for editors;
`BookingTaskForm(trip=…)` narrows its pickers like `ScopedBookingTaskFormSet`; `?leg=` / `?stay=` / `?activity=` pre-pick;
the leg, stay and activity pages' `partials/_item_todos.html` with "Add a to-do for this"; the banner's to do / decisions
and Reference's "All to-dos" link there) done on branch `e2-todo-page`; E3 (Edit trip without the Lodging, Transport,
Confirmations, Contacts and Booking tasks formsets — they and their classes are deleted — plus All stays & legs and
Loose confirmations; the trip's own rates on the Budget page; Edit trip 63 → 26 queries / 898 → 130 ms on Europe 2027)
done on branch `e3-slim-edit-trip`; E4 (home currency + currency choices, see Trips → Currency choices) done on
branch `e4-currency-choices`; E5 (leg zones and names from cities, This trip / Everywhere else city selects, a city
from elsewhere joins the trip) done on branch `e5-catalogue-fill`; E6 (Add to this day offers Phase, Callout, Free text,
Travel notes, Choose your adventure — `views._add_section_types`, no Logistics table; an old table's page has "Make it
travel notes", `trips:section_to_travel_notes`, which only changes its type) done on branch `e6-travel-notes`. Complete.

### Catalogue notes

Plan: `docs/plans/catalogue-notes.md` (notes on catalogue places, activities and events — tone, text, closed
weekdays, how far ahead to book — added by members and approved by staff, shown on the catalogue pages and under
every trip item linked to them, web and PDF; warnings for closed days and book-by dates; hide per trip; events on
trip items; a tidy suggestion to move a trip's place-specific callouts to the catalogue). Decisions answered
2026-10-26. Phases N1–N5, one branch each, in order. Status: N1 (notes on catalogue pages) done on branch
`n1-catalogue-notes`; N2 (notes on the trip page and in the PDF, Not for this trip) done on branch `n2-notes-on-trips`;
N3 (closed-day and book-by warnings, Add as a to-do) done on branch `n3-note-warnings`; N4 (trip sections and activities link to events, whose notes — and their activity's and venue's — come through)
done on branch `n4-events-on-trips`; N5 (the tidy suggestion to move a trip's callouts to the catalogue) done on
branch `n5-tidy-to-catalogue`. Complete.

### Day-first planning

Plan: `docs/plans/day-first-planning.md` (the trip page becomes the one place to read and edit — items open in a side
panel, + Add takes one line, five kinds of item; option groups inside a day with votes, pick and split; an Ideas
shelf linked to bucket-list goals; cities found by search, kept in step automatically and laid out by a route
builder; trip-wide pages become read-only views and Edit trip becomes Settings). Decisions answered 2026-10-26.
Phases P1–P7, one branch each, in order. Status: P1 (city search box and new cities, `trip_cities.sync`, the route
builder and strip) done on branch `p1-cities`; P2 (the item panel, `trips:day_fragment`, `trips:item_panel`, the meal's
own page) done on branch `p2-item-panel`; P3 (+ Add, notes, converting phases / callouts / free text) done on branch
`p3-quick-add`; P4 ("choose one" groups, options and votes; converting choose-your-adventure sections and decision
to-dos) done on branch `p4-option-groups`; P5 (split: tracks per traveller on the page, in the calendar's "only mine"
and in the booklet) done on branch `p5-split`; P6 (the Ideas shelf, Add to a trip, goals as ideas, Save for someday) done
on branch `p6-ideas`; P7 (Settings, fitting days to new dates, the Bookings page, To do with Not booked yet, trip-wide
views opening items in the panel) done on branch `p7-settings`. Complete.

### Retire old section types

Plan: `docs/plans/retire-old-section-types.md` (phases, callouts, free text and choose-your-adventure sections are
converted on every trip — S1, `convert_day_first --all` — then removed from the model, importers, forms, templates,
Tidy and history restore — S2; logistics tables stay). Decided 2026-10-27. Status: S1 (`convert_day_first --all`, the
confirmation case as a note) done on branch `s1-convert-all`; S2 (types removed, trips 0051) done on branch
`retire-section-types` — merge only after S1 has run on production (0051 refuses to migrate while a
choose-your-adventure section is left). The decision-to-do conversion stays (page, command, banner).

### Typed choices

Plan: `docs/plans/typed-choices.md` (a "choose one" knows what it decides — stay / eat / do / travel — its options ask
only for that kind's fields, and Pick turns the winner into the real item; ideas and the map later). Decisions
2026-10-27. Phases T1–T3, one branch each, in order. Status: T1 (kinds and the options' fields, the kind's line on the
day and in the booklet) done on branch `t1-choice-kinds`; T2 (Pick makes the stay, meal, activity or journey) done on
branch `t2-pick-makes-item`; T3 (ideas fit choices by kind, the map's Choices layer, catalogue notes under options) done on
branch `t3-choices-ideas-map`. Complete.

### Country flags

Plan: `docs/plans/country-flags.md` (each country's flag, from flag-icons, as its picture; a monthly REST Countries
check that only reports). Decided 2026-10-27. Phases C1–C2, one branch each, in order. Status: C1 (flags as country
pictures, `country_flags`) done on branch `c1-country-flags`; C2 (`check_countries`) done on branch `c2-check-countries`.
Complete.

### Script emails

Plan: `docs/plans/script-emails.md` (every script and scheduled job reports to `DJANGO_ADMINS`: a job mailer, a
`notify_admins` command for shell scripts, `fail()` mails, a `run_job.sh` wrapper for cron lines, no `MAILTO`).
Rule set 2026-10-27. One phase, M1. Status: M1 done on branch `m1-script-emails`. Complete.

### Retire decision to-dos

Plan: `docs/plans/retire-decision-todos.md` (to-dos with options — the old way of choosing — stop being made; the ones
left convert into choices on their day, merging into a choice that already exists and staying as the booking to-do —
D1; then `TaskOption`, `BookingTask.kind`, the options page and the convert page are removed — D2). Decided 2026-10-28.
Phases D1–D2, one branch each, in order; merge D2 only after D1 has run on production. Status: D1 (no new decision
to-dos; converting merges into a matching choice and keeps the to-do as the booking to-do) done on branch
`d1-decisions-to-choices`; D2 (`TaskOption`, `BookingTask.kind`, the options, add-as and convert pages and
`convert_day_first` removed; trips 0054 / 0055; detail pin 38 → 37, day fragment 36 → 35) done on branch
`d2-remove-decision-todos` — merge only after D1's `convert_day_first --all --apply` has run on production (0054
refuses while an open to-do has options). Complete.

### Booking to-dos

Plan: `docs/plans/booking-todos.md` (a to-do covers several items — a round trip, a connection, a hotel and its
transfer — K1; then Reference's to-do and Not booked lists become one "To book" list that works like the days, with
"No booking needed" per item — K2). Decided 2026-10-28. Phases K1–K2, one branch each, in order. Status: K1
(`TaskLink`, trips 0056–0058; Covers on the to-do page with partners pre-ticked; Same booking as the way out; the
"Also attach" confirmation offer; detail pin 37 → 38, day fragment 35 → 36) done on branch `k1-task-links`; K2
(Reference's **To book**, `trips:to_book_fragment`, `item_no_booking`, `no_booking` on legs / stays / activities
(trips 0059), the To do page's No plan yet, Mark done in place; no query-count change) done on branch `k2-to-book`.
Complete.

### Budget estimates

Plan: `docs/plans/budget-estimates.md` (every leg, stay, activity, meal and choice option carries an estimate with a
basis — total, per person, per night, per room per night with rooms, per person per night — and a people count; the
Budget page shows planned → booked → paid by category and per person, with a daily food allowance; costs shown on the
day's rows and in choices; payments recorded against what they paid for). Decided 2026-10-28. Phases B1–B3, one branch
each, in order. Status: B1 (what a cost means) done on branch `b1-cost-basis`; B2 (the planned budget page, daily
food) done on branch `b2-planned-budget`; B3 (costs on the day's rows and in choices, payments for what they paid for)
done on branch `b3-costs-in-place`. Complete.

- **What a cost means** (B1; trips 0060, add-only): `cost_basis` (blank = the kind's default, `costs.DEFAULT`: a
  leg's `cost` and an activity's `est_cost` total, a stay's `nightly_rate` and a stay option's `est_cost` per night, a
  meal per person, other options total — so existing rows keep their meaning, no data migration) and `cost_people` on
  `TransportLeg`, `Lodging`, `TripActivity`, `Meal` and `Option`; `rooms` on `Lodging` / `Option`; `Meal.est_cost` +
  `currency`. `apps/trips/costs.py` (pure): `Basis`, `BASES_FOR` (kind → bases, default first; `stay_option` for a
  stay choice's options), `amount_of` (the one accessor over the old field names), `basis_of`, `people_for(item, day,
  trip)` (`cost_people`, else an activity's / split option's travellers, else `day.roster`, else the trip's; `(count,
  known)`), `nights_for`, `estimate(item, day, trip)` → `Cost` (total, `per_person` in cents with the remainder on the
  first share, and `line`: "€95 per room per night × 3 rooms × 4 nights = €1,140 · €190 each (6)"; unknown people →
  "people not set", unknown nights / rooms → "× ? nights"), `money` ("€1,140", "€15.50", "NOK 12"), `planned_items` / `day_of` (shared with `budget_plan`).
  Forms: `forms.CostFieldsMixin` (`setup_cost(kind, amount_field)`: Cost / Currency / Cost is (limited to the kind's
  bases) / People / Rooms (dropped where no room basis; cleared unless per room per night); `_form_fields.html`, the
  leg page's fieldsets and the choice page draw them together as `partials/_cost_fields.html` with an Alpine preview
  line, `window.sblCostPreview`) on the stay, leg (`LegEditForm`'s Details; the return trip copies basis and people,
  not the amount), activity, meal page (`MealPageForm`: + currency, people; the day's Meals formset: amount and basis
  only) and `OptionForm` (by kind). `group_edit` gives each option form the group object so rows cost no query.
  `options.make_item` carries basis, rooms and people onto what Pick makes (a meal from an option gets its basis written
  out). History: `changes.TRACKED` "cost" (`_cost`: "€95 per night → €95 per room per night × 3 rooms"; repeated
  parts dropped). Pins unchanged (38 / 36); the booklet unchanged.
- **The planned budget** (B2; trips 0061 adds `Trip.food_allowance` + `food_allowance_currency`, Settings → "Daily
  food", blank currency = home): the Budget page opens with **Plan** (`#plan`, `?in=` currency, the reader's by
  default), built by `budget_plan.plan(context, target, expenses)` (`apps/trips/budget_plan.py`, its own module: the
  Plan's rows, totals, allowance and currency conversion; `costs` stays what one item costs) from `_trip_page_context` (only what counts, each item's
  `confirmation_list`, the option groups — so the page's query count is fixed per page, not per item; pinned in
  `test_budget_plan`, with one of each kind present since Django skips an empty prefetch). Rows by category
  (`budget_plan.CATEGORIES`: Travel, Stays, Activities & tickets, Food, Other): a costed confirmation once over the counted
  items it covers ("GCH7JS · 3 journeys"; none counted → Other, e.g. insurance), each other counted leg / stay /
  activity with its estimate or "no plan" / "no booking needed" (meals only with an estimate), a chosen / split-taken
  option's own cost, an undecided group as a `range` outside the totals, and `allowance_row` ("€45 per person per day ×
  2 days × 2 = €180", `meals_included` days skipped, people per day from the roster). One `_Money` (one `Rates` load)
  converts everything; an amount with no rate is listed in `missing`, never guessed. Totals per category and overall:
  planned (booked else estimated), booked, paid (expenses through `EXPENSE_CATEGORY`), left to pay (≥ 0 per
  category); `people`: each traveller's share (rows' named people, remainder cents on the first by name) next to what
  they paid; a cost for a number of people goes to `unassigned`. Rows link `trip_detail?item=`; ⓘ shows the row's
  line; categories fold on a phone (Alpine). **Spent** (the expenses, settle-up, own rates) follows, unchanged; the
  old "Lodging on file" line is gone.
- **Costs where you plan** (B3; trips 0062): `costs.annotate(trip)` (end of `_trip_page_context`, no queries) gives each
  counted leg / stay / activity / meal `cost_note` — "€1,140 · booked" when a costed confirmation covers it ("€380 for
  4 · booked" over several), else "≈ €190 pp" / "≈ €1,140" from its estimate — shown quietly on `_leg_row`,
  `_stay_card`, `_activity_row` (replacing its "~85 EUR"), `_meal_row` and the day's Food ideas; not in the day's
  summary line or the booklet. Choices: `options._per_person` gives each option `per_person` (its `options._costs`
  total over `option._people`) and the group `cheapest` when ≥ 2 options are priced for the same people in one
  currency ("Cheapest per person: B", `data-cheapest`). **Paid against what it paid for**: `TripExpense.for_type` +
  `for_id` (`paid_for` GFK, `set_for(item)` — a leg, stay, activity, meal or confirmation of the same trip, else
  ValueError; `for_label`), the expense form's **For** (`forms.expense_for_choices`: Bookings, the days' items, Meals);
  the Plan's rows carry `keys` (the booking and its items) and `paid` (expenses whose For is one of them; the category
  totals still count every expense by category), and a booked row has **Record a payment** for editors
  (`?pay=confirmation-<pk>#add-cost` pre-fills description, amount, currency, category — `budget_plan._expense_category` —
  and For). Your data's trips gain `costs` (each expense, people by name, `for`).

### Booklet budget

Plan: `docs/plans/booklet-budget.md` (an optional budget in the PDF booklet: off by default, **PDF with budget** adds a
"to pay" line under items and one page of totals in the trip's home currency; no per-person table; the plain booklet
unchanged). Decided 2026-10-31. One phase, BB1. Status: BB1 done on branch `bb1-booklet-budget` (see Trips → PDF
booklet). Complete.

### Shift and reorder days

Plan: `docs/plans/shift-and-reorder-days.md` (move the whole trip by N days — days, journeys with their wall-clock
times, stays — with a preview, booking to-dos for booked items and one undoable history line, also offered from the
fit-the-days page after a start-date change — DR1; then a page to put days in a new order between fixed dates, their
contents and journeys following, stays only when their nights stay together — DR2). Decided 2026-11-02. Phases
DR1–DR2, one branch each, in order. Status: DR1 (move the whole trip, `apps/trips/reschedule.py`, `trips:trip_shift`)
done on branch `dr1-shift-trip`; DR2 (put days in a new order, `trips:trip_reorder`) done on branch `dr2-reorder-days`;
DR3 (fixes after first use: a day's date edit moves its journeys and one-night stays and can't take another day's
date, reorder offers to move the stays it leaves, the start-date offer always shows, "Change booking" to-dos know when
they're not needed, "To do:" wording on booked items) done on branch `dr3-day-move-fixes`; DR4 (add days at the start
or end without moving anything already planned, `trips:trip_extend`) done on branch `dr4-add-days`. Complete.

- **Move the whole trip** (DR1; no migration): `reschedule.shift_plan(trip, n)` (the preview, over the trip page's
  prefetch with `views._attach_confirmations` + `trip_notes.attach` but *not* `options.attach`, so undecided choices'
  items move too: days, journeys — new local time —, stays, due dates old → new; warnings: booked items, an activity /
  section linked to an event its new day falls outside, catalogue notes' closed weekdays newly hit, journeys on no
  day) and `reschedule.shift(trip, n, user, move_due=False, booking_todos=True, move_trip=True)`: one transaction
  under `changes.batch(…, item=trip, no_urgent=True)` — days first, then legs by **wall clock**
  (`reschedule.wall_clock_plus`: local time in its zone + n days → UTC, so a DST change between is right; a planned
  leg its date), stays, the trip's dates, due dates when ticked, then one "Change booking <number> to the new dates"
  to-do (High) per confirmation linked to anything, covering its TASKABLE items. Payments, `booked_on` and events
  never move. No per-leg "time change" notice; one "<trip> has moved" notice when a journey now leaves within
  `URGENT_DAYS`. The line ("Moved the trip 7 days earlier: Sep 17–29 → Sep 10–22", item_type `trip`) stores every
  old value and the made to-dos in `before["shift"…]`; `changes.batch` gained `item` / `state["before"]` /
  `state["line"]` / `no_urgent` for it, `latest_change_ids` a `"newest"` key and `can_undo` the rule (only while it is
  the trip's newest change); `reschedule.undo_shift` (via `trips:change_undo`) restores them and deletes the made
  to-dos unless edited or done since (`_task_print`). Pages: `trips:trip_shift` (`/trips/<pk>/shift/`, editors;
  Settings' **Move the whole trip…** under the dates): new start → Preview (GET) → Apply (POST); `?moved_from=` (the
  fit-the-days page's offer — `trip_settings` passes the old start when it changed — "Your days are still on Sep
  17–20. Move everything to start on Sep 10 instead?") moves the contents only (`move_trip=False`) and then returns
  to fit the days if the end moved by another amount. Tests `test_reschedule`.
- **Put days in a new order** (DR2; no migration): `reschedule.reorder_plan(trip, order, days)` (`order` = every day's
  pk once; refused — "fit the days first" — unless every day has its own date and the days fill the trip's dates;
  the n-th day gets the n-th date) and `reorder(trip, order, user, booking_todos=True)`: days' dates, their journeys by
  wall clock (`legs` on a moved day's date), a stay only when the days of all its nights moved together, still next
  to each other and in order (check-in = the first's new date, same length; otherwise left and listed in
  `kept_stays`: "… now covers Day 3 Füssen and Day 4 Munich: check it"), then `day_fit.renumber`; booking to-dos only
  for confirmations linked to something that moved. Warnings: booked, events, closed days (from the page's days),
  and new `tidy._day_slips` over `tidying.snapshot` with the new numbers ("Plan on Day 2 says “Day 3”"). One line
  "Reordered days: Sep 11 Füssen, …" (`before["reorder"]`, days as `[date, number]`); `reschedule.undo_move` (was
  `undo_shift`, kept as an alias) undoes either kind and renumbers; `reschedule.is_move` / `changes.can_undo` know
  both. Page `trips:trip_reorder` (`/trips/<pk>/reorder/`, editors; linked as **Reorder** beside Expand all on the
  trip page — editors, 2+ days, no query —, **Reorder days** in Settings' Days, **Move this day…** on the day page
  outside the panel, `?day=` highlights it): rows are `partials/_day_line.html` (the day `<summary>`'s lines, shared
  with `_day.html`; `plain=True` drops the links) from `_trip_page_context`, so a fixed query count
  (`test_reorder.PageTests`); the date column stays (`data-slots`), ↑ / ↓ and HTML5 drag in a small inline script,
  `<noscript>` Position boxes (`pos_<pk>`, win when sent; else the rows' hidden `order`); Preview (POST) → Apply
  (disabled once a row moves after the preview). Tests `test_reorder`.
- **Fixes after first use** (DR3; no migration): **a day's date** — `DayForm` has no `day_number` (days are numbered
  by date, `day_fit.renumber`, after `day_create` and any date change) and refuses a date another day has ("Sep 18 is
  Day 9 Butzbach. To swap days, use Reorder days.", `form.date_problem` "clash" → a Reorder days link) or one outside
  the trip's dates ("outside" → Settings / Move the whole trip), via `reschedule.move_day_check(trip, date,
  exclude_pk)`; `day_edit` saves the other fields on the old date, then `reschedule.move_day(day, new, user)`: the day,
  its journeys by wall clock and stays whose nights' days all moved together (a one-night stay), then renumber, one
  line ("Moved Day 2 Munich from Sep 11 to Sep 16", `before["reorder"]`'s shape, so `undo_move`), booking to-dos for
  bookings linked to what moved, and longer stays touching the day returned as `kept` (a warning message each).
  `reorder_plan` and `move_day` share `reschedule._moves(trip, days, new)` (legs, stays, kept, booked) and
  `_apply_moves`. **Stays left behind** carry a `suggestion` (`_stay_suggestion`: their nights' days still next to
  each other in any order → from the first, same length; else most nights one city's days, together now → that run;
  else none): the reorder preview shows it ticked (`move_stays`), `reorder(…, move_stays=[pk])` applies it in the
  same line (its bookings get to-dos too). **Start-date offer**: `trip_days_fit` offers the move whenever `moved_from`
  differs and the days don't start on the new start; Settings adds `&start_only=1` when the end didn't change, and
  the page asks "Move the whole trip (keeps 17 days, ends Sep 26) or keep the end at Oct 3 (adds 7 empty days)?" —
  the first is `trip_shift?moved_from=…&keep_length=1` (`shift(…, move_trip=False, new_end=…)`; `before["restore_trip"]`
  makes undo put the end back). **Booked dates**: `_booking_todos(…, booked_for=_booked_print(trip))` writes a hidden
  `BookingTask.BOOKED_FOR` line ("Booked for: leg-12 2027-09-18; stay-15 2027-09-18/2027-09-20"; `task.booked_for()`,
  hidden by `visible_notes`); `booking_tasks.attach` sets `task.back_on_booked_dates` when every covered item is on
  them again → "Back on its booked dates: nothing to change" and **Close this to-do** (Mark done) in To book and on
  the To do page; offered, never automatic. Item rows' "Still to book:" reads **"To do:"** when the item has a
  confirmation (not in the booklet). Tests `test_day_move`.
- **Add days at the start or end** (DR4; no migration): `reschedule.extend_plan(trip, n, at)` / `extend(trip, n, at,
  user)` (`at` = "start" / "end") grow only `Trip.start_date` or `Trip.end_date` and make empty `Day` rows for the
  new dates (never doubling a date that already has a day), then `day_fit.renumber` — every existing day, journey,
  stay, booking and day's contents stays on its date (adding at the start shifts the day numbers). One history line
  ("Added 2 days at the start: Sep 15–16", `before["extend"]` + made day pks); `is_move` / `changes.can_undo` accept
  it and `undo_move` deletes the made days (refusing when one has meals, sections, activities or choices, or a
  journey / stay is now on an added date), restores the dates and renumbers. No booking to-dos (nothing booked
  moved). Page `trips:trip_extend` (`/trips/<pk>/extend/`, editors; linked from Settings under the dates and offered
  on the fit-the-days page): number (1–60) + start/end → Preview (GET) → Add the days (POST, back to Settings'
  days). Tests `test_extend`.

### Blank currencies

Plan: `docs/plans/blank-currencies.md` (a cost with no stored currency takes the local currency of its place, never the
reader's: one resolver used by the day's cost notes, the Budget page, choices and the booklet; edit forms start such
items on it; `fill_currencies` fills the stored blanks once). Found 2026-11-02. One phase, CU1. Status: CU1 done on branch
`cu1-blank-currencies` (no migration). Complete — run `manage.py fill_currencies` (dry run, then `--apply`) on production
after the deploy.

- **A cost always has a currency** (CU1): `currencies.currency_of(item, trip, day=None)` = the stored code, else
  `place_currency` — a trip activity's catalogue place's `entry_fee_currency`, then its place's city
  (`place_cities`: a leg's origin, a stay's city, the catalogue place / event venue / activity of an activity, meal,
  section or option, an option's city), then its day's city, else `default_for(trip)`; a confirmation's = the places of
  what it covers when they agree, else `default_for`. Never the reader's. Used by `costs.estimate` (so the day's
  `cost_note`, the Plan's rows and `to_pay`), `costs.note_for` / the Plan / `to_pay` for confirmations, `options._costs`,
  `Option.kind_line` (`Option.cost_currency`; `options.attach` sets `option._trip`) and `options.make_item`;
  `budget_plan._Money` keeps `or self.target` only for expenses. No queries: the trip page's prefetch (and
  `options.load`) brings each city's country with it (`days` / `cities` / `lodging` / `transport` / catalogue places
  `…__city__country`), and `currencies._cache` reads loaded countries before querying (one query otherwise). Forms:
  `currencies.setup` starts an existing item with no stored currency on `currency_of` (an option row on its page's city
  ids). `manage.py fill_currencies [--trip <pk>] [--apply]` (`currencies.blanks` / `fill`): lists every leg, stay,
  activity, meal, option and confirmation with an amount and no currency ("Neuschwanstein Castle (Day 15): EUR, from
  Schwangau"); `--apply` stores them (`update`, nothing else touched) under one history line per trip ("Filled in 6
  missing currencies"); items with no amount stay blank. **Entry fee offer**: an activity linked to a place with
  `entry_fee` and no `est_cost` shows "Use Hohenschwangau Castle's entry fee: €21 per person" on its page
  (`currencies.fee_offer`) → `trips:activity_use_fee` (POST, editors: estimate, currency, per person); never automatic.
  Found on the way: `TripActivityForm` never called `setup_cost`, so the activity page hid Currency / Cost is / People
  and saving it stored a blank currency — now it does. Tests `test_blank_currencies`.

### UX consistency

Plan: `docs/plans/ux-consistency.md` (one look across the site: one warm palette and contrast fixes — V1; shared page header, breadcrumbs, filter bar, badges and wording — V2; the trip tab bar — V3; place pages on `_detail_header` — V4; navigation and dashboard — V5). Decided 2026-11-19. Phases V1–V5, one branch each, in order. Status: V1 (tokens: trips' zinc remapped to warm, `warm-500` darkened, sidebar labels and white-text buttons fixed, dead CSS / config files deleted) done on branch `v1-tokens`; V2 (page header, one breadcrumb, filter bar, empty states, sentence case, badges) done on branch `v2-shared-partials`. V3 (the trip tab bar, outline Settings, icon menus, the Ready to go warning links To do) done on branch `v3-trip-tabs`. V4 (country / region / city / place pages on `_detail_header`, its `actions_template` strip with `locations/partials/_header_actions.html`: the Statistics card's counts as one line, Add to bucket list (primary) and Add to a trip for cities and places; no Approved badge; no inline styles) done on branch `v4-place-headers`. V5 (sidebar rail, no duplicate header links, Home with Next trip / Bucket list / Needs you) done on branch `v5-nav-dashboard`. Complete.

### Short forms

Plan: `docs/plans/short-forms.md` (trip-item forms show what's needed up front, the rest under a closed **More
details** that lists what's filled; later maybe the event, catalogue activity, goal and place forms). Decided
2026-11-10. Phase F1 on branch `f1-short-item-forms`. Status: F1 done (see Trips → Short item forms).

### Notification clean-up

Plan: `docs/plans/notification-cleanup.md` (remove the never-built parts of `notifications`: the
`NotificationDigest`, `NotificationTemplate` and `PushDevice` models and the push / SMS / quiet-hours /
frequency / open-tracking / template fields; in-app and email stay). Decided 2026-11-03. One phase, NC1, on
branch `nc1-notification-cleanup`; step 0 counts the rows on dev first and stops if anything holds data.
Status: NC1 done on branch `nc1-notification-cleanup` (notifications 0006; step 0: the three tables empty, no
notification or preference row using a removed field; the seed's `is_system` / `default_push` on 8 types dropped
with James's OK). Also fixed the Notification admin list's channel badges (`format_html` with no arguments, a 500
under Django 6). Complete.

### Tags

Plan: `docs/plans/tags.md` (one set of tags, on activities: `EventTag` removed, events show and filter by their
activity's tags; `?tag=` on the activity list, the event list and search; `usage_count` dropped for a counted
column in the admin; a CSV `tags` column). Decided 2026-11-03. One phase, TG1, on branch `tg1-tags`; step 0 stops
if any event has tags (none did: 0 event tags, 0 activity tags, 131 public activities). Status: TG1 done on branch `tg1-tags` (events and activities migrations; the Tag selects show only once a tag is in use). Complete.


### Login history

Plan: `docs/plans/done/login-history.md` (every sign-in and failed attempt on a real account, kept 90 days; members
see theirs in Settings, staff on the account page; privacy updated). Decided 2026-12-07. One phase on branch
`login-history`. Status: done 2026-12-07.

### Visitor shortlist

Plan: `docs/plans/done/visitor-shortlist.md` (signed-out visitors keep a temporary list and get it on their account; public
sign-up). Agreed 2026-12-29. Status: done 2026-12-29 (both phases; sign-up open on production).

### Travel agent

Plan: `docs/plans/travel-agent.md` (an independent agent: a public page, requests and messages, then a bookings-only
role in trips). Agreed 2026-12-29. TA1 (the page) done 2026-12-29; TA1b (states served, monthly limit) done 2026-12-29; TA2 (requests, messages, alerts, retention, pilot list) done 2026-12-29; TA3 (the agent in the trip) on branch
`ta3-agent-in-trip`, waiting for review. The agent stays switched off until the plan's blockers are settled.

### Homepage upgrade

Plan: `docs/plans/homepage-upgrade.md` (a new signed-out home page: drawn example day, a list visitors can tick).
Status: approved 2026-12-30; H1 shipped 2026-12-30; H2 built on `homepage-list`, waiting for review.
