# TOTP multi-factor authentication (#21, with #76 and BR-26)

Status: approved · Branch: `feat/21-totp-mfa` · Date: 2026-12-15

## Intent

Users enrol a TOTP authenticator (Google Authenticator, Authy, 1Password) and login needs the
second factor once it is enabled. Practice accounts (`STAFF`, `DOCTOR`, `ADMIN`) must enrol before
they can do anything else; patients are offered MFA once and may decline. This is the exam's
+10 bonus (brief §4) and the main *Spoofing* control in the threat model, so correctness and
evidence (tests, audit events, docs) matter more than features.

The contract (`backend/openapi.yaml`), the rules (BR-03, BR-05, BR-06, BR-07, BR-16, BR-19,
BR-26) and the schema (migration V002: `credentials.mfa_secret_enc`, `mfa_enabled`,
`totp_last_step`, `recovery_codes`, `users.mfa_offer_declined_at`, the three session states, the
audit actions, rate-limit scope `MFA_VERIFICATION_USER`) already exist on `main`. The frontend MFA
page (#24) already calls `enroll`, `verify` and `decline`. This PR is the backend behind them.

## Goals

1. `POST /api/v1/auth/mfa/enroll` (A05), `POST /api/v1/auth/mfa/verify` (A04),
   `POST /api/v1/auth/mfa/decline` (A36) as specified in the contract.
2. Login creates the session in the right state (BR-05) instead of the `MVP-TEMP` always-`ACTIVE`.
3. Session-state enforcement: outside its allowed operations a non-`ACTIVE` session gets
   `403 MFA_REQUIRED`; the allowed states of every route are checked against `x-session-states`.
4. MFA mandatory for `STAFF`, `DOCTOR` and `ADMIN` (decided: follow the docs, not the issue's
   ADMIN-only split), including right after the first-admin bootstrap.
5. TOTP secret encrypted at rest (AES-256-GCM), replay protection, ±1 step skew.
6. Recovery codes: ten, single-use, Argon2id hashes, only during login (`MFA_PENDING`).
7. Rate limit on verification (#76, folded in; PR closes #21 and #76).
8. BR-26: `mfaOfferPending` in `GET /auth/me` and the decline endpoint (decided: in scope).
9. Audit events for enrolment and verification, success and failure; never the secret or codes.
10. Docs: an MFA design section, settings, local-testing scenarios, permission/requirements notes.

## Non-goals

- Admin MFA reset (A25) – done in #18; only its interplay is tested (reset ⇒ enrolment required).
- Invitations, TBAC, self-demotion (#55). #55's MFA bullet becomes done by this PR; say so there.
- Disabling MFA by the user, regenerating recovery codes, "remember this device", WebAuthn.
- Key rotation for `MFA_ENCRYPTION_KEY` (the ciphertext carries a version byte so it is possible
  later).
- Frontend changes beyond what is needed to make the existing MFA page work against the real API.

## Anti-goals (would be a failure even if tests pass)

- A secret, TOTP code or recovery code in a log line, audit event, error message or exception repr.
- Any way to reach `ACTIVE` without the second factor once MFA is enabled (e.g. a state taken
  from the request, a session not rotated, a recovery code usable twice, two concurrent requests
  both accepting the same code).
- Rolling our own TOTP or AES (use `pyotp` and `cryptography`'s `AESGCM`).
- Breaking the role × endpoint matrix or the default-deny startup check.

## Constraints

- AGENTS.md rules: Pydantic validation and an explicit auth rule on every endpoint; generic
  errors; parametrized SQL only; dependencies via `uv add` with `uv.lock` committed.
- "Returned, not raised" for failures that must keep their audit event and rate-limit counter
  (raising rolls back the request transaction) – same pattern as login and password change.
- Single clock: time rules use the database's `now()` (`repositories/clock.py`).
- `make test-db` validates responses against `openapi.yaml`; the contract is not changed by this
  PR (if the builder finds a contract gap, stop and raise it).
- No migration: the schema has every column, and V004 already grants the app role what it needs
  (`credentials`, `recovery_codes` incl. DELETE, `sessions`, `users` UPDATE).

## Approaches considered

**Session-state rules (decided: declare in code, test against the spec).**
(a) Each auth dependency carries its allowed states next to its roles (like `AUTHZ_ATTRIBUTE`);
a test compares every route's states with `x-session-states`, and the #16 matrix test covers the
non-`ACTIVE` operations. (b) Load `openapi.yaml` at runtime and enforce per route – single source,
but the spec would have to ship in the image and become security-relevant runtime config.
Picked (a): same pattern as roles, nothing new at runtime.

**Recovery-code hashes (decided: Argon2id).** Argon2id with the password hasher vs HMAC-SHA256
with a key derived from `MFA_ENCRYPTION_KEY`. Picked Argon2id: no extra key, a leaked table
cannot be brute-forced cheaply (codes have ~50 bits). Cost: up to ten hash checks on the rare,
rate-limited recovery path.

**Which roles must enrol (decided: `STAFF`, `DOCTOR`, `ADMIN`).** Per BR-05 and
`roles-and-permissions.md`; the issue said ADMIN-only with #55 adding the rest, but also "docs win".
The list lives in one constant.

**TOTP clock (my call).** Database `now()` vs the app's `time.time()`. Picked the database clock
for consistency with sessions and rate limits; the TOTP functions take the time as a parameter,
which also gives the fixed-clock unit tests.

## Design

### New modules (backend/src/doctorholiday/auth/)

- `totp.py` – thin wrapper over `pyotp`:
  `new_secret()` (160 random bits → 32 base32 chars), `provisioning_uri(secret, email)`
  (issuer "Doctor Holiday", SHA-1, 6 digits, 30 s), and
  `matching_step(secret, code, *, at, last_step) -> int | None`: compares the code with the codes
  of steps t-1, t, t+1 (constant-time compare, all three always computed) and returns the matched
  step only if it is greater than `last_step`. No HOTP/TOTP maths by hand.
- `secret_box.py` – AES-256-GCM via `cryptography.hazmat.primitives.ciphers.aead.AESGCM`, key
  from `Settings.mfa_encryption_key`. Stored format: `b"\x01" + nonce(12, random per
  encryption) + ciphertext||tag`. Associated data = the user ID bytes, so a ciphertext copied to
  another user's row does not decrypt. Decryption failure raises; the endpoint answers a generic
  500 and logs without the value.
- `recovery_codes.py` – `generate()` → ten codes `xxxxx-xxxxx` from `[a-z2-7]` via `secrets`
  (matches `RecoveryCodeValue`); `hash_code`/`verify_code` with Argon2id (reuse the hasher in
  `passwords.py`).
- `MFA_REQUIRED_ROLES = frozenset({STAFF, DOCTOR, ADMIN})` in one place (e.g. `auth/mfa.py` or
  `models.py`), used by login and by the decline endpoint's role rule check in tests.

### Repository (repositories/mfa.py, or additions to users.py / sessions.py)

- `lock_credential(user_id)` – `SELECT … FOR UPDATE`; every enrol/verify works on the locked row,
  so two concurrent requests cannot both accept one code or both confirm an enrolment.
- `start_enrolment(cred, secret_enc)` – sets `mfa_secret_enc`, keeps `mfa_enabled = false`,
  clears `totp_last_step`.
- `confirm_enrolment(cred, step)` – `mfa_enabled = true`, `totp_last_step = step`; replaces the
  user's recovery codes with ten new hashes.
- `accept_step(cred, step)`, `unused_recovery_codes(user_id)`, `use_recovery_code(id)` (sets
  `used_at` with a `WHERE used_at IS NULL` guard).
- `decline_offer(user_id)` – sets `users.mfa_offer_declined_at = now()` only if `NULL`.
- `sessions.change_state(old_hash, new_hash, state, absolute_timeout)` – one `UPDATE`: new token
  hash, new state, new `expires_at`. Used on every state change (rotation, BR-05).

### Session-state rules (auth/dependencies.py, auth/policy.py)

- New attribute `SESSION_STATES_ATTRIBUTE` set by `_marked(...)` next to the roles:
  `CurrentSession` → all three states; `ActiveUser`/`require_roles` → `ACTIVE`; new
  `EnrollingSession` → `MFA_ENROLLMENT_REQUIRED`, `ACTIVE` (raises `403 MFA_REQUIRED` in
  `MFA_PENDING`). Anonymous-only and public routes carry no states.
- `policy.route_states(route)` = intersection, like `route_roles`.
- Tests: every implemented route's states equal its `x-session-states` (absent ⇔ no session
  needed); the matrix in `tests/db/test_permissions.py` also runs every operation in all three
  states and expects `403 MFA_REQUIRED` exactly where the state is not listed.

### Login (api/auth.py)

After the password checks and the bootstrap:

- `mfa_enabled` → `MFA_PENDING`, absolute timeout `SESSION_MFA_PENDING_TIMEOUT_MINUTES`
  (default 5, range 1–5).
- else role in `MFA_REQUIRED_ROLES` → `MFA_ENROLLMENT_REQUIRED`, normal timeouts.
- else `ACTIVE`.

The bootstrapped admin is already `ADMIN` when the state is chosen, so it gets
`MFA_ENROLLMENT_REQUIRED`. The response has no `user` outside `ACTIVE` (exists already). Remove the
`MVP-TEMP` and `TODO(#21)` comments.

### Enrol (A05)

`EnrollingSession`. Lock the credential. MFA enabled → `409 MFA_ALREADY_ENABLED` (audit
`MFA_ENROLLED` FAILURE, reason `ALREADY_ENABLED`). Otherwise new secret, encrypt, store (replacing
an unconfirmed one), return `{secret, otpauthUri}` with `Cache-Control: no-store`. Audit
`MFA_ENROLLED` SUCCESS with details `{"stage": "STARTED"}`. Session state and token unchanged
(no state change yet).

### Verify (A04)

`CurrentSession` (all three states); body is either `{code}` or `{recoveryCode}` (Pydantic,
`extra="forbid"`, exactly one).

1. Rate limit `MFA_VERIFICATION_USER`, key = user ID (a new login does not reset it). Locked →
   `429` + `Retry-After` without checking anything; audit `MFA_VERIFIED` FAILURE reason
   `RATE_LIMITED`.
2. Lock the credential and decide the mode:
   - `MFA_PENDING` and MFA enabled → **login**. TOTP: `matching_step` against
     `totp_last_step`; success sets the step. Recovery code: Argon2id-check against the unused
     codes, mark the match used.
   - `MFA_ENROLLMENT_REQUIRED` or `ACTIVE` with an unconfirmed secret → **confirmation**: TOTP
     only. Success enables MFA, stores the step, creates ten recovery codes.
   - `ACTIVE` with MFA already enabled → `409 MFA_ALREADY_ENABLED` (my call; nothing to verify).
   - Neither MFA nor an unconfirmed secret → `409 MFA_NOT_ENABLED` (BR-06).
   - A recovery code outside `MFA_PENDING` → `400 INVALID_MFA_CODE`, counted (my call).
3. Failure (wrong, expired, reused code, wrong recovery code): `limiter.count()`, audit FAILURE
   reason `INVALID_CODE`, **return** `400 INVALID_MFA_CODE`.
4. Success: `limiter.reset`, `change_state(... ACTIVE, normal absolute timeout)` with a fresh
   token, `Set-Cookie`, `no-store`. Response `{session: SessionInfo, recoveryCodes?}`
   (`recoveryCodes` only on confirmation). Audit: login with TOTP → `MFA_VERIFIED` SUCCESS; with
   a recovery code → `MFA_RECOVERY_CODE_USED` SUCCESS (details: number of codes left, no code);
   confirmation → `MFA_ENROLLED` SUCCESS `{"stage": "CONFIRMED"}`.

### Decline (A36) and `/me` (BR-26)

`require_roles(PATIENT)` (so `ACTIVE`, others `403 FORBIDDEN`). Sets `mfa_offer_declined_at`
if `NULL`; `204` also when repeated. `_session_info` adds `mfaOfferPending: true` for a `PATIENT`
without enabled MFA and without a decline; absent otherwise. A patient who declined can still
enrol (A05/A04 in `ACTIVE`).

### Settings (config.py, .env.example, backend/README.md)

`MFA_MAX_FAILURES_PER_USER` (5, 1–100), `MFA_FAILURE_WINDOW_MINUTES` (15, 1–1440),
`MFA_LOCKOUT_MINUTES` (15, 1–1440), `SESSION_MFA_PENDING_TIMEOUT_MINUTES` (5, 1–5).
Dependencies: `uv add pyotp cryptography` (both are vetted; `cryptography` is the standard AES
library).

### Tests

Unit (no DB, fixed times): TOTP valid now / ±1 step accepted, 2 steps ago rejected, step ≤
`last_step` rejected, malformed code rejected; secret format (32 base32 chars, 160 bits) and URI
parameters; AES round trip, nonce differs per encryption, tampered ciphertext / wrong user ID /
wrong key fail; recovery-code format and hash verify.

DB (`make test-db`, responses checked against the contract):
- Login states: patient without MFA → `ACTIVE`; any user with MFA → `MFA_PENDING` (no `user`,
  expiry ≤ 5 min); `STAFF`/`DOCTOR`/`ADMIN` without MFA → `MFA_ENROLLMENT_REQUIRED`; first-admin
  bootstrap → `MFA_ENROLLMENT_REQUIRED`; after admin MFA reset → `MFA_ENROLLMENT_REQUIRED`.
- Full flows: staff enrol → confirm → `ACTIVE` + ten codes; logout → login → `MFA_PENDING` → code
  → `ACTIVE`; patient optional enrolment from `ACTIVE`.
- Session ID changes on every state change (old cookie gets `401`).
- Enrol twice before confirmation replaces the secret (old secret's code no longer works);
  enrol with MFA enabled → `409 MFA_ALREADY_ENABLED`; verify with nothing to verify →
  `409 MFA_NOT_ENABLED`.
- Reused code rejected (same code twice, also confirmation code at the next login in the same
  window); concurrent double submit accepts only one.
- Recovery code works exactly once, only in `MFA_PENDING`, returned only once.
- Rate limit (#76 criteria): 6th wrong code → `429` + `Retry-After`, correct code also `429`
  while locked, logout/login does not reset, success resets, lockout ends (counter moved back).
- State matrix: every operation outside the allowed list → `403 MFA_REQUIRED` in both
  non-`ACTIVE` states; route states equal `x-session-states`.
- Secret not in plaintext: the `mfa_secret_enc` bytes do not contain the base32 secret or its raw
  bytes, and decrypt only with the key.
- Audit: events for every success/failure above; no event or log record contains the secret, a
  code or a recovery code (scan captured logs and `audit_events.details`).
- BR-26: `mfaOfferPending` true for a new patient, gone after enrolment or decline; decline `204`
  twice for a patient, `403` for `STAFF`/`DOCTOR`/`ADMIN`; declined patient can still enrol.
- Existing tests that log in practice roles through `/login` expecting `ACTIVE` are updated.

End-to-end: run the full local stack, enrol and log in through the real frontend (codes from
`pyotp`), and a screenshot with a real authenticator app for the docs – the latter needs Noah's
phone.

### Docs (same PR)

- `docs/architecture/mfa.md` (new) or a section in `backend/README.md#authentication`: flow
  diagram (login → states → verify), crypto choices, replay protection, recovery codes, rate limit,
  what is audited, residual risks (lost device and codes ⇒ admin reset; last admin ⇒ DB reset).
- `requirements.md`: domain model already has `totp_last_step` – check the wording; note the
  `MFA_PENDING` timeout under *Session*.
- `roles-and-permissions.md`: MFA requirement section – enforced since #21.
- `backend/README.md` + `.env.example`: new settings, rate-limit table row.
- `rate_limiting.py` docstring table: MFA row.
- `docs/development/local-testing.md`: MFA scenarios, how practice accounts enrol locally.
- Threat model (*Spoofing*) if it references MFA as planned rather than implemented.

## Left to the builder

- Exact module/function names and whether repository helpers go into a new `repositories/mfa.py`.
- Audit `details` keys (keep to the allow-listed style: `reason`, `stage`, `remaining`).
- Where the MFA design doc lives (new file preferred if it gets long).

## Decided after review

- **Dev seed:** unchanged. Seeded `STAFF`/`DOCTOR`/`ADMIN` accounts enrol through the real MFA
  page on their first login (this also demos MFA). `local-testing.md` explains it and gives a
  one-liner to generate codes from the shown secret without a phone.
- Status: approved by Noah on 2026-12-15, including the builder calls listed above
  (409 for verify with MFA already enabled, recovery code outside login = counted 400, other
  sessions kept on enabling MFA, versioned and user-bound ciphertext, configurable limits).
