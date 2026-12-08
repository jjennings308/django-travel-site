# Login history

Status: done 2026-12-07 (branch `login-history`, one phase).

## Spec

Every successful sign-in, and every failed attempt on a real account, is recorded as an `accounts.LoginEvent`
(time, succeeded, reason `wrong_password` / `inactive`, IP address from nginx's `X-Real-IP` through
`core.ratelimit.client_ip`, user agent cut to 300 characters; table `login_events`, accounts 0021). Recording is
`accounts.services.record_login`, fed by Django's `user_logged_in` / `user_login_failed` signals (connected in
`AccountsConfig.ready()`) and it never stops a sign-in. A failed attempt is stored only when the typed name matches one
account (username or email, any case, as `EmailOrUsernameBackend` looks it up); the typed name and the password are
never stored. Records are kept 90 days (`LOGIN_HISTORY_DAYS`): `manage.py prune_login_history [--dry-run]`, nightly on
production (`scripts/README.md`). Deleting an account deletes its records (CASCADE).

- **Members:** Settings → **Recent sign-ins**: the last 10 (when, what, device — `accounts.devices.describe`, e.g.
  "Firefox on Windows" — IP), with Change your password.
- **Staff:** the account's staff page → **Sign-ins**: the last 25 and the failed count of the past 24 hours. The admin
  has a read-only, superuser-only list.
- **Your data** export: `login_history.json`.
- **Privacy:** section 1 and section 7 say so; `PRIVACY_VERSION` 2026-12-07, so members accept the new version once.

## Design log

- 2026-12-07 — Login history with member and staff views, 90 days, privacy updated and version bumped — James —
  current.
- 2026-12-07 — ~~Staff view only~~ — James — not chosen: members spotting a sign-in that wasn't them is the point.
- 2026-12-07 — ~~Store failed attempts for unknown names~~ — not chosen: the typed text can be a mistyped password.
