# Password reset with a practice-issued code: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Staff/admin issue a one-time reset code (A34); an anonymous user redeems it with a new password (A35), rate limited per IP (#78).

**Architecture:** Code primitives in `auth/reset_codes.py`, persistence in `repositories/reset_codes.py`, A34 in `api/users.py`, A35 in `api/auth.py`, following the existing patterns there (limiter first, failures returned not raised so the audit event survives, `NO_STORE`).

**Tech Stack:** FastAPI, SQLAlchemy 2 (sync), argon2-cffi, pytest against a throwaway PostgreSQL (`make test-db`).

**Spec:** `docs/superpowers/specs/2026-12-15-password-reset-codes-design.md`

## Global Constraints

- Contract is `backend/openapi.yaml` (`issuePasswordResetCode`, `resetPassword`); DB tests validate responses against it. Do not change the contract.
- Code format `^[a-z2-7]{5}-[a-z2-7]{5}$`, CSPRNG (`secrets`), stored only as Argon2id hash, valid 15 min (database clock), single use, dead after 5 failures, one unused code per user.
- Every A35 failure: `400 INVALID_RESET_CODE`, identical body except `requestId`, exactly one Argon2 verify.
- Rate limit `PASSWORD_RESET_IP`: 10 failures / 15 min per IP, 15 min lock; settings `PASSWORD_RESET_MAX_FAILURES_PER_IP`, `PASSWORD_RESET_WINDOW_MINUTES`, `PASSWORD_RESET_LOCKOUT_MINUTES`.
- Never log or audit the code, e-mail or a password. No migration. Mark nothing as MVP-TEMP.
- Conventional commits, no Claude attribution lines (user memory). Lint: `make -C backend lint`.

## Review Focus

1. Two concurrent redemptions of one valid code: only one may succeed (row lock `FOR UPDATE` on the code). Test in Task 3.
2. Two concurrent issues for one user: the partial unique index must not surface as `500` (user row lock before replace). Test in Task 2.
3. Uppercase or spaced code typed from a phone call: contract rejects it with `422` (not `400`), and it does not count as a failed attempt. Test in Task 3.
4. Common password with a valid code: `422 PASSWORD_TOO_COMMON`, code still usable afterwards. Test in Task 3.
5. User deactivated after the code was issued: redeem fails with the identical `400`. Test in Task 3.

---

### Task 1: Code primitives

**Files:**
- Create: `backend/src/doctorholiday/auth/reset_codes.py`
- Test: `backend/tests/test_auth_units.py` (append)

