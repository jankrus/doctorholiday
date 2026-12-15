# Invitations, time-based admin access and the rest of #55: design

Issue: #55 (with #77). Branch `feat/55-invitations-tbac`, stacked on `feat/21-totp-mfa` (PR #207).

## Intent

The permission concept (#3, `docs/architecture/roles-and-permissions.md`) has rules that no other
ticket builds. Without them no `STAFF` or `DOCTOR` account can be created outside the seed data, and
an `ADMIN` cannot list or cancel appointments at all, because A10 and A12 already demand a grant that
nothing can create. This change makes every row of the permission matrix work as specified. It is
graded under *Berechtigungskonzept* and STRIDE *Elevation of privilege*, so how it is enforced and
tested matters more than features.

## What is already done elsewhere

| Part of #55 | Where | What is left here |
| --- | --- | --- |
| MFA for `STAFF` and `DOCTOR` | PR #207 (#21): practice roles without MFA log in to `MFA_ENROLLMENT_REQUIRED`, and only enrol, verify, logout and `/auth/me` work there | A test that says exactly what the acceptance criterion says, if #207's tests do not already |
| Admin self-demotion | #200 (#18, merged): `lock_active_admins`, `test_concurrent_mutual_demotions_leave_exactly_one_admin` | Tick the criterion off |
| Separate identities | #200: `ROLE_CHANGE_NOT_ALLOWED` for `PATIENT`, `PracticeRole` has no `PATIENT` | Accepting an invitation for an e-mail that has an account returns `409` (below) |
| Contract, tables, audit actions, error codes, the grant check on A10/A12 | main | Endpoints and logic |

## Goals

1. `POST /api/v1/users/invitations` (A16) and `POST /api/v1/auth/invitations/accept` (A02).
2. `POST /api/v1/admin/appointment-access` (A19), `appointmentAccessUntil` in `GET /auth/me`, and the
   `APPOINTMENT_ACCESS_EXPIRED` audit event.
3. The rate limit of invitation acceptance (#77).
4. Every acceptance criterion of #55 and #77 has a test; the three new operations are in the
   role × endpoint matrix (`tests/db/test_permissions.py`).
5. Contract and docs match the code.

## Non-goals

- Listing, revoking or resending invitations by the admin (no endpoint in the contract).
- Ending a grant early, or listing grants.
- A periodic job for grant expiry.
- The frontend (#179, PR #222, already built against the contract).
- Denial auditing in a separate transaction (#100, PR #215).

## Anti-goals

- A token that appears in a URL, a log line, an audit event or the database in clear.
- Any way for a request to choose the role of the new account.
- An answer to acceptance that tells an unknown token from an expired, used, replaced or orphaned one.
- A concurrency case that ends in `500` (deadlock) instead of the business error (#74).

## Decisions made with Noah (2026-12-15)

| Question | Decision |
| --- | --- |
| How to handle the MFA part | Stack on #207; the PR targets `feat/21-totp-mfa` and closes #55 once both are merged. main was merged into `feat/21-totp-mfa` first (README conflict resolved, 905 tests passed). |
| When the expiry event is written | Lazily by requests, no job |
| Rate limit #77 | In this PR; it closes #77 too |
| A second invitation to an e-mail with an open one | Replaces it: the old token stops working |
| How "replace" is built | Approach A below |
| Invitation whose inviting admin is no longer an active admin | Void: acceptance fails like an invalid token |

## Approaches for "a new invitation replaces the open one"

- **A. Column `invitations.revoked_at` and a unique index on the open invitation per e-mail
  (chosen).** Creating an invitation sets `revoked_at` on all older unaccepted ones for the e-mail,
  then inserts the new one. A partial unique index allows one row per e-mail with
  `accepted_at IS NULL AND revoked_at IS NULL`, so two concurrent invitations for one e-mail cannot
  both stay open: the second insert fails and returns `409 CONFLICT`. The table records which
  invitations were replaced. Costs migration V008.
- **B. The same column, but the inserts are serialised by an advisory lock on the e-mail.** Works,
  but advisory locks are used nowhere else, and the database itself guards nothing.
- **C. No migration: an invitation counts only if it is the newest for its e-mail.** Cheapest and
  safe under concurrency, but replaced invitations still look open in the table.

## Design

### Migration V008 (`backend/migrations/V008__invitation_revocation.sql`)

- `ALTER TABLE invitations ADD COLUMN revoked_at timestamptz`.
- `CHECK (revoked_at IS NULL OR accepted_at IS NULL)`: an invitation is either accepted or
  replaced, never both.
- `CREATE UNIQUE INDEX invitations_one_open_per_email ON invitations (email) WHERE accepted_at IS
  NULL AND revoked_at IS NULL`. Expired invitations that were never replaced stay "open" for the
  index. That is harmless, because a new invitation first marks every unaccepted one of the e-mail as
  revoked, including expired ones.
- The app role already has `UPDATE` on `invitations` (V004); nothing is deleted.
- `models.Invitation` gets `revoked_at`; `tests/db/test_schema.py` checks the mirror.

### Create an invitation (A16)

`POST /api/v1/users/invitations`, `ADMIN`, `ACTIVE`, body `InvitationCreateRequest`
(`email`, `role` as `PracticeRole`, `displayName`).

1. Re-check the caller under the admin lock like the other changes of #200 (`_lock_admins`), so an
   admin demoted while the request waited cannot invite anyone.
2. An account with this e-mail exists (active, deactivated, any role): `409 CONFLICT` (BR-14),
   returned not raised, audited as `INVITATION_CREATED` `FAILURE` with `reason: EMAIL_TAKEN`.
3. Mark every unaccepted, unrevoked invitation of the e-mail as revoked (`revoked_at = now()`).
4. Insert the new invitation with token hash, role, display name, `invited_by_id`,
   `expires_at = now() + 72 hours` (database clock; the CHECK demands exactly that). If the index
   rejects it (a concurrent invitation for the same e-mail), answer `409 CONFLICT` with `reason:
   OPEN_INVITATION_RACE`.
5. `201` with `InvitationCreated` (`id`, `email`, `role`, `token`, `expiresAt`) and
   `Cache-Control: no-store`. The token is `auth.sessions.new_token()` (32 random bytes,
   base64url, 43 characters); only `hash_token()` (SHA-256) is stored.
6. Audit `INVITATION_CREATED` `SUCCESS`: actor the admin, target `invitation:<id>`, details `role`
   and `replaced` (the number of invitations revoked). Never the token or the e-mail.

### Accept an invitation (A02)

`POST /api/v1/auth/invitations/accept`, only without a session (`reject_session`, `403` otherwise),
body `InvitationAcceptRequest` (`token`, `password`; any other field, e.g. `role`, is `422` through
`extra="forbid"`).

1. **Rate limit (#77):** scope `INVITATION_ACCEPTANCE_IP`, key `ip_key(client_ip)`. While locked:
   `429 RATE_LIMITED` with `Retry-After` before the token is looked up or a password hashed,
   audited as `INVITATION_ACCEPTED` `FAILURE` with `reason: RATE_LIMITED`. Every `400
   INVALID_INVITATION` counts; `409` and `422` do not (both need a valid token), and a success does
   not reset the counter (it is per IP, like the login IP counter). Settings, validated like the
   others: `INVITATION_MAX_FAILURES_PER_IP` (default 10, 1-1000), `INVITATION_FAILURE_WINDOW_MINUTES`
   (15, 1-1440), `INVITATION_LOCKOUT_MINUTES` (15, 1-1440).
2. Look up the invitation by token hash and lock it (`FOR UPDATE`), so two concurrent accepts of
   one token cannot both succeed.
3. It is invalid if it is unknown, accepted, revoked, expired (database clock), or its inviter is no
   longer an active, not deleted `ADMIN`. The inviter's row is read `FOR SHARE`, so a concurrent
   demotion or deactivation of the inviter (which takes `FOR NO KEY UPDATE`) either finishes first
   and is seen, or waits until this acceptance has committed. Lock order: inviter, then invitation
   (amended during implementation: the spec's first order, invitation then inviter, deadlocked
   against creating an invitation, which locks the admins and then the e-mail's invitations; see
   `test_accepting_while_the_email_is_invited_again_never_deadlocks`). Demoting or deactivating
   an admin revokes their open invitations after the admin locks, the same order (amended after
   the final review, so a reinstated admin's invitations stay void). Every case gives the same `400 INVALID_INVITATION` body
   and is audited as `INVITATION_ACCEPTED` `FAILURE` with target `invitation:<id>` if known and
   `reason` one of `UNKNOWN`, `USED`, `REVOKED`, `EXPIRED`, `INVITER_INACTIVE`.
4. `is_common_password(password, email=invitation.email)`: `422 PASSWORD_TOO_COMMON`, like
   registration.
5. Hash the password, create the user with e-mail, role and display name **from the invitation**,
   set `accepted_at` and `user_id`. If the e-mail got an account in the meantime
   (`EmailAlreadyRegisteredError`), answer `409 CONFLICT` and leave the invitation unused
   (savepoint), audited with `reason: EMAIL_TAKEN`. Patient and staff identities stay separate.
6. `201` without a body; no session is created. Audit `INVITATION_ACCEPTED` `SUCCESS`: actor and
   target the new user, details `invitationId` and `role`.
7. The new account has no MFA, so its first login lands in `MFA_ENROLLMENT_REQUIRED` (#207).

Refusals that must keep their audit event are returned, not raised, as elsewhere.

### Grant access to appointment data (A19)

`POST /api/v1/admin/appointment-access`, `ADMIN`, `ACTIVE`, body `AppointmentAccessRequest`
(`purpose`: `SUPPORT_REQUEST`, `INCIDENT_RESPONSE`, `DATA_SUBJECT_REQUEST`, `AUDIT`).

1. Lock the caller's `users` row (`FOR NO KEY UPDATE`, like `get_active_doctor(lock=True)`) and
   re-check under the lock that the caller is still an active `ADMIN` (else `403`, like #200). Two
   concurrent grants of one admin then run one after the other and the second gets the business
   error instead of a deadlock on `admin_access_grants_no_overlap` (#74).
2. Log expired grants (below).
3. An active grant exists: `409 ACCESS_GRANT_ACTIVE`, returned, audited as
   `APPOINTMENT_ACCESS_GRANTED` `FAILURE` with `reason: ACCESS_GRANT_ACTIVE`. If the exclusion
   constraint still fires, it maps to the same answer.
4. Insert with `created_at = now()`, `expires_at = now() + 30 minutes`. `201` with
   `AppointmentAccessGrant` (`id`, `purpose`, `createdAt`, `expiresAt`).
5. Audit `APPOINTMENT_ACCESS_GRANTED` `SUCCESS`: actor the admin, target
   `admin_access_grant:<id>`, details `purpose`.

The check on A10/A12 (`require_grant`, on every request, database clock) is unchanged.

### Expiry event (BR-17)

`access_grants.log_expired(db)` selects grants with `expires_at <= now()` and `expiry_logged_at IS
NULL` (partial index `admin_access_grants_expiry_unlogged_idx`), `FOR UPDATE SKIP LOCKED`, at most
100 per call. For each, it writes `APPOINTMENT_ACCESS_EXPIRED` `SUCCESS` (actor the admin, target the
grant, no IP, details `expiresAt`) and sets `expiry_logged_at = now()`. `SKIP LOCKED` and the column
make sure each event is written exactly once, also with several pods.

It runs in requests that commit: `GET /auth/me` (every role, every state; the frontend calls it on
every page load), A19, and A10/A12 before the grant check (for every role). On a refused request the event is
rolled back with it and written by the next one. The event's own timestamp is when it was written;
`details.expiresAt` says when the grant really ended. If no one calls these endpoints, the event
waits; that is the accepted price of having no job.

### `/auth/me`

`appointmentAccessUntil` (the active grant's `expiresAt`) for `ADMIN` in `ACTIVE` while a grant is
active; absent otherwise, as the contract says.

### Tests (all against the migrated database)

- Invitations: the token works once; fails after 72 hours (rows shifted into the past, the usual way
  to fix the clock here); the account has the invited role, e-mail and display name; `role` in the
  body is `422`; unknown, used, revoked, expired and orphaned tokens give identical bodies; a new
  invitation revokes the old token; e-mail taken at creation and at acceptance gives `409` and
  leaves the invitation unused; concurrent invitations to one e-mail leave exactly one open; two
  concurrent accepts of one token create one account; with a session `403`; a common password
  `422`; the new account logs in to `MFA_ENROLLMENT_REQUIRED`; no token or password in audit events
  or logs; the database holds only the hash.
- Rate limit (#77): the 11th failure from one IP within 15 minutes is `429` with `Retry-After`,
  also for a valid token; another IP is unaffected; the lockout ends.
- TBAC: an `ADMIN` without a grant cannot use A10/A12; after A19 they can; with the grant shifted
  30 minutes into the past they cannot; a second A19 while active is `409 ACCESS_GRANT_ACTIVE`;
  two concurrent A19 of one admin give one `201` and one `409`, never `500`; `/auth/me` shows the
  expiry; the expiry event is written exactly once, also by two concurrent requests.
- MFA: a `STAFF` and a `DOCTOR` without MFA get through only on A04-A06 and A22 (`/auth/me`, which
  the contract allows in that state) and `403 MFA_REQUIRED` everywhere else. Added only if #207
  does not test exactly this already.
- Matrix: `inviteUser`, `acceptInvitation` and `grantAppointmentAccess` in
  `tests/db/test_permissions.py`; the "not built yet" skips for them go away.

### Contract and docs

- `openapi.yaml`: `inviteUser` says a new invitation replaces an open one and when `409` occurs;
  `acceptInvitation` names the void-inviter case and the rate limit. Frontend types regenerated if
  the schema changes (descriptions only, so probably not).
- `requirements.md` BR-14 (replacement, inviter rule) and BR-03 (acceptance limit values, if not
  there); `roles-and-permissions.md` footnote 1; `database.md` and `database-erm.drawio`
  (`revoked_at`, the index); `backend/README.md` (endpoints, rate-limit table, settings, the TBAC
  paragraph); `.env.example`; `docs/development/local-testing.md` (`STAFF`/`DOCTOR` now by
  invitation); `docs/report/traceability.md`. No deviation from the brief is expected.

## Left to the builder

- Module layout (e.g. `api/invitations.py` or within `api/users.py` and `api/auth.py`;
  `repositories/invitations.py`).
- Exact log lines (never token, e-mail or password).
- Whether `log_expired` is called through a small dependency or explicitly in each endpoint.

## Risks

- #207 must be merged first; until then this PR's base is `feat/21-totp-mfa`. If #207 changes,
  this branch is rebased by merging it in.
- #220 (password reset) also adds a rate limit, settings and README rows, so whichever lands second
  resolves a small conflict. #220 adds no migration, so V008 is free.
