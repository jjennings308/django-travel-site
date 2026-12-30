# Decisions

Who decided what, and when. Newest first. Decisions made before 2026-12-05 are recorded where they apply, with
their dates, in `docs/architecture/README.md` and the plans in `docs/plans/`.

## 2026-12-29 — Public sign-up and a list for visitors (James)

- Signed-out visitors keep a temporary list of catalogue items (25 at most, 14 days, that browser only) and get it on
  their account. Sign-up is open to the public on production (`SIGNUP_MODE=open`; `invite` undoes it).
- Someone who signs themselves up is never linked to an existing traveller by name: that would hand a stranger the
  passport and traveller numbers on it.
- Accounts never verified are deleted after 30 days. Plan: `docs/plans/done/visitor-shortlist.md`.

## 2026-12-06 — Shared standard v3 (James)

- `AGENTS.md` moves to web-standards v3: one plan per feature with a status line, design log and Next task; shipped
  plans go to `docs/plans/done/`.

## 2026-12-12 — Who built and owns the site (James)

- TAZ Holdings owns ShareBucketList and TAZ Computer; TAZ Computer built ShareBucketList. The home page's JSON-LD says
  so (`creator` = TAZ Computer, `parentOrganization` = TAZ Holdings, `apps/pages/seo.py`) and the footer links
  tazcomputer.com.

## 2026-12-07 — Login history (James)

- Every sign-in, and every failed attempt on a real account, is recorded with time, IP address and browser/device,
  kept 90 days (pruned nightly), shown to the member in Settings and to staff on the account page. Unknown names and
  passwords are never stored. The privacy policy says so and `PRIVACY_VERSION` was bumped (members accept it once).
  Plan: `docs/plans/done/login-history.md`.

## 2026-12-06 — Changing your email (James)

- Members change their own email in Settings → **Change email** (new address + password). Nothing changes until they
  open the link sent to the new address (3 days, signed, works once); the old address then gets a notice with the new
  one masked. Staff still change it in the admin for someone who can't get in at all.

## 2026-12-06 — S8 (James)

- Staff are the `Staff` group (carrying `can_access_staff_dashboard`); every staff page checks it, and nobody gets
  the permission directly. Existing staff (direct holders and active `is_staff` users) moved in by accounts 0020.
- No read-only staff tier for now (deviation).
- The remaining file fields stay where they are (deviation): layers forbid `accounts` and `rewards` pointing at
  `media_app`, and private files stay in private storage.
- Staff page help lives in sections of the `running-the-site` guide.

## 2026-12-06 — S7 (James)

- `deploy.sh` brought up to the shared standard: lock, refuses a dirty checkout, `pip install` only when
  `requirements.txt` changed, health check on Gunicorn's socket and through nginx, `logs/deploy.log`, rollback
  commands on failure. Staging deploys always run every step (`--force`).

## 2026-12-05 — S5 (James)

- Catalogue items can't be deleted while members' goals or reviews (or, for a city, events) use them: PROTECT.
- Upload limits: 20 MB profile pictures; role-request documents PDF or photo, 10 MB.

## 2026-12-05 — S4 (James)

- Members' category colours and staff-set approval-queue colours stay hex values applied inline: they are data,
  not design (recorded as a deviation).
- Browser `confirm()` replaced by `partials/_confirm_button.html`; the unused `rewards.js` deleted.

## 2026-12-05 — Shared standard v2 (James)

- This project follows the shared web standard (`AGENTS.md`, master copy in `jjennings308/web-standards`).
  Project facts, project-only rules, deviations and known gaps are in `AGENTS.project.md`. `CLAUDE.md` only
  imports the two files, so any coding agent gets the same rules.
- Feature notes moved from `CLAUDE.md` to `docs/architecture/README.md`; plan status to `docs/plans/STATUS.md`.
- Deviations kept: `TIME_ZONE = "UTC"` with per-user zones; CDN files pinned with SRI (not vendored); dev email
  sends real SMTP to the dev mailbox.
- Trips component layer: option C — first redefine the `.trips-ui` classes on top of the shared `sbl-*`
  classes (CSS only), later rename the trips templates and remove the layer. New trips templates use `sbl-*`.
- To change to the standard: `manage.py` defaults to production settings (`.envrc` on dev machines); ruff config
  moves to `pyproject.toml`. The full list is in `docs/plans/standards-alignment.md`.
