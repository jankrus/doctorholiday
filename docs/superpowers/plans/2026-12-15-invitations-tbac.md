# Invitations and time-based admin access Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build invitations (A16, A02, with the #77 rate limit) and time-based admin access to appointment data (A19, its expiry event, `appointmentAccessUntil`), and prove the MFA rule of #55 for `STAFF`/`DOCTOR`.

**Architecture:** New routes in the existing routers (`api/users.py` for A16, `api/auth.py` for A02) and a new `api/admin.py` for A19; data access in `repositories/invitations.py` and `repositories/access_grants.py`. The database is the final guard (migration V008: partial unique index on the open invitation per e-mail; the existing exclusion constraint for grants). Business refusals are returned, not raised, so their audit events survive.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 (sync, psycopg 3), Pydantic 2, PostgreSQL 16, pytest, uv.

**Spec:** `docs/superpowers/specs/2026-12-15-invitations-tbac-design.md`

## Global Constraints

- Branch `feat/55-invitations-tbac`, based on `feat/21-totp-mfa` (PR #207); the PR targets `feat/21-totp-mfa`, body has `Closes #55` and `Closes #77`, no Claude co-author or "Generated with" line (user preference).
- Conventional Commits, e.g. `feat(backend): ... (#55)`.
- Tokens: `auth.sessions.new_token()` (43 chars base64url), stored only as `auth.sessions.hash_token()` (32-byte SHA-256). Never a token, password or e-mail in logs, audit `details` or error messages.
- Every time rule uses the database clock (`now()`); tests "fix the clock" by shifting rows into the past.
- Invitation validity exactly 72 hours, grant exactly 30 minutes (CHECK constraints demand `expires_at = created_at + interval`).
- Rate limit: scope `INVITATION_ACCEPTANCE_IP`, 10 failures per IP in 15 minutes, 15 minutes locked; settings `INVITATION_MAX_FAILURES_PER_IP` (10, 1-1000), `INVITATION_FAILURE_WINDOW_MINUTES` (15, 1-1440), `INVITATION_LOCKOUT_MINUTES` (15, 1-1440).
- Parametrized queries only; no string-built SQL (Semgrep rule in `.semgrep/`).
- `uv` only; no new dependencies are needed.
- DB tests while iterating (from `backend/`, test DB kept running):
  `docker compose --project-name doctorholiday-test -f ../compose.yaml up --detach --wait db && docker compose --project-name doctorholiday-test -f ../compose.yaml run --rm migrate` (check the exact invocation against the root `Makefile` target `test-db`, which also exports `DB_PORT=55432`), then
  `TEST_DATABASE_URL="postgresql+psycopg://doctorholiday_app:$(cat ../.secrets/db_app_password)@127.0.0.1:55432/doctorholiday" uv run --locked pytest <tests> -q`.
  Re-run `migrate` after adding V008. Final check: `make test-db` from the repo root.
- Lint: `make -C backend lint`.

## Review Focus

1. E-mail case variants (`Foo@Example.com` vs `foo@example.com`): taken-check and replacement must treat them as one address (citext) — test in Task 2.
2. A malformed token (wrong length or characters) is `422` from the schema and must not count towards the IP limit — test in Task 3.
3. A new grant right after the old one expired must succeed (half-open ranges) and log the old one's expiry — test in Task 4.
4. An expired grant whose admin never comes back is still logged by any other user's `/auth/me` — test in Task 4.
5. `role: "PATIENT"` or a lower-case role in `POST /users/invitations` is `422`, never an invitation — test in Task 2.

---

### Task 1: Migration V008, invitation revocation column

**Files:**
- Create: `backend/migrations/V008__invitation_revocation.sql`
- Modify: `backend/src/doctorholiday/models.py` (`Invitation.revoked_at: Mapped[datetime | None]`)
- Modify: `docs/architecture/database.md` (column, CHECK and index in the `invitations` part and the design-decision table), `docs/architecture/database-erm.drawio` (row `revoked_at timestamptz NULL` in `invitations`, the index in its note), `backend/README.md` table of grants if it lists columns
- Test: `backend/tests/db/test_schema.py`

**Interfaces:**
- Produces: column `invitations.revoked_at`; constraint `invitations_revoked_check`; unique index `invitations_one_open_per_email`.

- [ ] **Step 1: Write the failing tests** in `test_schema.py`:
  - `test_an_invitation_is_either_accepted_or_revoked`: inserting a row with both `accepted_at` and `revoked_at` (and a `user_id`) raises `IntegrityError` naming `invitations_revoked_check`.
  - `test_one_open_invitation_per_email`: two rows for `a@example.com` and `A@example.com` with `accepted_at` and `revoked_at` NULL raise `IntegrityError` naming `invitations_one_open_per_email`; with the first one's `revoked_at` set, the second insert succeeds.
  The existing ORM-vs-schema test fails as soon as the model has the column and the database does not (or the other way round).
- [ ] **Step 2: Run** `pytest tests/db/test_schema.py -q` — expected: the two new tests FAIL.
- [ ] **Step 3: Write V008:**

```sql
-- #55: a new invitation for an e-mail replaces the open one (BR-14).
ALTER TABLE invitations ADD COLUMN revoked_at timestamptz;
ALTER TABLE invitations ADD CONSTRAINT invitations_revoked_check
  CHECK (revoked_at IS NULL OR accepted_at IS NULL);
-- At most one invitation per e-mail that is neither accepted nor replaced, even for concurrent
-- requests; expired ones count until a new invitation replaces them.
CREATE UNIQUE INDEX invitations_one_open_per_email ON invitations (email)
  WHERE accepted_at IS NULL AND revoked_at IS NULL;
```

  Add `revoked_at` to `models.Invitation`. Re-run `migrate`.
- [ ] **Step 4: Run** `pytest tests/db/test_schema.py -q` — expected: PASS.
- [ ] **Step 5: Update** `database.md` and `database-erm.drawio`. **Commit** `feat(backend): invitations can be replaced, migration V008 (#55)`.

---

### Task 2: Create an invitation (A16)

**Files:**
- Create: `backend/src/doctorholiday/repositories/invitations.py`
- Modify: `backend/src/doctorholiday/repositories/errors.py` (`OpenInvitationExistsError(DataConflictError)`)
- Modify: `backend/src/doctorholiday/api/users.py` (route `POST /invitations`, `operation_id="inviteUser"`, status 201; module docstring no longer says "Invitations (A16) are #55")
- Modify: `backend/tests/db/test_permissions.py` (`inviteUser` into `EXTRA`)
- Test: `backend/tests/db/test_invitations.py`

**Interfaces:**
- Consumes: V008 (Task 1); `_lock_admins(db, admin)` and `_MESSAGES` in `api/users.py`; `new_token`, `hash_token`.
- Produces (`repositories/invitations.py`):
  - `INVITATION_VALIDITY = timedelta(hours=72)`
  - `revoke_open(session: Session, email: str) -> int` — sets `revoked_at = now()` on every invitation of the e-mail with `accepted_at IS NULL AND revoked_at IS NULL`; returns the count.
  - `create_invitation(session: Session, *, email: str, role: Role, display_name: str, token_hash: bytes, invited_by_id: uuid.UUID) -> Invitation` — inserts in a SAVEPOINT with `expires_at = func.now() + INVITATION_VALIDITY`; raises `OpenInvitationExistsError` when `invitations_one_open_per_email` is violated.
- Request model `InvitationCreateRequest(CamelRequest)`: `email: Email`, `role: PracticeRole`, `display_name: DisplayName`. Response model `InvitationCreated(ResponseModel)`: `id`, `email`, `role`, `token`, `expires_at: UtcDatetime`.

- [ ] **Step 1: Write the failing tests** in `test_invitations.py` (use `client_as(admin)`; a shared helper `invite(client, email=None, role="DOCTOR") -> Response` that sends a fresh `doctor-<hex>@example.com` and `displayName: "Dr. Test"`):
  - `test_admin_invites_and_gets_the_token_once`: `201`; body has `id`, `email`, `role == "DOCTOR"`, a `token` matching `^[A-Za-z0-9_-]{43}$`, `expiresAt` 72 hours after the row's `created_at`; `Cache-Control` contains `no-store`; the row's `token_hash == hash_token(token)` and no column holds the token.
  - `test_invitation_is_audited_without_token_or_email`: one `INVITATION_CREATED` `SUCCESS` with actor the admin, target `invitation:<id>`, `details == {"role": "DOCTOR", "replaced": 0}`; neither token nor e-mail anywhere in the event (`str(event.details)`, `event.target`).
  - `test_an_email_with_an_account_is_409`: for an existing `PATIENT`, an existing deactivated `STAFF` and the upper-case variant of an existing e-mail: `409 CONFLICT`, no invitation row, an `INVITATION_CREATED` `FAILURE` with `details.reason == "EMAIL_TAKEN"`.
  - `test_a_new_invitation_replaces_the_open_one`: invite `x@example.com`, then `X@example.com` as `STAFF`: both `201`; the first row has `revoked_at` set, the second is open; the second event has `details.replaced == 1`.
  - `test_role_must_be_a_practice_role`: `role` `"PATIENT"`, `"doctor"` and missing each give `422`, no row.
  - `test_concurrent_invitations_to_one_email_leave_one_open`: two admins, `_together` (copy the helper from `test_concurrent_schedule.py` into `tests/db/helpers.py` as `together` and import it in both files), 10 rounds: statuses are a subset of `{201, 409}`, at least one `201`, never `500`, exactly one open row for the e-mail.
- [ ] **Step 2: Run** `pytest tests/db/test_invitations.py -q` — expected: FAIL (`404` route missing).
- [ ] **Step 3: Implement** the repository and the route `invite_user(body, admin: AdminUser, request, response, db) -> InvitationCreated | JSONResponse`, in this order: `_lock_admins`; `users.get_user_by_email` → `_refuse`-style `409` (`ErrorCode.CONFLICT`, reason `EMAIL_TAKEN`, audit target none, message "An account with this e-mail address already exists."); `revoke_open`; `create_invitation` (on `OpenInvitationExistsError`: `409`, reason `OPEN_INVITATION_RACE`); audit; `NO_STORE`; log `"invitation created"` with `invitationId` and `role` only. `_refuse` takes a `target_id` for a user — add an optional target or write the event inline.
- [ ] **Step 4: Run** `pytest tests/db/test_invitations.py tests/db/test_permissions.py tests/test_authorization.py -q` — expected: PASS (the matrix now includes `inviteUser`; the "not built yet" skip for it is gone).
- [ ] **Step 5: Commit** `feat(backend): admins invite practice members (#55)`.

---

### Task 3: Accept an invitation (A02) with its rate limit (#77)

**Files:**
- Modify: `backend/src/doctorholiday/repositories/invitations.py`, `backend/src/doctorholiday/repositories/users.py`
- Modify: `backend/src/doctorholiday/auth/rate_limiting.py` (factory, docstring table row, remove "invitation acceptance" from the "other scopes" sentence)
- Modify: `backend/src/doctorholiday/config.py`, `backend/.env.example`, `backend/tests/test_config.py`
- Modify: `backend/src/doctorholiday/api/auth.py` (route `POST /invitations/accept`, `operation_id="acceptInvitation"`, `dependencies=[Depends(reject_session)]`, status 201; docstring)
- Test: `backend/tests/db/test_invitations.py`

**Interfaces:**
- Consumes: Task 2's repository and `invite` helper; `RateLimiter`, `ip_key`, `rate_limited_response`, `is_common_password`, `hash_password`, `users.create_user`, `EmailAlreadyRegisteredError`.
- Produces:
  - `invitations.lock_by_token_hash(session: Session, token_hash: bytes) -> Invitation | None` — `FOR UPDATE`, `populate_existing=True`.
  - `class InvitationRefusal(enum.StrEnum)`: `UNKNOWN`, `USED`, `REVOKED`, `EXPIRED`, `INVITER_INACTIVE`.
  - `invitations.refusal(session: Session, invitation: Invitation | None) -> InvitationRefusal | None` — checks in that order; expiry against `clock.database_now`; the inviter check calls `users.lock_active_admin(session, invitation.invited_by_id, shared=True)`.
  - `invitations.mark_accepted(session: Session, invitation: Invitation, user_id: uuid.UUID) -> None` — sets `accepted_at = now()` and `user_id`.
  - `users.lock_active_admin(session: Session, user_id: uuid.UUID, *, shared: bool = False) -> bool` — `SELECT id … WHERE id, role = ADMIN, is_active, deleted_at IS NULL`, `FOR SHARE` when `shared`, else `FOR NO KEY UPDATE` (`with_for_update(key_share=True)`); True if the row matched.
  - `rate_limiting.invitation_acceptance_limit(settings: Settings) -> Limit`.
  - `Settings.invitation_max_failures_per_ip`, `invitation_failure_window_minutes`, `invitation_lockout_minutes`.

- [ ] **Step 1: Write the failing tests** (use the per-test-IP `new_client` pattern from `test_mfa.py`, a real Argon2id password, and the `bootstrapped_admin` fixture so logins keep their role; helper `accept(client, token, password=PASSWORD, **extra) -> Response`):
  - `test_a_token_works_exactly_once`: first accept `201` with no body and no `set-cookie`; the account has the invited e-mail, role and display name; the row has `accepted_at` and `user_id`; a second accept is `400 INVALID_INVITATION`.
  - `test_a_token_fails_after_72_hours`: shift `created_at`/`expires_at` back by 72 hours (one UPDATE, keeps the CHECK): `400`; shifted back by 71 hours 59 minutes: `201`.
  - `test_a_role_in_the_body_is_rejected`: `accept(..., role="ADMIN")` is `422`; the invitation stays open.
  - `test_every_invalid_token_gets_the_same_answer`: unknown, used, revoked, expired and inviter-deactivated (and inviter-demoted to `STAFF`) tokens give byte-identical bodies apart from `requestId`; each writes `INVITATION_ACCEPTED` `FAILURE` with the matching `details.reason` (`UNKNOWN`, `USED`, `REVOKED`, `EXPIRED`, `INVITER_INACTIVE`).
  - `test_an_email_taken_meanwhile_is_409_and_keeps_the_invitation`: register a patient with the invited e-mail after inviting: `409 CONFLICT`; invitation still open; reason `EMAIL_TAKEN`.
  - `test_a_common_password_is_422`: `422 PASSWORD_TOO_COMMON`; invitation still open.
  - `test_with_a_session_it_is_403`: `client_as(user, state)` for every `SessionState`: `403 FORBIDDEN`.
  - `test_the_new_account_must_enrol_mfa`: log in with the new account: `200`, `{"state": "MFA_ENROLLMENT_REQUIRED"}`.
  - `test_concurrent_accepts_create_one_account`: 10 rounds, two `together` accepts of one token: statuses sorted `[201, 400]`; one user with the e-mail.
  - `test_no_token_or_password_in_audit_or_logs`: with `caplog` at DEBUG, accept once wrongly and once rightly; neither the token nor the password appears in `caplog.text` or in any audit event's `details`/`target`.
  - Rate limit (#77): `test_eleventh_failure_is_429_with_retry_after` (10 unknown tokens `400`, the 11th `429` via `assert_rate_limited(response, timedelta(minutes=15))`, also for a valid token; audit `reason: RATE_LIMITED`); `test_another_ip_is_not_affected`; `test_the_lockout_ends` (`move_counter_back(engine, ip_key(ip), timedelta(minutes=15), RateLimitScope.INVITATION_ACCEPTANCE_IP)`, then a valid token is `201`); `test_409_and_422_do_not_count` (10 × `409`/`422` then a valid token is `201`); `test_a_malformed_token_is_422_and_does_not_count` (a 42-char token is `422`; the counter row does not exist).
  - `test_config.py`: the three settings have their defaults and reject 0 and values above their maxima.
- [ ] **Step 2: Run** `pytest tests/db/test_invitations.py tests/test_config.py -q` — expected: the new tests FAIL.
- [ ] **Step 3: Implement** the settings (and `.env.example` rows), the limit factory, the repository functions and `accept_invitation(body: InvitationAcceptRequest, request, db) -> Response`, in this order: limiter (`429` returned with audit, before any lookup); `lock_by_token_hash(hash_token(token))`; `refusal` → `limiter.count()` (log a warning if it returns scopes), audit, `400 INVALID_INVITATION` "This invitation is invalid or has expired." (returned); `is_common_password(password, email=invitation.email)` → `422` (returned, not counted); `hash_password`; `create_user(email, display_name, role from the invitation)` → on `EmailAlreadyRegisteredError` `409 CONFLICT` "An account with this e-mail address already exists." (returned, not counted, audit `EMAIL_TAKEN`); `mark_accepted`; audit `INVITATION_ACCEPTED` `SUCCESS` (actor and target the new user, `details` `invitationId`, `role`); `201`. `InvitationAcceptRequest(RequestModel)`: `token: InvitationToken` (new `Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]`, `repr=False` / `SecretStr`-like so it never reprs), `password: NewPassword`.
- [ ] **Step 4: Run** `pytest tests/db/test_invitations.py tests/test_config.py tests/db/test_permissions.py tests/test_authorization.py -q` — expected: PASS.
- [ ] **Step 5: Commit** `feat(backend): accept an invitation, rate limited per client IP (#55, #77)`.

---

### Task 4: Grant access to appointment data (A19), expiry event, `/auth/me`

**Files:**
- Create: `backend/src/doctorholiday/api/admin.py` (router `prefix="/api/v1/admin"`, `tags=["admin"]`; included in `main.py`)
- Modify: `backend/src/doctorholiday/repositories/access_grants.py`, `backend/src/doctorholiday/repositories/errors.py` (`AccessGrantActiveError(DataConflictError)`)
- Modify: `backend/src/doctorholiday/api/appointments.py` (`require_grant` calls `access_grants.log_expired(db)` first, for every role)
- Modify: `backend/src/doctorholiday/api/auth.py` (`SessionInfo.appointment_access_until`, alias `appointmentAccessUntil`; `me` calls `log_expired` before building the answer)
- Modify: `backend/tests/db/test_permissions.py` (`grantAppointmentAccess` into `EXTRA`)
- Test: `backend/tests/db/test_appointment_access.py`

**Interfaces:**
- Consumes: `users.lock_active_admin` (Task 3), `together` (Task 2), `AccessDeniedError(user_id, reason=...)`, `audit_target`, `record_event`.
- Produces (`repositories/access_grants.py`):
  - `GRANT_DURATION = timedelta(minutes=30)`
  - `create_grant(session: Session, *, admin_id: uuid.UUID, purpose: AccessPurpose) -> AdminAccessGrant` — SAVEPOINT insert with `expires_at = func.now() + GRANT_DURATION`; `admin_access_grants_no_overlap` → `AccessGrantActiveError`.
  - `log_expired(session: Session, *, limit: int = 100) -> int` — selects grants with `expires_at <= now()` and `expiry_logged_at IS NULL`, ordered by `expires_at`, `FOR UPDATE SKIP LOCKED`, `LIMIT limit`; per grant writes `APPOINTMENT_ACCESS_EXPIRED` `SUCCESS` (actor `admin_id`, target `admin_access_grant:<id>`, no IP, `details {"expiresAt": <ISO UTC>}`) and sets `expiry_logged_at = now()`; returns the count.
  - `active_grant(...)` unchanged.
- `session_info(...)`: for `ADMIN` in `ACTIVE`, `appointment_access_until = active_grant(...).expires_at` if any.

- [ ] **Step 1: Write the failing tests** in `test_appointment_access.py` (helper `grant(client, purpose="SUPPORT_REQUEST") -> Response`; helper `shift_grant(engine, grant_id, minutes)` moves both timestamps back):
  - `test_admin_gets_a_30_minute_grant`: `201`; `expiresAt - createdAt == 30 minutes`; `purpose` echoed; audit `APPOINTMENT_ACCESS_GRANTED` `SUCCESS` with `details.purpose`.
  - `test_a10_and_a12_need_an_active_grant` (the #55 criterion): without grant `GET /api/v1/appointments` and `POST /api/v1/appointments/{id}/cancel` are `403 ACCESS_GRANT_REQUIRED`; after `grant` both work (`200`, and cancel of a booked appointment `200`); after `shift_grant(..., 30)` both are `403` again.
  - `test_a_second_grant_while_active_is_409`: `409 ACCESS_GRANT_ACTIVE`; audit `FAILURE` with reason `ACCESS_GRANT_ACTIVE`; still one grant.
  - `test_a_new_grant_right_after_expiry_works`: grant, shift by 30, grant again: `201`; the old grant has an `APPOINTMENT_ACCESS_EXPIRED` event.
  - `test_concurrent_grants_of_one_admin_give_one_grant`: 10 rounds, two `together` requests of one admin (two sessions): statuses sorted `[201, 409]`, never `500`.
  - `test_me_shows_the_expiry_of_the_active_grant`: `/auth/me` has `appointmentAccessUntil` equal to the grant's `expiresAt` while active; absent without grant, after expiry, and for `STAFF`.
  - `test_expiry_is_audited_exactly_once`: shift a grant by 30; two `together` `/auth/me` calls of two other users (a `PATIENT`, a `STAFF`), then a third: exactly one `APPOINTMENT_ACCESS_EXPIRED` for the grant with actor the admin, `ip` NULL, `details.expiresAt` equal to the grant's `expires_at`; `expiry_logged_at` set.
  - `test_a_deactivated_admin_cannot_create_a_grant`: set `is_active = false` on the admin in the DB after creating the session: `403`, no grant row. (The re-check under the lock covers the same case for a change that commits while the request waits; it uses `lock_active_admin`, tested in Task 3.)
  - `test_purpose_must_be_known`: `"OTHER"` and missing give `422`.
- [ ] **Step 2: Run** `pytest tests/db/test_appointment_access.py -q` — expected: FAIL.
- [ ] **Step 3: Implement** `grant_appointment_access(body: AppointmentAccessRequest, admin: AdminUser, request, db) -> AppointmentAccessGrant | JSONResponse`: `lock_active_admin(db, admin.id)` (false → `AccessDeniedError(admin.id, reason="NOT_ADMIN")`); `log_expired`; `active_grant` → returned `409 ACCESS_GRANT_ACTIVE` "Access to appointment data is already unlocked." with audit; `create_grant` (on `AccessGrantActiveError` the same `409`); audit; `201`. Then `require_grant` and `/auth/me` changes.
- [ ] **Step 4: Run** `pytest tests/db/test_appointment_access.py tests/db/test_appointment_lists.py tests/db/test_cancel_reschedule.py tests/db/test_permissions.py tests/test_authorization.py tests/db/test_auth.py -q` — expected: PASS.
- [ ] **Step 5: Commit** `feat(backend): admins unlock appointment data for 30 minutes (#55)`.

---

### Task 5: `STAFF` and `DOCTOR` without MFA reach only A04-A06 and A22

**Files:**
- Test: `backend/tests/db/test_permissions.py`

**Interfaces:**
- Consumes: `operations()`, `routes(api_app)`, `_call`, `client_as`.

- [ ] **Step 1: Write the test** `test_staff_and_doctor_without_mfa_reach_only_mfa_logout_and_me`, parametrized over `Role.STAFF`, `Role.DOCTOR`: for every implemented operation whose `x-roles` contain the role, call it with a `MFA_ENROLLMENT_REQUIRED` session. Operations with `x-action` in `{A04, A05, A06, A22}` are never `401`/`FORBIDDEN`/`MFA_REQUIRED`; all others are `403 MFA_REQUIRED`. Assert the set of reachable `operationId`s equals `{"verifyMfa", "enrollMfa", "logout", "getCurrentSession"}` (check the exact IDs in `openapi.yaml`).
- [ ] **Step 2: Run** `pytest tests/db/test_permissions.py -q -k without_mfa` — expected: PASS (the behaviour comes from #207). To see that the test can fail, change its session state to `ACTIVE` once, run it (expected: FAIL), and change it back.
- [ ] **Step 3: Commit** `test(backend): staff and doctors without MFA reach only enrolment, verification, logout and /me (#55)`.

---

### Task 6: Contract, docs, full verification, PR

**Files:**
- Modify: `backend/openapi.yaml` — `inviteUser`: "A new invitation for an e-mail replaces its open one; the old token stops working. `409` if an account has the e-mail, or if a concurrent invitation for it won." `acceptInvitation`: invalid also when the inviting admin is no longer an active admin; rate limited per client IP (BR-03). `grantAppointmentAccess`: `409 ACCESS_GRANT_ACTIVE` while a grant is active; expiry is audited.
- Modify: `docs/architecture/requirements.md` (BR-14: replacement and inviter rule; BR-17: when the expiry event is written), `docs/architecture/roles-and-permissions.md` (footnote 1, implementation line), `backend/README.md` (Authentication: invitations, rate-limit bullet and settings rows; Users: A16; TBAC paragraph: A19, expiry, `/me`; remove "Still missing: … invitations", "Until invitations exist", "Creating grants (A19) comes with #55"; the #74 note about the grant lock is now done), `docs/development/local-testing.md` (`STAFF`/`DOCTOR` by invitation; how to get a grant), `docs/report/traceability.md` (A02, A16, A19 rows → tests), `docs/architecture/database.md` Concurrency section (grant lock done, invitation index).

- [ ] **Step 1:** Edit contract and docs. Run `cd backend && npx @redocly/cli@2.60.0 lint openapi.yaml` — expected: no errors. If any schema (not only a description) changed: `cd frontend && npm run gen:api` and commit `schema.d.ts`.
- [ ] **Step 2:** `make -C backend lint` — expected: "All checks passed!"; `make test-db` from the root — expected: all pass, no "not built yet" skip for `inviteUser`, `acceptInvitation`, `grantAppointmentAccess`.
- [ ] **Step 3:** `make sast-sql` — expected: 0 findings. `scripts/scan.sh secrets` (or Gitleaks on the changed files) — expected: clean.
- [ ] **Step 4:** If the repo has a traceability check script (see `docs/report/traceability.md`), run it — expected: OK.
- [ ] **Step 5: Commit** `docs: invitations, time-based admin access and the invitation rate limit (#55, #77)`; push `feat/55-invitations-tbac`; open a PR against `feat/21-totp-mfa`, title `feat(backend): invitations, time-based admin access and the invitation rate limit (#55, #77)`, body with `Closes #55`, `Closes #77`, what it does, the checked acceptance criteria (self-demotion → #200 test name; MFA → Task 5 test and #207), verification output, and the note that it merges after #207.
