# Plan: a temporary list for visitors, and public sign-up

Status: in progress (phase VS2)

Read with `AGENTS.md`, `AGENTS.project.md` and `docs/architecture/README.md`. The travel agent is a separate feature with
its own plan, `docs/plans/travel-agent.md`; it needs VS1 and VS2 live first.

## Why

Visitors can already browse the approved catalogue, but the "Add to bucket list" button is hidden from them. Let them
try the main idea of the site before creating an account: pick things, see a list, and keep it by signing up. Sign-up is
invite-only today (`SIGNUP_MODE`), so without VS2 the temporary list would lead most visitors to "Sign-up is by invitation".

## Decisions (James, 2026-12-29)

1. **A visitor can add and remove approved catalogue items, and nothing else:** activities, cities, places and events.
   No notes, dates, custom goals, photos, categories, trips or submissions without an account.
2. **At most 25 items.**
3. **Kept for 14 days from the last change, in that browser only.** After that it's gone, with no reminder.
4. **It becomes permanent when the sign-up form is submitted**, not at first login, so opening the verification email on
   another device doesn't lose it.
5. **An existing member who logs in gets the list merged**, skipping what they already have, with a message saying what
   was added.
6. **Sign-up opens to the public** in VS2, before the travel agent launches.
7. An item that stops being visible (deleted, unapproved, made private) drops off the temporary list.
8. Expired sessions are cleared by a daily job.

## Settled while writing (confirmed by James 2026-12-29)

- **Name on screen:** "Your list". "Shortlist" is the code name only.
- **The session copy stays until login.** Sign-up copies the list to the new account but doesn't empty the browser's
  copy, so an abandoned sign-up loses nothing. The merge at login skips duplicates, then empties it.
- **After adding, a visitor stays on the page they were on** (members go to the goal's edit page, as today).
- **At the cap,** adding is refused with "Your list is full (25). Create an account to keep adding."

## Design

### The Shortlist module (`bucketlists`)

One module owns everything about the temporary list. Views and templates never touch the session key.

What callers can do: list the items, count them, add one, remove one, ask when it expires, and hand it all to a member.

What it hides:

- that it lives in the session, and the format it's stored in (kind and id only, never a copy of the item);
- the cap, the expiry and the 14-day restart on change;
- the visibility check. Reuse the rule in `bucketlists.views._target_for`; don't write a second one;
- turning entries into `BucketListItem`s. Reuse `_find_or_start`, so an event still dates its activity's existing goal.
  Move both helpers out of the views into a service that the views and this module share.

There is one place to store the list, so don't add a storage interface or a database model.

**Expiry:** Django's default session age is 14 days, restarted when the session changes, and no setting overrides it
today. Rely on that, and keep the time of the last change in the list so the page can show a date and refuse a stale
list. Don't change the age of members' sessions.

### Handing the list to an account

`accounts` is below `bucketlists` and must not import it.

- **Sign-up:** `accounts.register` sends a new signal, with the request and the user, after the new account is saved.
  `bucketlists` listens and claims the list. The account is still inactive at this point; that's expected.
- **Login:** `bucketlists` listens to Django's `user_logged_in`.
- **Claiming never blocks sign-up or login.** On an error, log it, keep the session copy and carry on.
- An account a staff member creates for someone else must not claim the staff member's list.

### Pages

- `partials/_bucket_add_button.html` shows for visitors too: **Add to your list**, or **On your list** when it's there.
- A "Your list" page: the items, a remove button each, and the notice "Saved in this browser until Jan 12. Create an
  account to keep it." with sign-up and log-in links that come back to the bucket list.
- The header shows a visitor's count when it's above zero.
- An empty list says what it's for and links to the catalogue.
- Adding and removing are POSTs with CSRF, rate-limited with `apps.core.ratelimit`.

## Phases

One branch and PR per phase.

### VS1: the temporary list

The Shortlist module, the pages, claiming at sign-up and login, and a daily `clearsessions` through `scripts/run_job.sh`
(none is scheduled in the repo today).

**Done when tests show:**

- a visitor can add and remove each of the four kinds, and can't add a private, pending or missing item (404);
- item 26 is refused; adding the same item twice keeps one;
- the list expires 14 days after the last change, and a change restarts the clock;
- sign-up in one browser and verification in another still ends with the goals on the account;
- login merges, skips duplicates, reports what was added, and empties the temporary list;
- an event of an activity already on the member's list dates that goal instead of adding a second one;
- an error while claiming doesn't stop sign-up or login;
- every other `bucketlists` page still sends a visitor to login;
- `scripts/check_layers.py` is clean.

**Also:** the privacy page (the `sessionid` cookie now also holds a visitor's list for up to 14 days, and expired copies
are cleared daily), `PRIVACY_VERSION`, a help guide, and `docs/architecture/README.md`.

### VS2: public sign-up

Mostly checks, then a settings change. `SIGNUP_MODE=open` already works in code.

Before switching:

- sign-up, resend-verification and password-reset are rate-limited, and the honeypot works;
- a new account's catalogue submissions wait for approval, and reviews (public straight away) can be reported or removed;
- accounts that never verify are cleaned up, or it's a recorded decision to keep them. They now carry goals;
- all `LEGAL_*` values are set in production;
- staff see a count of new accounts on `/staff/`;
- text that says the site is invitation-only is changed, in pages and help.

**To undo:** set `SIGNUP_MODE=invite`. Existing accounts keep working.

## How we'll know it worked

Look 90 days after launch: lists started, lists that became accounts, and accounts that never verified. Umami uses no
cookies, so count events, not people. Never send what's on a list to analytics.

## Not changing

- What members can do, and how their goals work.
- Trips stay account-only.

## Next task

VS2 is built on `visitor-shortlist-vs2` and waits for review, staging and merge. Then James, on production: add the
`prune_unverified_accounts` cron line from `scripts/README.md`, set `SIGNUP_MODE=open` in `.env` and restart. The
legal pages showed no unfilled values on 2026-12-29. After that the plan is done.

## Design log

- 2026-12-29 (James): catalogue picks only, 25 items, 14 days, claimed at sign-up, public sign-up.
- 2026-12-29 (Claude): session storage rather than a table, because nothing needs to read the list from outside the
  visitor's own browser.
- 2026-12-29 (James): confirmed the four points under "Settled while writing".
- 2026-12-29 (James): accounts never verified are deleted after 30 days.
- 2026-12-29 (James): a self sign-up is never linked to a traveller by name (it would hand a stranger that person's
  passport and programs). Accounts staff create still link.
- 2026-12-29 (Claude): resend-verification is limited and answers the same for any address.
