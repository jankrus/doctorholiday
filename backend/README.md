# backend

Python 3.12 + FastAPI REST API (ADR-001). Implemented in #11-#22.

`openapi.yaml` is the API contract (OpenAPI 3.1, #4) that backend and frontend implement against. Requirements and business rules behind it: [docs/architecture/requirements.md](../docs/architecture/requirements.md). Lint it with `npx @redocly/cli@2.60.0 lint openapi.yaml`.

## Tooling: uv

Dependencies, the virtualenv and the Python version are managed with **[uv](https://docs.astral.sh/uv/)**, see [ADR-002](../docs/architecture/adr/ADR-002-python-package-manager.md). Do not use `pip install` or hand-written `requirements.txt` files in this directory.

| File | Purpose |
| :--- | :--- |
| `pyproject.toml` | Direct dependencies, dev dependency group, ruff and pytest config, required uv version |
| `uv.lock` | Exact versions + hashes of all packages. Committed, never edited by hand |
| `.python-version` | Python 3.12 (uv downloads it if your system has another version) |
| `.env.example` | All environment variables with placeholders; copy to `.env` |

## Setup

To run database, backend and frontend together and test by hand, follow [docs/development/local-testing.md](../docs/development/local-testing.md); it includes a snippet that fills in `.env`. The steps for the backend alone:

1. Install uv in the version range from `[tool.uv] required-version` in `pyproject.toml` (currently 0.12.x):
   ```sh
   brew install uv                                     # macOS
   curl -LsSf https://astral.sh/uv/install.sh | sh     # Linux/macOS, see docs.astral.sh/uv
   uv --version
   ```
2. Create the virtualenv `.venv` with exactly the locked versions (also installs Python 3.12 if missing):
   ```sh
   cd backend
   make install            # = uv sync --locked
   ```
3. Configure the environment:
   ```sh
   cp .env.example .env    # .env is git-ignored; never commit it
   ```
   Replace every `CHANGE_ME`; the comments in `.env.example` show how to generate each secret. The app refuses to start with missing or invalid values.
4. Start the local PostgreSQL with the schema (from the repo root, see [Database](#database)) and put the app role's password from `.secrets/db_app_password` into `DATABASE_URL`:
   ```sh
   make db-up
   ```
5. Run the API on `http://localhost:8080`:
   ```sh
   make run                # = uv run --locked --env-file .env python -m doctorholiday
   curl -i localhost:8080/healthz
   ```

## Daily commands

Run from `backend/`; `make help` lists all targets. From the repo root, `make test` / `make lint` run the same checks.

| Task | Make | Plain uv |
| :--- | :--- | :--- |
| Install / update `.venv` from the lockfile | `make install` | `uv sync --locked` |
| Tests | `make test` | `uv run --locked pytest` |
| Security tests | `make test-security` in the repo root | Starts the throwaway database like `make test-db` and runs `pytest -m sr`: the tests that name the requirement (SR-01 to SR-11) they verify with `@pytest.mark.sr("SR-nn")` (#22). They are database tests and skip without a database, so `make test-security` in `backend/` stops with an error unless `TEST_DATABASE_URL` is set |
| Lint + format check | `make lint` | `uv run --locked ruff check . && uv run --locked ruff format --check .` |
| Auto-fix + format | `make format` | `uv run ruff check --fix . && uv run ruff format .` |
| Run the API | `make run` | `uv run --locked --env-file .env python -m doctorholiday` |
| Erase expired guest data (daily job, BR-24) | `make cleanup-guests` | `uv run --locked --env-file .env python -m doctorholiday.jobs.guest_cleanup` |

## Changing dependencies

```sh
uv add <package>          # runtime dependency
uv add --dev <package>    # test/lint tooling only, never shipped in the image
uv remove <package>
uv lock --upgrade-package <package>   # update one package within the allowed range
```

`[tool.uv]` sets `exclude-newer = "7 days"` (#96): uv resolves only versions that were published at least a week ago, so a freshly published malicious or broken release is not pulled in by `uv add` or `uv lock`. uv writes the span (`exclude-newer-span = "P7D"`) and a constant timestamp into `uv.lock`, so the lock does not change as time passes. A package younger than that is not found; wait, or choose the previous version. Each command updates `pyproject.toml` **and** `uv.lock`; commit both together. If `uv sync --locked` or `make test` fails with "The lockfile needs to be updated", someone changed `pyproject.toml` without re-locking: run `uv lock` and commit the result. Keep runtime dependencies minimal, because each one widens the SCA surface (Trivy, #33).

## Configuration

Read only from environment variables and validated at startup (`src/doctorholiday/config.py`). On an invalid configuration the process logs the variable names and reasons (never the values) and exits with code 1.

| Variable | Required | Format |
| :--- | :--- | :--- |
| `DATABASE_URL` | yes | `postgresql+psycopg://user:password@host:port/db` |
| `MFA_ENCRYPTION_KEY` | yes | 32 random bytes, base64url with padding (44 characters) |
| `ALLOWED_ORIGINS` | yes | comma-separated `http(s)://host[:port]` origins, no wildcard |
| `TRUSTED_PROXIES` | no (empty) | comma-separated IP addresses or CIDR ranges whose `X-Forwarded-For` is trusted for the client IP; no wildcard (a `/0` range is refused). Empty: no proxy is trusted, the client IP is the direct peer |
| `HOST` | no (`127.0.0.1`) | an IPv4 or IPv6 address to bind to. Loopback by default, so the API is not reachable from the network of a developer machine; `backend/Dockerfile` sets `HOST=0.0.0.0` because the pod network (NetworkPolicies, #41) is the boundary in the container |
| `PORT` | no (8080) | 1024-65535 |
| `LOG_LEVEL` | no (`INFO`) | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `SESSION_IDLE_TIMEOUT_MINUTES` | no (30) | 1-1440; a session ends after this long without a request |
| `SESSION_ABSOLUTE_TIMEOUT_MINUTES` | no (480) | 1-10080, at least the idle timeout; a session ends this long after the login |
| `SESSION_MFA_PENDING_TIMEOUT_MINUTES` | no (5) | 1-5; a login that still waits for its MFA code (`MFA_PENDING`) ends this long after the password |
| `LOGIN_MAX_FAILURES_PER_ACCOUNT` | no (5) | 1-100; failed logins per e-mail address within the window before it is locked |
| `LOGIN_MAX_FAILURES_PER_IP` | no (20) | 1-1000; failed logins per client IP within the window before it is locked |
| `LOGIN_FAILURE_WINDOW_MINUTES` | no (15) | 1-1440; how long failed logins are counted |
| `LOGIN_LOCKOUT_MINUTES` | no (15) | 1-1440; how long a locked e-mail or IP gets `429` |
| `REGISTRATION_MAX_PER_IP` | no (10) | 1-1000; registrations per client IP within the window before it is locked |
| `REGISTRATION_WINDOW_MINUTES` | no (60) | 1-1440; how long registrations are counted, and how long a locked IP gets `429` |
| `REAUTH_MAX_FAILURES_PER_USER` | no (5) | 1-100; wrong passwords per user at password change, account deletion and MFA enrolment together (one counter) within the window before it is locked |
| `REAUTH_WINDOW_MINUTES` | no (15) | 1-1440; how long wrong current passwords are counted |
| `REAUTH_LOCKOUT_MINUTES` | no (15) | 1-1440; how long a locked user gets `429` for password changes, account deletion and MFA enrolment |
| `MFA_MAX_FAILURES_PER_USER` | no (5) | 1-100; wrong MFA codes (TOTP or recovery) per user within the window before MFA verification is locked |
| `MFA_FAILURE_WINDOW_MINUTES` | no (15) | 1-1440; how long wrong MFA codes are counted |
| `MFA_LOCKOUT_MINUTES` | no (15) | 1-1440; how long a locked user gets `429` for MFA verification |
| `INVITATION_MAX_FAILURES_PER_IP` | no (10) | 1-1000; invalid invitation tokens per client IP within the window before the IP is locked (#77) |
| `INVITATION_FAILURE_WINDOW_MINUTES` | no (15) | 1-1440; how long invalid invitation tokens are counted |
| `INVITATION_LOCKOUT_MINUTES` | no (15) | 1-1440; how long a locked IP gets `429` for invitation acceptance |
| `PASSWORD_RESET_MAX_FAILURES_PER_IP` | no (10) | 1-1000; failed redemptions of a password reset code per client IP within the window before it is locked |
| `PASSWORD_RESET_WINDOW_MINUTES` | no (15) | 1-1440; how long failed redemptions are counted |
| `PASSWORD_RESET_LOCKOUT_MINUTES` | no (15) | 1-1440; how long a locked IP gets `429` for password resets |

There is no session signing key: session tokens are random and only their SHA-256 hash is stored, and CSRF protection is an `Origin` / `Sec-Fetch-Site` check, so nothing is signed (#59). A required secret needs a documented consumer (`MFA_ENCRYPTION_KEY`: TOTP secrets, #21; `DATABASE_URL`: the database).

## Code layout

```
src/doctorholiday/
  __main__.py     entry point: config, logging, uvicorn (SIGTERM = graceful shutdown)
  main.py         create_app(): FastAPI app, middleware, routers
  config.py       Settings from environment variables
  errors.py       error responses in the contract's Error shape, exception handlers
  validation.py   RequestModel, shared field types, rejection of unknown query parameters
  logs.py         JSON logging to stdout, redaction of sensitive fields
  middleware.py   request ID (X-Request-Id), access log, generic 500, body size and JSON checks
  db.py           SQLAlchemy engine, per-request transaction (DbSession), readiness check
  models.py       ORM models mirroring the migrated schema, enums
  scheduling.py   available times from working hours, absences and bookings (BR-23), no DB access
  repositories/   data access layer: the only code that builds queries
  auth/           passwords (Argon2id), session tokens and cookie, CurrentSession/ActiveUser,
                  require_roles (RBAC per route), policy.py (default deny at startup),
                  rate limiting (rate_limiting.py), reset_codes.py (reset code generation and hashing)
  api/common.py   client IP, pagination, UTC timestamps, camelCase request/response base models
  api/responses.py  response bodies shared by the routers (DoctorRef, Appointment, ...)
  api/health.py   GET /healthz, GET /readyz
  api/auth.py     POST /api/v1/auth/register, /login, /logout, /password, /password-reset, /account/delete, GET /api/v1/auth/me
  api/directory.py  GET /api/v1/doctors, GET and PUT /api/v1/settings
  api/schedule.py   working hours, absences, doctor schedule, availability
  api/appointments.py  book, cancel, reschedule, own and all appointments
  api/users.py    user management for the admin: list, role, deactivate, reactivate, MFA reset; issue password reset codes (staff and admin)
  jobs/           one-off commands run on a schedule (guest_cleanup.py)
tests/            pytest; tests/db/ needs a database (`make test-db`)
  contract.py     checks responses against openapi.yaml (see Contract tests)
```

Conventions for new code:

- **Synchronous data access** ([ADR-003](../docs/architecture/adr/ADR-003-synchronous-data-access.md)): endpoints that use the database or other blocking code are `def`, not `async def`.
- **Data access:** see [Data access layer](#data-access-layer).
- **Logging:** use `logging.getLogger(__name__)` and pass data via `extra={...}`. Every line is JSON on stdout with the `requestId` of the current request. Never log passwords, session IDs, tokens, MFA secrets or request bodies. Fields with such names are redacted, but that is a safety net, not a licence.
- **Request ID:** every response carries a fresh UUID in `X-Request-Id`, also available as `request.state.request_id` (used in the `requestId` of every error body). Client-supplied IDs are ignored.
- **Files:** the container runs with a read-only root filesystem. Write nothing to disk; if unavoidable, only below `/tmp`.
- **Errors** (#13): raise `ApiError(status, ErrorCode.X, "generic message")`; the handler in `errors.py` answers with `{"error": {"code", "message", "requestId"}}`. Raising rolls back the request transaction, so an endpoint that must keep its writes (e.g. the audit event of a failed login) returns `error_response(...)` instead. Every other error gets the same shape, a generic message and `X-Request-Id` = `requestId`:

  | Cause | Answer | Where |
  | :--- | :--- | :--- |
  | Invalid JSON, schema violation, unknown body field or query parameter | `422 VALIDATION_ERROR` | `errors.py`, `validation.py` |
  | Body over 16 KiB (`MAX_BODY_BYTES`) | `413 PAYLOAD_TOO_LARGE` | `RequestBodyMiddleware` |
  | Non-empty body that is not `application/json` | `415 UNSUPPORTED_MEDIA_TYPE` | `RequestBodyMiddleware` |
  | Unknown path / unsupported method | `404 NOT_FOUND` / `405 METHOD_NOT_ALLOWED` with `Allow` | `errors.py` |
  | `DataConflictError` not caught by the endpoint | `409 TIME_ALREADY_BOOKED` or `409 CONFLICT` | `errors.py` |
  | Any other exception | `500 INTERNAL_ERROR`; traceback in the log (`unhandled exception`) | `RequestContextMiddleware` |

  Responses never contain the submitted values, parser messages, the framework's `detail`, stack traces or file paths; the validation log has field locations and error types only. The `500` is answered in `RequestContextMiddleware`, not by an exception handler, because Starlette runs those outside every middleware, so the response would lack `X-Request-Id`. New error codes go into `ErrorCode` in `openapi.yaml` first; `tests/test_errors.py` fails otherwise.
- **Validation** (#13, SR-03): request bodies subclass `RequestModel` (`extra="forbid"`) and use the field types in `validation.py` (`Email`, `Password`, `NewPassword`, `DisplayName`) or give every string and every list a `max_length`. Query parameters a route does not declare are rejected. `tests/test_validation.py` fails for any route whose body, path, query, header or cookie parameters are unbounded or whose body is not a `RequestModel`, and for any endpoint that reads the raw body (`request.json()` etc.). E-mail addresses are trimmed and lowercased, display names trimmed; passwords are never changed.
- **No API docs at runtime:** `/docs`, `/redoc` and `/openapi.json` are disabled; the contract is `openapi.yaml`.
- **Authorisation:** an endpoint takes `user: Annotated[User, Depends(require_roles(...))]` with the roles of its `x-roles`; other roles get `403 FORBIDDEN`. Object-level checks ("own only") are done in the endpoint against the session's user, and a foreign object answers `404` like an unknown one. **Every authorisation denial is audited** as `ACCESS_DENIED` (BR-19, #100): outcome `DENIED`, the caller as actor, the client IP, `details.operationId` and, except for a plain role denial, `details.reason` (values from `auth.dependencies.DenialReason`); the target is `<type>:<uuid>` where one is named. The denials: `403 FORBIDDEN` of `require_roles`; `403 MFA_REQUIRED` (`reason: MFA_REQUIRED`); `403 ACCESS_GRANT_REQUIRED` (`ACCESS_GRANT_REQUIRED`, target the appointment when one is cancelled); a patient booking for someone else (`403 FORBIDDEN`, `BOOK_FOR_OTHERS`); the admin re-checks `NOT_ADMIN` and `OWN_ACCOUNT` (see [User management](#user-management)); and the `404` of an own-only check (a patient's appointments, a doctor's own schedule and absences) with `FOREIGN_OBJECT` for someone else's object and `UNKNOWN_OBJECT` for an ID that does not exist, target the requested ID. Both `404`s answer identically and both write an event, so neither is slower and IDs still cannot be probed, but the log tells an IDOR attempt from a typo. A patient's ownership is checked before the appointment is locked (`FOR UPDATE`), so a foreign appointment that the practice holds locked does not answer late; for a doctor's schedule every existing account (of any role or status) counts as foreign. Denied requests are bounded only by the ingress limit per client IP, so a logged-in user can grow the audit table; accepted for the demo (TH-30). For a role that may reach every object (staff, admin) an unknown ID is a plain `404` and no denial. No request body, e-mail or guest data reaches an event. **How:** a denial is raised as `AccessDeniedError` (`hidden_object(...)` for the `404`s), and its exception handler `audit_access_denied` writes the event in a short transaction of its own once the request transaction has been rolled back and its connection returned to the pool. So the event survives the rollback while every other write of the request is undone (one event per denied request; the session's activity refresh in `_authenticate` is committed on its own before the endpoint runs, as for every request), and a denied request never holds two database connections at once: a flood of denied requests can neither exhaust the pool nor lose the events (tested with more parallel denials than the pool holds). If the event cannot be written, the failure is logged and the request is still denied. The exception handler was chosen over a `deny(...)` helper that commits on a second session at the point of denial, which would hold two connections per denied request. **Default deny:** `create_app` calls `auth.policy.enforce_default_deny`, so the app does not start if a route has no authorisation dependency (`require_roles`, `ActiveUser`, `CurrentSession`, `reject_session` or `public` for probes). `tests/test_authorization.py` checks that the roles each route lets through equal `x-roles` in `openapi.yaml`, `tests/db/test_permissions.py` is the role × endpoint matrix, `tests/db/test_idor.py` the IDOR test between two patients and `tests/db/test_access_denied.py` the audit of the denials. A new route needs a rule and an entry in the contract before it can start.
- **Responses** with camelCase fields subclass `ResponseModel` (`api/common.py`) and are built by field name; timestamps are `UtcDatetime`, so they are UTC with `Z` whatever the database session's time zone is. Optional fields are left out of the JSON with `response_model_exclude_none=True`.

## Authentication

Register, login, logout and `/me` with a server-side session (ADR-001, BR-01 to BR-05), TOTP multi-factor authentication (#21, design in [docs/architecture/mfa.md](../docs/architecture/mfa.md)), rate limiting with temporary lockout, the first-admin bootstrap (#15) and the acceptance of invitations (#55). Still missing: password reset (#61). Temporary shortcuts are marked `MVP-TEMP` in the code and in `openapi.yaml`.

- **Session states and MFA** (BR-05, #21): after a correct password, `login` creates the session as `MFA_PENDING` (MFA enabled; ends 5 minutes after the password at the latest), `MFA_ENROLLMENT_REQUIRED` (`STAFF`, `DOCTOR`, `ADMIN` without MFA, `auth/mfa.py::MFA_REQUIRED_ROLES`) or `ACTIVE`. `POST /api/v1/auth/mfa/enroll` (A05) asks for the current password again (re-authentication limit shared with password change and account deletion) and returns a new TOTP secret and `otpauth://` URI once; `POST /api/v1/auth/mfa/verify` (A04) confirms the enrolment with the first code (ten recovery codes, once) or completes a login with a TOTP or recovery code, and rotates the session token. Confirming the enrolment ends every other session of the user and keeps the absolute expiry of the login; migration V007 ends practice sessions from before #21. The secret is stored AES-256-GCM-encrypted with `MFA_ENCRYPTION_KEY`, recovery codes as Argon2id hashes, and `totp_last_step` rejects reused codes. Patients are offered MFA once (`mfaOfferPending`) and may decline it (`POST /api/v1/auth/mfa/decline`, A36, BR-26). Details: [docs/architecture/mfa.md](../docs/architecture/mfa.md).
- **Practice setup (A20, #175):** the settings are one row (BR-18) that the migration creates with defaults and with `updated_by_id` empty. `GET /auth/me` and the login answer return `setupRequired: true` for an `ADMIN` while it is empty, so the frontend shows the setup page; the first `PUT /api/v1/settings` of any admin fills it and the field is gone for everyone. No other role ever sees it.

How it works:

- **Passwords** are hashed with Argon2id (`argon2-cffi`, RFC 9106 low-memory parameters) and are 12-128 characters, not trimmed (BR-01). They are `SecretStr` in the request models, so they never appear in a repr or traceback.
- **Common passwords** are rejected at registration with `422 PASSWORD_TOO_COMMON` (BR-01, NIST SP 800-63B): `auth/common_passwords.txt.gz` holds 46,825 casefolded entries of 12-128 characters from the NCSC top 100,000 and the xato.net top 1,000,000 (SecLists, MIT licence, pinned commit and SHA-256). Rebuild it with `python3 -I scripts/build-common-passwords.py`; the output is byte-for-byte reproducible. It is gzipped so secret scanners do not report random-looking entries as leaked keys. Passwords containing the service name (`doctorholiday`, ignoring spaces, hyphens, dots and underscores) or the account's e-mail address are rejected too. The check runs after the rate limit, so rejected attempts still count, and before the e-mail lookup, so it reveals no accounts. Password change and password reset use `is_common_password` too; invitation acceptance will when it is built.
- **Sessions:** login creates a token with `secrets.token_urlsafe(32)` (256 bits); `sessions.token_hash` holds only its SHA-256. The cookie is `__Host-dh_session=<token>; HttpOnly; Secure; SameSite=Strict; Path=/`, without `Max-Age`, so it ends with the browser session. Every request checks the idle and the absolute timeout against the database clock and refreshes `last_seen_at` in the same `UPDATE`, in a short transaction of its own that is committed at once: held until the request ends, that row lock could deadlock with an admin action deleting the user's sessions (#18). A request that fails afterwards still counts as activity. Logout deletes the row and clears the cookie. Several sessions per user (devices) are allowed.
- **Session fixation:** the token is always new. A cookie sent along with a login is never adopted, and the session it names (if it timed out) is deleted. Register and login with a valid session answer `403 FORBIDDEN`.
- **No account enumeration:** register always answers `202` without body; for a taken e-mail nothing is created, but the password is still hashed so the response takes as long (BR-02). Login answers the same `401 INVALID_CREDENTIALS` for an unknown e-mail, a wrong password and a deactivated account, and checks unknown e-mails against a dummy hash (BR-03).
- **Rate limiting and lockout** (BR-03; `auth/rate_limiting.py`, table `rate_limits`): a `Limit` allows a number of counted attempts per key (client IP, e-mail or user) within a window; the attempt that reaches it locks the key for the lockout time, and every request with that key answers `429 RATE_LIMITED` with `Retry-After` before doing the protected work. After a lockout ends, attempts still inside the window lock again at once. Counters live in the database (across restarts and pods), keyed by scope and the SHA-256 of the key, compared with the database clock and row-locked for the rest of the request, so parallel requests cannot overshoot a limit. Expired counters of a scope are deleted by later requests of that scope. An endpoint creates a `RateLimiter` with its limits before the protected work, answers `429` if `retry_after()` says so, and calls `count()` for each attempt that counts. Implemented so far:
  - **Login:** failed logins are counted per e-mail address and per client IP (IPv6: per /64). 5 failures per e-mail or 20 per IP within 15 minutes lock that key for 15 minutes; meanwhile every login with it answers `429 RATE_LIMITED` with `Retry-After`, without checking the password, so not even the right one gets through. The IP limit is higher because a practice or household shares one IP behind NAT. Every failure cause counts (unknown e-mail, wrong password, deactivated account), and unknown e-mails get a counter too, so a lockout reveals no accounts. A successful login resets the e-mail counter, never the IP counter, so a known account cannot reset the IP limit between guesses. Trade-off: anyone can lock an account for 15 minutes with 5 wrong passwords; the values are configurable (see [Configuration](#configuration)).
  - **Registration:** every request counts per client IP, whatever the e-mail, so the limit reveals no accounts either: 10 within 60 minutes, then the IP is locked for 60 minutes. A locked request is answered before the password is hashed, so a flood costs no Argon2id time.
  - **Re-authentication (password change, account deletion, MFA enrolment):** wrong current passwords are counted per user: 5 within 15 minutes lock that user's re-authentication for 15 minutes (`REAUTHENTICATION_USER`). A locked user gets `429 RATE_LIMITED` before the password is checked; a correct password resets the counter. Account deletion (A24) uses the same limit and the same counter, so alternating between the two endpoints does not double the guesses.
  - **MFA verification** (#76): wrong TOTP and recovery codes are counted per user (`MFA_VERIFICATION_USER`, the user ID, not the session, so a new login does not reset it): 5 within 15 minutes lock that user's MFA verification for 15 minutes. A locked user gets `429 RATE_LIMITED` before any code is checked; a successful verification resets the counter.
  - **Invitation acceptance** (#77): invalid tokens (`400 INVALID_INVITATION`) are counted per client IP (`INVITATION_ACCEPTANCE_IP`, IPv6 per /64): 10 within 15 minutes lock that IP for 15 minutes. A locked request is `429` before the token is looked up or a password hashed, also for a valid token, and audited as `INVITATION_ACCEPTED` `FAILURE` with `reason: RATE_LIMITED`. `409` and `422` need a valid token, are not counted and hash no password (the e-mail is checked before the hash); a success does not reset the counter (it is per IP, like the login IP counter). Tokens are 256 bits, so guessing is infeasible; the limit bounds floods (a valid request costs an Argon2id hash) and makes probing visible.
  - **Password reset (A35):** failed redemptions of a reset code are counted per client IP, whatever the e-mail: 10 within 15 minutes lock the IP for 15 minutes (`PASSWORD_RESET_IP`, #78). A locked IP gets `429 RATE_LIMITED` before the e-mail or the code is looked at, so it learns nothing, not even whether a code was right. Unknown and known e-mails count the same, so the limit reveals no accounts. A success does not reset the counter, like at login. Limits per IP are the only ones here; the code itself dies after 5 failed attempts (see [Password reset](#password-reset-with-a-practice-issued-code)).
- **Password change** (`POST /api/v1/auth/password`, A23, FR-08; #66): only in an `ACTIVE` session of the caller's own account. The current password is verified against the Argon2id hash first (wrong: `403 REAUTHENTICATION_FAILED`, counted by the re-authentication limit above); then the new password must pass the registration policy (`422 VALIDATION_ERROR` for length, `422 PASSWORD_TOO_COMMON` for common passwords). In one transaction an open password reset code is revoked, the hash and `password_changed_at` are replaced, all other sessions of the user are deleted and the current session gets a new token, so a session fixed or stolen before the change is useless (BR-05, BR-15). The answer is `204` with the new `Set-Cookie`. Success, a wrong current password and a locked attempt are audited as `PASSWORD_CHANGED` (BR-19) without any password or hash.
- **Registration** always creates a `PATIENT` (BR-02); a `role` field is rejected with `422 VALIDATION_ERROR` like any unknown field. `STAFF`, `DOCTOR` and further `ADMIN` accounts come from invitations (below) or, locally, from the [seed data](#seed-data).
- **Accept an invitation** (`POST /api/v1/auth/invitations/accept`, A02, FR-02, BR-14; #55): only without a session (`403` otherwise), body `token` and `password` only (`role`, `email` or any other field: `422`). Creates the account with e-mail, role and display name **from the invitation** and answers `201` without body; it does not log in, and the first login lands in `MFA_ENROLLMENT_REQUIRED` (#21). Unknown, used, replaced, expired tokens and tokens whose inviting admin is no longer an active admin all get the same `400 INVALID_INVITATION`; the audit event keeps the reason (`UNKNOWN`, `USED`, `REVOKED`, `EXPIRED`, `INVITER_INACTIVE`). If the e-mail got an account meanwhile (e.g. a patient registration), `409 CONFLICT` and the invitation stays unused: patient and staff identities stay separate. The password follows the registration rules (`422 PASSWORD_TOO_COMMON`). Locks: the inviter's `users` row `FOR SHARE`, then the invitation `FOR UPDATE` (`invitations.lock_for_acceptance`), the same order as creating an invitation (admins, then the e-mail's invitations), so a concurrent re-invitation cannot deadlock, a concurrent demotion of the inviter is seen or waits, and one token creates one account.
- **First-admin bootstrap** (exam brief §4, BR-04; `repositories/admin_bootstrap.py`): the first login that passes every check (rate limit, password, active account) while `admin_bootstrap` says no admin exists promotes that account to `ADMIN`, in the login transaction and before the session is created, so the login response and `/me` already show the new role. The row is locked with `SELECT … FOR UPDATE`, so of parallel first logins exactly one is promoted; once it is set, logins only read it. A failed, inactive or rate-limited login never bootstraps. A database reset re-arms it. The new admin's session starts in `MFA_ENROLLMENT_REQUIRED`, so MFA is enrolled before anything else (#21).
- **Who is calling:** `CurrentSession` (any session state, for `/me`, `/logout` and MFA verify), `EnrollingSession` (`MFA_ENROLLMENT_REQUIRED` or `ACTIVE`, for MFA enroll) and `ActiveUser` (`ACTIVE` sessions only, else `403 MFA_REQUIRED`) in `auth/dependencies.py`; each declares its allowed session states, and a test compares them with `x-session-states` in `openapi.yaml`. They resolve cookie → hash → session → active user and answer `401 UNAUTHENTICATED` otherwise. New endpoints that need a login take `user: ActiveUser`. A deactivated user's sessions stop working immediately.
- **Audit:** `USER_REGISTERED`, `LOGIN` (`SUCCESS`/`FAILURE` with `details.reason`), `LOGOUT`, `ADMIN_BOOTSTRAPPED` (the promoted account as actor and target), `MFA_ENROLLED`, `MFA_VERIFIED`, `MFA_RECOVERY_CODE_USED` (table in [mfa.md](../docs/architecture/mfa.md#audit-and-logging-br-19); never a secret or code), `INVITATION_ACCEPTED` (success: the new user as actor and target, `details.invitationId` and `role`; failure: target `invitation:<id>` if known, `details.reason`; never the token), with the user as target and the client IP; never an e-mail address. A rate-limited request is audited as `LOGIN` or `USER_REGISTERED` `FAILURE` with `reason: RATE_LIMITED`; the start of a lockout is logged as a warning. The IP is the direct peer; behind the ingress that is the proxy until forwarded headers are handled (#75), and until then all clients share one IP counter.
- Responses with session data send `Cache-Control: no-store`.
- E-mail addresses are validated with `email-validator`, which rejects special-use domains such as `.test` or `.localhost`; use e.g. `@example.com` for test accounts.

## User management

Admin endpoints of #18 in `api/users.py` (tag `users`, `ADMIN` only, `ACTIVE` session), plus account deletion in `api/auth.py`. Rules: BR-13, BR-15, BR-16 and the role assignment rules in [roles-and-permissions.md](../docs/architecture/roles-and-permissions.md#role-assignment-rules). Invitations (A16) are below. Password reset codes (A34) are issued here too, by `STAFF` as well; see [Password reset](#password-reset-with-a-practice-issued-code).

- **List users** (`GET /api/v1/users`, A15): filters `role` and `isActive`, paginated (BR-20), oldest first, `Cache-Control: no-store`. Deleted accounts are left out. `mfaEnabled` is read as that single column of `credentials`; password hash, MFA secret and recovery codes are never loaded.
- **Change role** (`PATCH /api/v1/users/{id}/role`, A17): only to `STAFF`, `DOCTOR` or `ADMIN` (`PATIENT` or any other value: `422`). A `PATIENT` target answers `409 ROLE_CHANGE_NOT_ALLOWED`, the role it already has `409 CONFLICT`. A deactivated account can get another role. Demoting or deactivating an admin also revokes the admin's open invitations (#55).
- **Deactivate / reactivate** (`POST /api/v1/users/{id}/deactivate` / `reactivate`, A18, A33): deactivating an inactive or reactivating an active account answers `409 CONFLICT`. Reactivation restores the login with the previous role, password and MFA, but no session. Deactivation also deletes an open password reset code, so a reactivation does not bring it back. Demoting or deactivating an admin also revokes the admin's open invitations (#55).
- **Last admin:** demoting or deactivating the last active admin answers `409 LAST_ADMIN`. Role change, deactivation, reactivation and MFA reset first lock the rows of all active admins (`users.lock_active_admins`, ordered by ID), then the target, in the transaction of the change; this one lock order for all four means they cannot deadlock each other. A concurrent request waits and then re-reads the rows, so an admin removed meanwhile no longer counts and two requests can never remove the last admin (tested with two transactions and through the API). An admin may demote or deactivate their own account while another active admin remains; they are logged out (cookie cleared).
- **Caller re-checked under the lock:** `require_roles` checks the caller's role when the request starts, without a lock. Once it holds the admin locks, each of the four changes checks that the caller is still among the active admins; an admin demoted or deactivated while their request waited gets `403 FORBIDDEN` (audited as `ACCESS_DENIED` with `reason: NOT_ADMIN`) and changes nothing.
- **Reset MFA** (`POST /api/v1/users/{id}/mfa/reset`, A25): deletes the TOTP secret (also an unconfirmed one), `totp_last_step` and the recovery codes; the password stays. Not for the own account (`403 FORBIDDEN`, audited as `ACCESS_DENIED` with `reason: OWN_ACCOUNT`); without MFA data `409 MFA_NOT_ENABLED`. Staff roles must enrol again at the next login once #21 enforces it.
- **Sessions:** role change, deactivation and MFA reset delete every session of the target at once.
- **Invite** (`POST /api/v1/users/invitations`, A16, FR-22, BR-14; #55): body `email`, `role` (`STAFF`, `DOCTOR`, `ADMIN`; anything else `422`) and `displayName`. Answers `201` with `token` (32 random bytes, base64url) and `expiresAt` (72 hours, database clock), `Cache-Control: no-store`; the token is shown only here and stored only as its SHA-256 hash. An e-mail that has an account (any role, also deactivated) is `409 CONFLICT`. A new invitation replaces the open one of the e-mail (`revoked_at`, V008), so a lost token or a wrong role is fixed by inviting again; the partial unique index `invitations_one_open_per_email` keeps at most one open, and a concurrent invitation that loses answers `409`. The caller is re-checked under the admin locks like the changes above. Audit `INVITATION_CREATED` with target `invitation:<id>` and `details.role`, `details.replaced` (number of revoked invitations); refusals with `details.reason` (`EMAIL_TAKEN`, `OPEN_INVITATION_RACE`). Never the token or the e-mail.
- **Delete own account** (`POST /api/v1/auth/account/delete`, A24): `PATIENT` only, with the password (`403 REAUTHENTICATION_FAILED`, rate limited with the password change). In one transaction, under the patient's row lock: future `BOOKED` appointments are cancelled (each audited as `APPOINTMENT_CANCELLED` with `reason: ACCOUNT_DELETED`), e-mail and display name erased, `credentials` row, recovery codes and an open password reset code deleted, the account deactivated and marked deleted, all sessions deleted; the answer clears the cookie. Past appointments keep the pseudonymous ID and show `patient.deleted: true`. A deleted account is `404` for A17, A18, A25 and A33.
- **Audit:** `ROLE_CHANGED` (`details.oldRole`/`newRole`), `USER_DEACTIVATED`, `USER_REACTIVATED`, `MFA_RESET`, `ACCOUNT_DELETED`, with the user as target. A refusal by a business rule is the same action with `FAILURE` and `details.reason` (the error code, `WRONG_PASSWORD` or `RATE_LIMITED`); these are returned, not raised, so the event is kept. Unknown IDs (`404`) are not audited.

## Password reset with a practice-issued code

Password reset without e-mail (BR-25, FR-37 to FR-39, [#61](https://github.com/jankrus/doctorholiday/issues/61), limit [#78](https://github.com/jankrus/doctorholiday/issues/78)); design in [docs/superpowers/specs/2026-12-15-password-reset-codes-design.md](../docs/superpowers/specs/2026-12-15-password-reset-codes-design.md). Code primitives in `auth/reset_codes.py`, persistence in `repositories/reset_codes.py` (table `password_reset_codes`, no migration needed), endpoints in `api/users.py` (A34) and `api/auth.py` (A35).

- **Issue a code** (`POST /api/v1/users/password-reset-codes`, A34): `STAFF` for active `PATIENT` accounts, `ADMIN` for any active account except their own (`403 FORBIDDEN`, audited as `ACCESS_DENIED` with `reason: OWN_ACCOUNT`, so a stolen admin session cannot take over the admin's own account; it can still issue codes for other accounts, admins included, see TH-05). Everything else (unknown e-mail, deactivated or deleted account, staff asking for a non-patient) answers `404`, so staff cannot probe other staff accounts. The caller is re-checked under a lock: admins through the admin locks above, staff by locking their own row before the target's, so a staff member deactivated or demoted while the request waits gets `403 FORBIDDEN` (audited as `ACCESS_DENIED` with `reason: NOT_STAFF`) and no code. The identity check before issuing is an organisational measure of the practice, not code (see TH-89 in the [threat model](../docs/threat-model/stride.md)). The answer is `201` with `code` and `expiresAt`, `Cache-Control: no-store`; this is the only time the code is shown.
- **The code:** `xxxxx-xxxxx`, 10 characters of the lowercase base32 alphabet (`a-z`, `2-7`), about 50 bits from `secrets` (CSPRNG). Only an Argon2id hash is stored (the password hasher), never the code. It is valid 15 minutes (database clock), usable once, and dead after 5 failed attempts. Anyone who knows the e-mail can spend these attempts and so kill a fresh code; the practice then issues a new one (accepted, TH-89). Deactivation, a password change and account deletion revoke an open code. A user has at most one unused code: a new one replaces it (partial unique index; the issue locks the user row, so two parallel issues cannot hit the index). Used codes stay as a record.
- **Redeem a code** (`POST /api/v1/auth/password-reset`, A35, `ANONYMOUS` only; a request with a valid session gets `403`): body `email`, `code`, `newPassword`. A code in the wrong format (uppercase, spaces) is `422` and not counted as an attempt; the client should trim and lowercase what the user types (frontend: [#62](https://github.com/jankrus/doctorholiday/issues/62)). The row of the code is locked (`FOR UPDATE`), so two parallel redemptions of one code succeed only once.
- **One generic failure:** unknown e-mail, no code, expired, used, too many attempts, wrong code and deactivated account all answer the same `400 INVALID_RESET_CODE` (identical body except `requestId`), after exactly one Argon2id verification (against the stored hash if a usable code exists, otherwise against a dummy hash), so the answer reveals no account and the time hardly does: the database work differs a little (no code lookup for an unknown e-mail, a counter update for a wrong code), which is small next to the Argon2id verification and would need many samples, while the per-IP limit allows 10 failures per 15 minutes. The real reason is only in the audit event (`details.reason`: `UNKNOWN_ACCOUNT`, `NO_CODE`, `EXPIRED`, `ATTEMPTS_EXCEEDED`, `WRONG_CODE`, `INACTIVE`, `RATE_LIMITED`). Failures are returned, not raised, so the counters and the event are committed.
- **Password policy:** only after a valid code, the new password must pass the registration policy; a common password answers `422 PASSWORD_TOO_COMMON` and the code stays usable, so only the holder of a valid code learns anything about the policy.
- **Success:** in one transaction the password hash is replaced, the code is used up and all sessions of the user are deleted. The answer is `204` with `Cache-Control: no-store` and an expired session cookie; it does **not** log in. MFA data is left untouched, so a user with MFA still needs a TOTP or recovery code at the next login (`MFA_PENDING`, BR-25); if the device is lost too, an admin resets the MFA (A25).
- **Rate limit:** 10 failed redemptions per client IP within 15 minutes, 15 minutes locked (see [Authentication](#authentication) and [Configuration](#configuration)).
- **Audit:** `PASSWORD_RESET_CODE_ISSUED` (issuer as actor, user as target) and `PASSWORD_RESET` (`SUCCESS` with the user as actor and target; `FAILURE` with `details.reason`, target only if the e-mail belongs to an account). Neither the code, the e-mail nor a password is logged or audited (tested).
- **Tests** (`tests/db/test_password_reset.py`, run by `make test-db`): issue rules per role, a staff caller deactivated or demoted while waiting, replacement and concurrency of issue and redemption, revocation by deactivation, password change and account deletion, expiry, attempt limit, identical failures with one Argon2 verification each, sessions ended without login, MFA data untouched, the per-IP limit with its lockout end, and that no secret reaches logs, audit or responses. Still open: the test that a user with MFA lands in `MFA_PENDING` after a reset follows once MFA ([#21](https://github.com/jankrus/doctorholiday/issues/21), PR #207) is merged; today only the untouched MFA data is tested.

## HTTP hardening

Implemented in #19 as ASGI middleware (`middleware.py`, order in `main.py`):

- **CSRF:** `SameSite=Strict` on the session cookie plus `CsrfMiddleware`. Every request except `GET`, `HEAD` and `OPTIONS` is answered with `403 FORBIDDEN` unless it comes from an allowed origin. If `Origin` is present it must equal one of `ALLOWED_ORIGINS` exactly (`null` and look-alikes are rejected); without `Origin`, `Sec-Fetch-Site` must be `same-origin` or `none`. Requests with neither header do not come from a browser, so no ambient cookie can be abused; they still need a valid session. Chosen over a token because browsers always send one of the two headers on cross-site writes, and it needs no extra state or frontend change. In development the Vite dev server origin (`http://localhost:5173`) is in `ALLOWED_ORIGINS` of `.env.example`.
- **CORS:** disabled. The frontend and the API share one origin via the ingress, so no response carries `Access-Control-*` headers and a browser rejects cross-origin reads and preflighted requests. `ALLOWED_ORIGINS` is the list for the CSRF check only.
- **Security headers** on every response, also errors (`SecurityHeadersMiddleware`): `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `Strict-Transport-Security: max-age=31536000; includeSubDomains` (also set by the ingress; browsers ignore it over plain HTTP) and `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`.
- **Client IP behind the ingress** (#75, BR-03, BR-19): `api/common.py::client_ip` is the one place that decides which address the rate limits and the audit log use. Without `TRUSTED_PROXIES` (the default) it is the direct peer and `X-Forwarded-For` is ignored. If the peer is in `TRUSTED_PROXIES`, the client is the **right-most** address in `X-Forwarded-For` that is not itself a trusted proxy; the left-most entries are whatever the client claimed and never decide. A malformed entry makes the backend use the peer. The trust chain: Traefik does not trust a client-sent `X-Forwarded-For` (no `forwardedHeaders` option in `infrastructure/kind/traefik.yaml`, checked against the pinned `traefik:v3.7.17`: it replaces the header and `X-Real-Ip` with the address it saw) and the NetworkPolicy `backend-allow-ingress-controller` lets only Traefik reach the backend, so only the ingress can send a trusted header. In the cluster `TRUSTED_PROXIES` is the pod network (ConfigMap `backend-config`). In local kind on Docker Desktop the ingress may see one NAT address for every browser, so the per-IP limits then still act as one shared limit; that is a property of the port mapping, not of the backend.

Check on a running API (the cluster uses `-k` for the self-signed certificate):

```sh
curl -I http://localhost:8080/healthz
curl -i -X POST -H 'Origin: https://evil.example.org' http://localhost:8080/api/v1/auth/logout   # 403
```

## Schedule and appointments

The schedule, availability and appointment API of #17 (`api/schedule.py`, `api/appointments.py`, `api/directory.py`), as specified in `openapi.yaml` and BR-08 to BR-12, BR-22 to BR-24 of [requirements.md](../docs/architecture/requirements.md).

| Operation | Roles (`x-roles`) | Own only |
| :--- | :--- | :--- |
| `GET /doctors`, `GET /settings`, `GET /availability` | all four | – |
| `PUT /settings` (practice name, cancellation deadline, appointment length) | `ADMIN` | – |
| `PUT /doctors/{id}/working-hours`, `GET /doctors/{id}/schedule`, `POST /absences`, `DELETE /absences/{id}` | `STAFF`, `DOCTOR`, `ADMIN` | `DOCTOR`: only their own ID, else `404` |
| `POST /appointments` | `PATIENT`, `STAFF` | `PATIENT` books for themselves only (`403` if naming anyone) |
| `GET /appointments/me` | `PATIENT` | always the session's user |
| `GET /appointments` | `STAFF`, `DOCTOR`, `ADMIN` (TBAC grant) | – |
| `POST /appointments/{id}/cancel` | all four, `ADMIN` with TBAC grant | `PATIENT`: only `patient_id == user.id`, else `404` |
| `POST /appointments/{id}/reschedule` | `PATIENT`, `STAFF`, `DOCTOR` | as cancel |

- **Availability is computed, never stored** (`scheduling.py`, BR-23). Working hours are local times in `Europe/Berlin` and converted to UTC per date, so DST changes are handled; each entry is cut into steps of `appointmentMinutes` (shorter remainders dropped); a start is available if it is in the future, at most 365 days ahead and overlaps neither an absence nor a booked appointment. `from`/`to` are required and at most 31 days apart (`422`).
- **Booking and rescheduling** accept only an offered start time (`409 TIME_NOT_AVAILABLE`: outside the working hours, not on a step, absent, past or too far ahead). An overlap with another booked appointment is left to the exclusion constraint, which answers `409 TIME_ALREADY_BOOKED`, for concurrent requests too: of two simultaneous bookings of one time exactly one gets `201`. The server sets `endsAt = startsAt + appointmentMinutes`.
- **Limits** are checked in the transaction of the write, under a lock: 5 open (booked, not started) appointments per patient or guest phone (`409 APPOINTMENT_LIMIT_REACHED`), 100 absences per doctor that have not ended (`409 CONFLICT`), 5 working-hours entries per weekday (`422`). Absences are rejected while booked appointments fall into them (`409 ABSENCE_HAS_APPOINTMENTS`).
- **Lock order** (no deadlocks): the patient's `users` row (re-checked under the lock: a patient deactivated or deleted meanwhile answers `404`, BR-13) or, for guests, a transaction advisory lock on the phone number; then the appointment (`FOR UPDATE`); then the doctor's `users` row. Absences and working hours lock only the doctor. Availability checks run after the doctor's lock, so a concurrent absence is either seen or waits.
- **Cancellation and rescheduling** (BR-11, BR-22) only for booked appointments that have not started (`409 APPOINTMENT_NOT_CANCELLABLE` / `APPOINTMENT_NOT_RESCHEDULABLE`); a `PATIENT` only until `cancellationDeadlineHours` before the start (`409 CANCELLATION_DEADLINE_PASSED`), the practice until the start. Rescheduling keeps ID, patient and reason; if the new time is taken, nothing changes.
- **Data minimisation:** a `PATIENT` never gets `patient` or `guest` in a response. The practice sees the patient (`deleted: true` without e-mail and name after an account deletion) or the guest until its data is erased. `reason` is an enum, no free text (BR-10).
- **TBAC** (BR-17): `ADMIN` reaches appointment data (A10, A12) only with an active grant in `admin_access_grants`, else `403 ACCESS_GRANT_REQUIRED`; each access is audited as `APPOINTMENT_DATA_ACCESSED` with the grant ID. The check runs on every request against the database clock.
- **Grant** (`POST /api/v1/admin/appointment-access`, A19, FR-26; `api/admin.py`, #55): body `purpose` (`SUPPORT_REQUEST`, `INCIDENT_RESPONSE`, `DATA_SUBJECT_REQUEST`, `AUDIT`). Locks the admin's own `users` row (`users.lock_active_admin`, `FOR NO KEY UPDATE`) and re-checks under it that the caller is still an active admin (`403` otherwise); two requests of one admin then run one after the other and the second answers `409 ACCESS_GRANT_ACTIVE` instead of a deadlock on `admin_access_grants_no_overlap` (#74). `201` with `id`, `purpose`, `createdAt`, `expiresAt` (30 minutes, database clock). `GET /auth/me` shows `appointmentAccessUntil` while a grant is active. Audit `APPOINTMENT_ACCESS_GRANTED` (target the grant, `details.purpose`; a refusal with `reason: ACCESS_GRANT_ACTIVE`).
- **Expiry** (BR-17): `access_grants.log_expired` writes `APPOINTMENT_ACCESS_EXPIRED` (actor the admin, target the grant, no IP, `details.expiresAt`) for up to 100 expired grants per call and sets `expiry_logged_at`; `FOR UPDATE SKIP LOCKED` makes each event exactly once, also across pods. There is no job: `GET /auth/me` (called on every page load), A19, A10 and A12 run it. On a refused request the event is rolled back and written by the next one; the event's timestamp is when it was written, `details.expiresAt` when the grant ended.
- **Audit:** `WORKING_HOURS_CHANGED` (target the doctor, `details.entries`), `ABSENCE_CREATED`, `ABSENCE_DELETED`, `APPOINTMENT_BOOKED`, `APPOINTMENT_CANCELLED`, `APPOINTMENT_RESCHEDULED` (`details`: old and new start, old and new doctor if changed). Targets are IDs only; guest name and phone never reach the audit log or the logs (BR-19, BR-24). Denials are audited as `ACCESS_DENIED` (see *Authorisation*): roles, `403 ACCESS_GRANT_REQUIRED`, a patient booking for someone else and the `404` of a foreign or unknown appointment, schedule or absence behind an own-only check.
- **Reading the audit log** (`GET /api/v1/audit-events`, A21, FR-28; #20): `ADMIN` only, newest first, filters `action`, `actorId`, `outcome`, `from` (inclusive) and `to` (exclusive), paginated (BR-20), `Cache-Control: no-store`. The response has the contract's fields only; the `details` column is never returned. Events are written where the action happens (`repositories.audit.record_event`, in the request's transaction); the application's database role can only `SELECT` and `INSERT` on `audit_events`. User management writes `ROLE_CHANGED`, `USER_DEACTIVATED`, `USER_REACTIVATED`, `MFA_RESET` and `ACCOUNT_DELETED` (see [User management](#user-management)); authorisation denials are `ACCESS_DENIED`, written in a transaction of their own after the rollback (see *Authorisation*); the events of the login lockouts are the `LOGIN` failures with `details.reason`.
- **Guest data cleanup** (BR-24): `python -m doctorholiday.jobs.guest_cleanup` (`make cleanup-guests`) erases guest name and phone 30 days after the appointment ended or was cancelled and sets `guest_erased_at`. It is idempotent, uses the backend's database role and reads only `DATABASE_URL` and `LOG_LEVEL` (no other secrets, AGENTS.md rule 6). It must run once a day: locally by hand or cron; in the cluster the CronJob `guest-cleanup` runs it at 03:00 Europe/Berlin with the backend image and the backend's security context ([`infrastructure/k8s/guest-cleanup.yaml`](../infrastructure/k8s/guest-cleanup.yaml), #99; run it once by hand with `kubectl create job --from=cronjob/guest-cleanup`, see [infrastructure/k8s/README.md](../infrastructure/k8s/README.md#guest-data-cleanup-br-24)).

### Contract tests

`tests/contract.py` checks every response the database tests receive (`client_as` fixture, and the auth tests) against `openapi.yaml`: the status must be declared for the operation (or apply to every path), the body must match the schema, a declared `Cache-Control: no-store` must be sent. Response objects are treated as closed (`unevaluatedProperties: false`), so a field the contract does not declare, e.g. guest data in a patient's view, fails the test, and timestamps must be UTC with `Z`. `tests/test_contract.py` checks that every route is an operation of the contract with the same `operationId`, request body fields and query parameters. `tests/db/test_permissions.py` generates the role × endpoint matrix of the operations above from `x-roles`.

## Database

PostgreSQL 16 schema as defined in [docs/architecture/database.md](../docs/architecture/database.md) (#12).

### Data access layer

- **The migrations own the schema.** `models.py` mirrors the tables for SQLAlchemy and is never used to create or alter them. A new column needs a migration *and* the model change; `tests/db/test_schema.py` fails if the two drift apart (columns, nullability, defaults, foreign keys).
- **One transaction per request.** An endpoint that needs the database takes `session: DbSession`. The transaction is committed when the endpoint returns and rolled back on any exception; repositories never commit. The commit runs before the response is sent (`Depends(..., scope="function")`), so a failed commit is never answered with a success status.
- **Queries only in `repositories/`**, built with SQLAlchemy (bound parameters, AGENTS.md rule 4). No `text()` with values spliced in, no f-strings with SQL. `make sast-sql` (repo root) checks `src/` for SQL built from strings with the project's Semgrep rule (`.semgrep/raw-sql.yml`); ruff's `S608` checks the same while linting.
- **The database is the final guard for conflicts.** Overlapping bookings (`appointments_no_overlap`) and duplicate e-mails (`users_email_key`) are rejected by constraints, also for concurrent requests. Repositories run such inserts in a SAVEPOINT and raise a `DataConflictError` subclass (`TimeAlreadyBookedError`, `EmailAlreadyRegisteredError`), which the API maps to 409. A check before the insert is for user feedback only. Writes that depend on a doctor's schedule or bookings first lock the doctor's `users` row (`users.get_active_doctor(lock=True)`, `FOR NO KEY UPDATE` until the transaction ends), so they run one after the other per doctor: without it, concurrent conflicting inserts wait for each other's uncommitted rows and PostgreSQL aborts one with a deadlock error instead of the constraint violation (#74). The lock order is fixed, see [Schedule and appointments](#schedule-and-appointments). TBAC grants take the same per-owner lock on the admin's row (A19), and invitations rely on the partial unique index `invitations_one_open_per_email` (#55).
- **Database errors carry personal data.** The message and `DETAIL` of an `IntegrityError` contain the offending values (e.g. an e-mail address or the whole row). Never return them, and never log `str(exc)`; log the constraint name (`db.violated_constraint`) instead (rule 3, #13).
- **No ORM relationships.** Every read is an explicit query and nothing loads lazily; in particular no attribute leads from a `User` to its `Credential`, which only the auth module reads.

### Database tests

```sh
make test-db    # from the repo root
```

Starts a throwaway PostgreSQL (compose project `doctorholiday-test`, port 55432, override with `TEST_DB_PORT`), applies the migrations with the same `migrate.sh`, runs the whole backend suite with `TEST_DATABASE_URL` pointing at it as `doctorholiday_app`, and deletes the database afterwards. Running as the app role means the tests also check its grants. `make test` without a database skips `tests/db/`.

Each test runs in a transaction that is rolled back. The concurrency tests in `test_concurrent_booking.py` commit for real from several connections, which is fine because the database is thrown away.

### Local database

```sh
make db-up      # start PostgreSQL on 127.0.0.1:5432 and apply the migrations
make db-down    # stop it, keep the data
make db-reset   # delete the data and rebuild from the migrations
```

`make db-up` creates random passwords in `.secrets/` (git-ignored) on first use. The backend connects as `doctorholiday_app` with the password from `.secrets/db_app_password`; set `DB_PORT` to use another host port.

The container (`compose.yaml`) runs `postgres:16-alpine`, pinned by digest, as UID 70 with a read-only root filesystem, no capabilities and `no-new-privileges`. The port is published on `127.0.0.1` only, and every connection, including the local socket, needs a SCRAM-SHA-256 password.

### Seed data

```sh
make -C backend seed   # after make db-up; needs SEED_DEV_DATA=true and SEED_PASSWORD in backend/.env
```

For local development only (#12). Creates `dev-admin@example.com`, `dev-staff@example.com`, `dev-doctor-1@example.com`, `dev-doctor-2@example.com`, `dev-patient-1@example.com` and `dev-patient-2@example.com`, all with the password from `SEED_PASSWORD`. The doctors get working hours Monday to Friday 08:00-12:00 and 14:00-17:00, and each patient one booked appointment next week. The seeded admin is recorded in `admin_bootstrap`, so the first-login bootstrap (#15) promotes no one else; the practice setup stays pending. It is the quick way to get `STAFF` and `DOCTOR` accounts locally; otherwise the admin invites them (A16, A02): registration always creates a `PATIENT`. No account has MFA: the admin, staff and doctors enrol a TOTP app at their first login (#21; [local testing](../docs/development/local-testing.md#accounts)).

Guards (`doctorholiday/seed.py`): it is a one-off command, never part of the app's startup; it refuses to run unless `SEED_DEV_DATA=true` and `DATABASE_URL` points at `localhost`, `127.0.0.1` or `::1`, so it cannot run against the cluster database; `SEED_PASSWORD` must pass the registration policy (BR-01) and is never printed. Seeding twice changes nothing. To start over: `make db-reset` (repo root), then seed again.

### Migrations

Plain SQL files in [`migrations/`](migrations), named `V<nnn>__<name>.sql` and applied in order by [`infrastructure/postgres/migrate.sh`](../infrastructure/postgres/migrate.sh). It runs as a separate one-off command, not at backend startup: the `migrate` service in `compose.yaml` (run by `make db-up` and `docker compose up`), later a Kubernetes Job with the same script and image (#39). The backend therefore never needs DDL rights.

- Each file runs in one transaction together with its row in `schema_migrations` (version, SHA-256, time); a failing file leaves nothing behind.
- Re-runs skip applied files, so the command is idempotent.
- A file that was changed after it was applied stops the run. Never edit an applied migration; add a new one.
- A migration that creates a table also grants the application role its privileges on it.

### Database roles

| Role | Created by | Rights |
| --- | --- | --- |
| `postgres` | image (first start) | Superuser. Only used by `infrastructure/postgres/init/00-roles.sh` on the first start; nothing connects with it afterwards. |
| `doctorholiday_owner` | `00-roles.sh` | Owns the database and schema `public`, runs the migrations. Not a superuser, cannot create roles or databases; `citext` and `btree_gist` are trusted extensions it may install. |
| `doctorholiday_app` | `00-roles.sh` | Used by the running backend. `CONNECT` on the database, `USAGE` on `public`, no `CREATE`, no DDL, no `TRUNCATE`, and only the table privileges below ([`V004__app_grants.sql`](migrations/V004__app_grants.sql)). |

`PUBLIC` has no rights on the database or schema `public`. Table privileges of `doctorholiday_app`:

| Table | Privileges | Why not more |
| --- | --- | --- |
| `users`, `appointments`, `invitations`, `admin_access_grants` | `SELECT, INSERT, UPDATE` | Never deleted (BR-11, BR-13); expired invitations and grants stay as history. |
| `credentials`, `sessions`, `recovery_codes`, `password_reset_codes`, `working_hours`, `rate_limits` | `SELECT, INSERT, UPDATE, DELETE` | Rows are deleted by logout, account deletion, MFA reset, a new schedule, a successful login or the expiry of a rate limit counter. |
| `absences` | `SELECT, INSERT, DELETE` | Absences are created and deleted, never changed (A14, A31). |
| `practice_settings`, `admin_bootstrap` | `SELECT, UPDATE` | Single rows created by the migration; the app cannot add or remove them. |
| `audit_events` | `SELECT, INSERT` | Append-only, the application cannot rewrite the audit log (BR-19). |
| `schema_migrations` | none | Owned by the migration role. |

## Container image

`backend/Dockerfile` builds the image (issue #28). Multi-stage: `uv sync --locked --no-build` installs the hash-locked wheels into a venv, the runtime stage copies only the venv. The image runs as UID 10001 on port 8080, with a read-only root filesystem and no capabilities. Base images are pinned by digest; why `python:3.12-alpine`: [deviations.md](../docs/report/deviations.md) D-03.

```sh
docker build -t doctorholiday-backend backend --build-arg VERSION="$(cat VERSION.txt)" --build-arg REVISION="$(git rev-parse HEAD)"
docker run --rm --read-only --tmpfs /tmp --user 10001 --cap-drop ALL --security-opt no-new-privileges -p 127.0.0.1:8080:8080 --env-file backend/.env doctorholiday-backend
```

Configuration only comes from environment variables (`.env.example`); the image contains no secrets. The migrations are not part of the image, they run from `make db-up` locally and as a Job in the cluster (#39).
