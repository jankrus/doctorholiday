# Multi-factor authentication (TOTP)

Issue [#21](https://github.com/jankrus/doctorholiday/issues/21), with the rate limit of [#76](https://github.com/jankrus/doctorholiday/issues/76) and the optional offer for patients (BR-26). Requirement: [SR-09](security-requirements.md#sr-09-multi-factor-authentication-with-totp). Rules: BR-03, BR-05, BR-06, BR-07, BR-16, BR-19, BR-26 in [requirements.md](requirements.md#business-rules). Contract: `enrollMfa`, `verifyMfa`, `declineMfaOffer`, `login`, `getCurrentSession` in [`backend/openapi.yaml`](../../backend/openapi.yaml).

## What it does

- `STAFF`, `DOCTOR` and `ADMIN` must use a TOTP authenticator (Google Authenticator, Authy, 1Password …). Until they have enrolled one and entered a code, their session may only enrol, verify, log out and read its state. This includes the first admin right after the bootstrap (BR-04) and anyone whose MFA an admin reset (BR-16).
- `PATIENT` accounts may enable MFA. After login they are offered it once (`mfaOfferPending`) and can decline (A36).
- Once MFA is enabled, a password alone only reaches a short `MFA_PENDING` session; a TOTP code or one of ten single-use recovery codes completes the login.

## Login flow and session states

```mermaid
stateDiagram-v2
    [*] --> MFA_PENDING: password OK, MFA enabled
    [*] --> MFA_ENROLLMENT_REQUIRED: password OK, STAFF / DOCTOR / ADMIN without MFA
    [*] --> ACTIVE: password OK, PATIENT without MFA
    MFA_PENDING --> ACTIVE: verify (TOTP or recovery code)
    MFA_ENROLLMENT_REQUIRED --> MFA_ENROLLMENT_REQUIRED: enroll with password (secret, not yet enabled)
    MFA_ENROLLMENT_REQUIRED --> ACTIVE: verify first TOTP code (MFA enabled, 10 recovery codes)
    ACTIVE --> ACTIVE: PATIENT enrol with password + verify (optional)
    MFA_PENDING --> [*]: logout, 5 min absolute timeout
```

| State | Allowed (BR-05) | Everything else |
| --- | --- | --- |
| `MFA_PENDING` | verify (A04), logout (A06), `/me` (A22) | `403 MFA_REQUIRED` |
| `MFA_ENROLLMENT_REQUIRED` | enroll (A05), verify (A04), logout (A06), `/me` (A22) | `403 MFA_REQUIRED` |
| `ACTIVE` | per role (`x-roles`) | `403 FORBIDDEN` |

- There is no separate challenge token: `login` creates the normal server-side session in its state. The state lives only in the database and is changed only by login and verify.
- Every successful verify rotates the session token (new cookie, old one gone) and moves the session to `ACTIVE` (BR-05, session fixation). Only a completed login (`MFA_PENDING` → `ACTIVE`) gets the normal absolute timeout from now; confirming an enrolment keeps the expiry of the password login, so enrolling late does not extend the session.
- Confirming an enrolment ends every other session of the user, as a password change does (BR-15): a session held before MFA was enabled, maybe by whoever made the owner enable it, does not keep its access.
- `MFA_PENDING` sessions end 5 minutes after the password at the latest (`SESSION_MFA_PENDING_TIMEOUT_MINUTES`, 1–5), so a stolen password gets only a short window.
- Before `ACTIVE`, `/me` and the login response contain the state alone, no account data.
- **Enforcement:** each auth dependency in `backend/src/doctorholiday/auth/dependencies.py` declares its allowed states next to its roles (`CurrentSession`: all three, `EnrollingSession`: `MFA_ENROLLMENT_REQUIRED` and `ACTIVE`, `ActiveUser` / `require_roles`: `ACTIVE`). `tests/test_authorization.py` compares every route with `x-session-states` in the contract, and `tests/db/test_permissions.py` calls every operation in all three states. A new endpoint therefore cannot forget the rule.
- **Which roles must enrol** is one constant, `MFA_REQUIRED_ROLES` in `backend/src/doctorholiday/auth/mfa.py`.

## TOTP

- RFC 6238 via `pyotp`: SHA-1, 6 digits, 30-second steps; the secret has 160 random bits (32 base32 characters). This is what common authenticator apps support. No TOTP code is written by hand (`auth/totp.py`).
- **Enrolment:** `POST /auth/mfa/enroll` asks for the current password again, in both enrolling states, like a password change: with a stolen session cookie alone an attacker could otherwise enrol their own authenticator, keep the recovery codes and, since the confirmation ends all other sessions, lock the owner out. Wrong passwords answer `403 REAUTHENTICATION_FAILED` and count towards the per-user re-authentication limit shared with password change and account deletion (`REAUTHENTICATION_USER`, BR-03; `429` while locked, before the password is checked). The confirming verify needs no password: its code can only come from the secret that the password-protected enroll returned. It returns the secret and an `otpauth://` URI exactly once (`Cache-Control: no-store`); the frontend draws the QR code locally and never sends the URI to a third party. MFA counts as enabled only after the first valid code. Enrolling again before that replaces the unconfirmed secret; with MFA enabled it answers `409 MFA_ALREADY_ENABLED`.
- **Clock and skew:** codes are checked against the database clock (one clock for sessions, rate limits and TOTP) and accepted for the current step and one step either side (±30 s). All three candidates are always computed and compared in constant time.
- **Replay protection:** `credentials.totp_last_step` stores the step of the last accepted code; a code whose step is not later is rejected (RFC 6238 §5.2). The confirmation code sets it too, so it cannot be replayed at the next login. The credential row is locked (`SELECT … FOR UPDATE`) for the whole check, so two concurrent requests with the same code cannot both succeed.
- Invalid, expired and reused codes all answer `400 INVALID_MFA_CODE`.

## Secret at rest

- `credentials.mfa_secret_enc` holds the secret encrypted with AES-256-GCM (`cryptography`'s `AESGCM`, `auth/secret_box.py`). Format: version byte `0x01`, a random 96-bit nonce per encryption, ciphertext and 128-bit tag.
- The key is `MFA_ENCRYPTION_KEY` (32 random bytes, base64url), validated at startup and kept in a Kubernetes Secret ([secrets.md](secrets.md)); it never sits in the database.
- The user ID is the associated data, so a ciphertext copied into another user's row does not decrypt.
- If decryption fails (e.g. the key was replaced), verify answers a generic `500`, logs the event without any value, and changes nothing. Rotating the key needs a re-encryption step; the version byte leaves room for it.
- A database dump therefore contains no usable TOTP secret (test `test_enrol_stores_only_ciphertext`).

## Recovery codes

- Confirming the enrolment returns ten codes `xxxxx-xxxxx` (base32 alphabet, ~50 bits each) exactly once (BR-07).
- Stored only as Argon2id hashes in `recovery_codes`, with the same parameters as passwords, so a leaked table cannot be checked cheaply.
- A recovery code replaces the TOTP code only while logging in (`MFA_PENDING`) and is marked used (`used_at`, guarded against a concurrent second use). It never confirms an enrolment.
- Lost device and codes: an admin resets the MFA (A25, BR-16). `STAFF`, `DOCTOR` and `ADMIN` must enrol again at the next login; a `PATIENT` logs in with the password alone and may enable MFA again (the offer appears again only if they never declined it).

## Rate limit

- Wrong TOTP and recovery codes are counted per user (scope `MFA_VERIFICATION_USER`, key = user ID, not the session, so a fresh login does not reset it): 5 within 15 minutes lock MFA verification for 15 minutes (BR-03; `MFA_MAX_FAILURES_PER_USER`, `MFA_FAILURE_WINDOW_MINUTES`, `MFA_LOCKOUT_MINUTES`).
- While locked, verify answers `429 RATE_LIMITED` with `Retry-After` before any code is checked, not even a correct one. A successful verification resets the counter. `409` answers do not count.
- With ±1 step, an attacker who knows the password has 3 of 10⁶ codes per guess and 5 guesses per 15 minutes.

## Audit and logging (BR-19)

| Event | Action | Outcome | `details` |
| --- | --- | --- | --- |
| Enrolment started | `MFA_ENROLLED` | `SUCCESS` | `stage: STARTED` |
| Enrolment confirmed (MFA enabled) | `MFA_ENROLLED` | `SUCCESS` | `stage: CONFIRMED` |
| Wrong confirmation code | `MFA_ENROLLED` | `FAILURE` | `reason: INVALID_CODE`, `method` |
| Enrol with MFA already enabled | `MFA_ENROLLED` | `FAILURE` | `reason: ALREADY_ENABLED` |
| Enrol with a wrong password | `MFA_ENROLLED` | `FAILURE` | `reason: WRONG_PASSWORD` |
| Login with TOTP | `MFA_VERIFIED` | `SUCCESS` | – |
| Login with a recovery code | `MFA_RECOVERY_CODE_USED` | `SUCCESS` | `remaining` |
| Wrong code at login | `MFA_VERIFIED` | `FAILURE` | `reason: INVALID_CODE`, `method: TOTP` or `RECOVERY_CODE` |
| Locked | `MFA_VERIFIED` (or `MFA_ENROLLED`) | `FAILURE` | `reason: RATE_LIMITED` |
| Nothing to verify | `MFA_VERIFIED` / `MFA_ENROLLED` | `FAILURE` | `reason: NOT_ENABLED` or `ALREADY_ENABLED` |

Every event carries the user as actor and target and the client IP. The secret, codes, recovery codes and the password never appear in an event, a log line or an error message (test `test_mfa_audit_and_logs_never_contain_secrets`). Declining the patient offer is logged but not audited: it changes no security state.

## Deployment

Sessions created before #21 never went through the login states: a `STAFF`, `DOCTOR` or `ADMIN` session would stay `ACTIVE` without MFA until its absolute timeout (up to 8 h). Migration `V007__end_practice_sessions_without_mfa.sql` deletes these sessions once, when #21 is deployed (test `test_migration_ends_practice_sessions_from_before_mfa`); their owners log in again and must enrol. Patient sessions and sessions of accounts with MFA stay.

## Residual risks

- **First enrolment trusts the password.** Whoever knows a staff password before its owner enrols can enrol their own authenticator. Invitations (#55) narrow this window: the invited person sets the password themselves and enrols at the first login, and a token is single use and valid for 72 hours. Seed data and role changes by an admin keep the window open.
- **TOTP is phishable in real time** (attack tree 1.1.2.2.1). A phishing-resistant factor (WebAuthn) is not planned.
- **Lost device and recovery codes of the last admin:** only a database intervention helps (roles-and-permissions.md, brief §5e).
- **Key loss:** without `MFA_ENCRYPTION_KEY` no TOTP secret can be decrypted; every MFA user then needs an admin reset.

## Code and tests

| Part | Code | Tests |
| --- | --- | --- |
| TOTP, secret box, recovery codes | `backend/src/doctorholiday/auth/totp.py`, `secret_box.py`, `recovery_codes.py` | `backend/tests/test_mfa_units.py` (fixed clock) |
| Login state, roles | `backend/src/doctorholiday/auth/mfa.py`, `api/auth.py::login` | `backend/tests/db/test_mfa.py` |
| Endpoints | `backend/src/doctorholiday/api/mfa.py`, `repositories/mfa.py` | `backend/tests/db/test_mfa.py` |
| Deployment of #21 | `backend/migrations/V007__end_practice_sessions_without_mfa.sql` | `backend/tests/db/test_mfa.py::test_migration_ends_practice_sessions_from_before_mfa` |
| Smoke test of the deployment | `scripts/smoke-test.sh` (the first admin enrols with a TOTP code before its role is read) | deploy job of the pipeline |
| Session-state rules | `backend/src/doctorholiday/auth/dependencies.py`, `auth/policy.py::route_states` | `backend/tests/test_authorization.py`, `backend/tests/db/test_permissions.py` |
| Rate limit | `backend/src/doctorholiday/auth/rate_limiting.py::mfa_verification_limit` | `backend/tests/db/test_mfa.py` (`…rate…`, `…lockout…`) |
