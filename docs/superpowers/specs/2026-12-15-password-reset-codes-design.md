# Password reset with a practice-issued one-time code (#61, #78)

## Intent
Doctor Holiday sends no e-mails. A user who forgot their password asks the practice; staff or an
admin checks their identity out of band and issues a short one-time code; the user sets a new
password with it (BR-25, A34/A35). The user keeps account and appointments, and a reset code alone
never gets past MFA.

## Goals
- `POST /api/v1/users/password-reset-codes` (A34, `issuePasswordResetCode`) and
  `POST /api/v1/auth/password-reset` (A35, `resetPassword`) exactly as in `backend/openapi.yaml`.
- Per-IP rate limit of the reset (BR-03, #78): 10 failures per client IP within 15 minutes, then
  15 minutes locked; configurable.
- Tests for every acceptance criterion of #61 and #78 that can run on `main`.

## Non-goals
- MFA itself (#21, PR #207). On `main` login always creates an `ACTIVE` session (MVP-TEMP).
- Frontend (#62, PR #208).
- No migration: table, model, audit actions and rate-limit scope already exist (V002, V006).

## Anti-goals
- Any difference in body, status or work between the failure causes of A35 (account enumeration).
- The code, the e-mail or a password in logs, audit events or any response but the issuing one.
- A reset that logs the user in or touches MFA data.

## Decided with the user (2026-12-15)
- **Build on `main`; the PR says `Refs #61`.** The reset is tested to leave every MFA column and
  the recovery codes unchanged. The test "a user with MFA lands in `MFA_PENDING` at the next login"
  follows in a small PR once #207 is merged; that PR closes #61.
- **#78 is included**; the PR says `Closes #78`.

## Approaches considered
1. **Build on `main`, MFA login test later** (chosen): mergeable independently of #207; #61 stays
   open for one follow-up test.
2. Stack on `feat/21-totp-mfa`: full test now, but the PR waits for #207 and follows its rebases.
3. Wait for #207: nothing to review until then.

## Design
**Code** (`auth/reset_codes.py`): `xxxxx-xxxxx`, 10 characters from the lowercase base32 alphabet
via `secrets.choice` (50 bits), the format of `ResetCode` in the contract. Stored as an Argon2id
hash with the password hasher (`hash_password` / `verify_password`), so a leaked table cannot be
checked cheaply; `code_hash` is `text`, like the recovery codes of #207.

**Repository** (`repositories/reset_codes.py`): replace the user's unused codes and insert a new
one with `expires_at = now() + 15 min` (database clock, matching the CHECK); lock the user's open
code `FOR UPDATE`; count a failure; mark used.

**A34** (`api/users.py`): `require_roles(STAFF, ADMIN)`, `ACTIVE` session.
- `ADMIN` + own e-mail: `403`, raised as `AccessDeniedError(reason="OWN_ACCOUNT")` (audited
  `ACCESS_DENIED`), like the own MFA reset.
- Target is looked up and locked; unknown, deleted or deactivated: `404`. `STAFF` and a target that
  is not `PATIENT`: `404` (footnote 11), so staff cannot probe staff accounts.
- Admin callers take `_lock_admins` first, like every other admin change in `users.py`.
- `201` with `{code, expiresAt}` and `Cache-Control: no-store`; audit
  `PASSWORD_RESET_CODE_ISSUED` (actor issuer, target user).

**A35** (`api/auth.py`): `reject_session` (a valid session: `403 FORBIDDEN`; an expired or unknown
cookie counts as no session).
1. Rate limiter `PASSWORD_RESET_IP` keyed by `ip_key(client_ip)`. Locked: audit `PASSWORD_RESET`
   `FAILURE` `reason: RATE_LIMITED`, return `429` before any lookup or hashing.
2. Look up the user by e-mail and lock their unused code. Exactly one Argon2id verify in every
   case: against the stored hash if a usable code exists (not expired, fewer than 5 failures),
   otherwise against the dummy hash (`verify_dummy`).
3. Failure reasons: `UNKNOWN_ACCOUNT`, `NO_CODE`, `EXPIRED`, `ATTEMPTS_EXCEEDED`, `WRONG_CODE`,
   `INACTIVE` (checked after the code, like login). `WRONG_CODE` and `INACTIVE` with a usable code
   increment `failed_attempts`; at 5 the code is dead. Every failure counts against the IP limit,
   is audited `PASSWORD_RESET` `FAILURE` with the reason (target only if the user exists) and
   returns the same `400 INVALID_RESET_CODE` body.
4. Valid code: the common-password check (`422 PASSWORD_TOO_COMMON`) runs only now and uses
   nothing up. Then in one transaction: new Argon2id hash and `password_changed_at`
   (`set_password_hash`), code marked used, all sessions deleted, audit `PASSWORD_RESET`
   `SUCCESS`. `204`, `no-store`, the stale cookie is cleared. MFA untouched, no login. The IP
   counter is not reset (as with login, a success must not reset it).

**Config** (`config.py`, `.env.example`, README): `PASSWORD_RESET_MAX_FAILURES_PER_IP` (10),
`PASSWORD_RESET_WINDOW_MINUTES` (15), `PASSWORD_RESET_LOCKOUT_MINUTES` (15).

**Errors**: `ErrorCode.INVALID_RESET_CODE`.

**Tests** (`tests/db/test_password_reset.py`, `test_permissions.py`, unit tests for the code
format): every acceptance criterion of #61 except the `MFA_PENDING` login, and all of #78. Time is
moved by shifting `created_at` and `expires_at` back together (the CHECK ties them).
`issuePasswordResetCode` joins the role × endpoint matrix; A35 gets the session cases like
register/login. Logs, audit details and responses are scanned for code, e-mail and passwords.

**Docs**: `backend/README.md` (authentication, user management, rate-limit table),
`rate_limiting.py` docstring, the docstrings of `users.py` / `auth.py`, `architecture.md` status,
`docs/report/traceability.md` if it lists the endpoints, and the residual-risk note for brief §5e
(the identity check is organisational and open to social engineering) in `stride.md` / the place
#50 collects them.

## Left to the builder
Exact names of helpers and test functions; wording of log messages; whether the residual-risk
note gets its own threat ID or extends an existing one.