**Interfaces:**
- Produces: `generate() -> str`, `hash_code(code: str) -> str`, `verify_code(code_hash: str, code: str) -> bool`, `VALIDITY = timedelta(minutes=15)`, `MAX_FAILED_ATTEMPTS = 5`. Hash/verify delegate to `auth.passwords.hash_password` / `verify_password` (same Argon2id hasher; do not touch `passwords.py`, PR #207 renames its private hasher).

- [ ] Step 1: tests `test_reset_code_has_the_contract_format` (100 codes match the regex, not all equal), `test_reset_code_hash_is_argon2id_and_verifies` (`hash_code(c).startswith("$argon2id$")`, verifies `c`, rejects another code).
- [ ] Step 2: run `make -C backend test`; expect ImportError.
- [ ] Step 3: implement with `secrets.choice` over `abcdefghijklmnopqrstuvwxyz234567`.
- [ ] Step 4: tests pass. Step 5: commit `feat(backend): reset code generation and hashing (#61)`.

### Task 2: Issue a code (A34)

**Files:**
- Create: `backend/src/doctorholiday/repositories/reset_codes.py`
- Modify: `backend/src/doctorholiday/api/users.py` (endpoint + module docstring), `backend/tests/db/test_permissions.py` (`EXTRA` += `issuePasswordResetCode`, docstring)
- Test: `backend/tests/db/test_password_reset.py` (new; imports fixtures/helpers from `tests.db.test_users`)

**Interfaces:**
- Consumes: Task 1.
- Produces (repository):
  - `replace_code(session, *, user_id: UUID, issued_by_id: UUID, code_hash: str) -> PasswordResetCode`: deletes the user's rows with `used_at IS NULL`, inserts one with `expires_at = now() + VALIDITY` (database `now()`, so the CHECK holds), flushes, returns it (refreshed `expires_at`).
  - `lock_open_code(session, user_id: UUID) -> PasswordResetCode | None`: the row with `used_at IS NULL`, `FOR UPDATE`, `populate_existing`.
  - `is_usable(code: PasswordResetCode, now: datetime) -> bool`: `expires_at > now and failed_attempts < MAX_FAILED_ATTEMPTS`.
  - `count_failure(session, code) -> None`, `mark_used(session, code) -> None` (`used_at = now()`).
- Endpoint: `POST /api/v1/users/password-reset-codes`, `operation_id="issuePasswordResetCode"`, `status_code=201`, `require_roles(Role.STAFF, Role.ADMIN)`, body `PasswordResetCodeRequest(CamelRequest)` with `email: Email`, response `PasswordResetCodeIssued(ResponseModel)` `code: str`, `expires_at: UtcDatetime`, header `NO_STORE`.

- [ ] Step 1: tests:
  - `test_staff_issues_a_code_for_an_active_patient`: `201`, body keys `{code, expiresAt}`, code matches regex, `cache-control` contains `no-store`, `expiresAt` = created + 15 min; DB row has Argon2id `code_hash` != code, `issued_by_id` = staff; audit `PASSWORD_RESET_CODE_ISSUED` SUCCESS actor staff target `user:<id>`, details without code/e-mail.
  - `test_staff_gets_404_for_other_accounts` parametrized: STAFF, DOCTOR, ADMIN target, deactivated patient, unknown e-mail → `404 NOT_FOUND`, no row.
  - `test_admin_issues_a_code_for_any_other_active_account` parametrized over all roles → `201`.
  - `test_admin_gets_403_for_the_own_account`: `403 FORBIDDEN`, `ACCESS_DENIED` with `reason: OWN_ACCOUNT`, no row.
  - `test_admin_gets_404_for_a_deactivated_or_unknown_account`.
  - `test_a_new_code_replaces_the_unused_one`: two issues → one row with `used_at IS NULL` (checked in Task 3 that the old code fails).
  - `test_concurrent_issues_leave_one_open_code` (two threads, both `201`, one open row).
- [ ] Step 2: run `make test-db`; expect 404/405 failures, and the matrix guard test fails until `EXTRA` is updated.
- [ ] Step 3: implement. Order: own-e-mail check for ADMIN (`users.get_user_by_email`, compare id) → `_lock_admins` for ADMIN → look up target by e-mail, `users.lock_existing_user` → `404` if none, inactive, or STAFF and role ≠ PATIENT → `generate`, `replace_code(hash_code(...))` → audit → `201`. Log only `userId`.
- [ ] Step 4: `make test-db` passes (incl. matrix). Step 5: commit `feat(backend): issue password reset codes (A34, #61)`.

### Task 3: Redeem a code (A35) with the per-IP limit (#78)

**Files:**
- Modify: `backend/src/doctorholiday/api/auth.py` (endpoint + module docstring), `backend/src/doctorholiday/errors.py` (`INVALID_RESET_CODE`), `backend/src/doctorholiday/auth/rate_limiting.py` (`password_reset_limit`, docstring table), `backend/src/doctorholiday/config.py`, `backend/.env.example`, `backend/tests/test_config.py` if it enumerates settings
- Test: `backend/tests/db/test_password_reset.py`

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces: `password_reset_limit(settings) -> Limit` (scope `PASSWORD_RESET_IP`); settings `password_reset_max_failures_per_ip=10 (1..1000)`, `password_reset_window_minutes=15 (1..1440)`, `password_reset_lockout_minutes=15 (1..1440)`. Endpoint `POST /api/v1/auth/password-reset`, `operation_id="resetPassword"`, `204`, `dependencies=[Depends(reject_session)]`, body `PasswordResetRequest(CamelRequest)`: `email: Email`, `code: Annotated[str, StringConstraints(pattern=..., min_length=11, max_length=11)]`, `new_password: NewPassword`.

- [ ] Step 1: tests (helper `expire(engine, user)` shifts `created_at` and `expires_at` back by 15 min together; `move_counter_back` from `test_auth` for the IP counter):
  - `test_a_code_resets_the_password_once`: `204`, `no-store`, new password logs in, old fails, `password_changed_at` set, second use → `400`.
  - `test_a_code_expires_after_15_minutes`; `test_a_code_dies_after_5_wrong_attempts` (5 wrong → 6th with the right code `400`, `failed_attempts == 5`); `test_a_newer_code_invalidates_the_older_one`.
  - `test_every_failure_answers_identically`: unknown e-mail, wrong, expired, used, dead, deactivated account, no code issued → same status and body except `requestId`; each audited `PASSWORD_RESET` FAILURE with its reason.
  - `test_every_failure_verifies_one_argon2_hash` (monkeypatch `reset_codes.verify_code` / `verify_dummy` counters: exactly one call per failure).
  - `test_a_reset_ends_every_session_and_does_not_log_in`: two sessions before → `session_count == 0`, no `set-cookie` with a token (clearing the cookie is allowed).
  - `test_a_reset_leaves_mfa_untouched`: `set_mfa(enabled=True, recovery_codes=3)` → `mfa_enabled`, secret and recovery count unchanged. Comment: the `MFA_PENDING` login test follows once #207 is merged.
  - `test_a_valid_session_is_forbidden_and_an_expired_cookie_is_not`: `403 FORBIDDEN`; with an idle-expired session cookie → `204`.
  - Review Focus: `test_concurrent_redemptions_succeed_once`, `test_an_uppercase_code_is_a_validation_error` (`422`, `failed_attempts` unchanged), `test_a_common_password_keeps_the_code` (`422 PASSWORD_TOO_COMMON`, then `204` with a good password), deactivated-after-issue covered in the identical-failures test.
  - #78: `test_the_eleventh_failure_from_one_ip_is_rate_limited` (also with a correct code; `Retry-After`), `test_unknown_and_known_emails_count_the_same` (identical `429` bodies), `test_another_ip_is_not_affected` (`X-Forwarded-For` via trusted proxy as in `test_trusted_proxies.py`, or a second `TestClient` with a different client address), `test_the_lockout_ends_after_the_lockout_time`, `test_rate_limited_reset_is_audited` (`reason: RATE_LIMITED`, no target).
  - `test_secrets_never_appear_in_logs_audit_or_responses`: code, e-mail, new and wrong passwords absent from `caplog` (JSON formatted), every `audit_events.details`/`target`, and every response except the issuing one's body.
- [ ] Step 2: `make test-db`; expect 404s.
- [ ] Step 3: implement as in the design: limiter → lookup user and `lock_open_code` → one verify (stored hash if usable, else `verify_dummy(code)`) → reason → on failure: `count_failure` when a usable code existed, `limiter.count()`, audit, return `400`; on success: common-password check (`422`, nothing changed), `set_password_hash(hash_password(...))`, `mark_used`, `sessions.delete_all_sessions`, audit SUCCESS, `204` + `NO_STORE` + `clear_session_cookie`. Message: `"The reset code is invalid or has expired."`.
- [ ] Step 4: `make test-db` and `make -C backend lint` pass. Step 5: commit `feat(backend): redeem password reset codes with a per-IP limit (A35, #61, #78)`.

### Task 4: Documentation

**Files:** `backend/README.md` (authentication, user management, rate-limit list, configuration table), `docs/architecture/architecture.md` (backend status line), `docs/threat-model/stride.md` (residual risk: identity check is organisational, social engineering; brief §5e), `docs/report/traceability.md` and `docs/development/local-testing.md` where they list endpoints or manual scenarios.

- [ ] Step 1: update each; `make check-traceability` (if defined) and `cd backend && npx @redocly/cli@2.60.0 lint openapi.yaml` stay green.
- [ ] Step 2: commit `docs: password reset with a practice-issued code (#61, #78)`.
