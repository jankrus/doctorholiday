# Local development and manual testing

How to run Doctor Holiday from source on your own machine (database, backend, frontend in the browser) and check
features by hand. The Kubernetes deployment (`make up`) is a separate path (#42); the automated checks are listed in
[AGENTS.md](../../AGENTS.md#run-tests-and-linters-locally).

**Keep it current:** a PR that adds or changes a user-visible feature adds or updates its section in
[Manual test scenarios](#5-manual-test-scenarios) (AGENTS.md rule 9). A PR that changes setup steps or ports
updates this guide too.

Contents: [1. Requirements](#1-requirements) · [2. One-time setup](#2-one-time-setup) ·
[3. Start the stack](#3-start-the-stack) · [4. Look into the database](#4-look-into-the-database) ·
[5. Manual test scenarios](#5-manual-test-scenarios) · [6. Troubleshooting](#6-troubleshooting)

## 1. Requirements

| Tool | Version | Check |
| :--- | :--- | :--- |
| Git | any recent | `git --version` |
| Docker with Compose v2 (Docker Desktop, OrbStack, or Docker Engine) | running | `docker compose version` |
| GNU make | 3.81+ | `make --version` |
| [uv](https://docs.astral.sh/uv/) | 0.12.23 to < 0.13 (`backend/pyproject.toml`) | `uv --version` |
| Node.js | 22.22.2+ (`engines` in `frontend/package.json`; `frontend/.nvmrc`) | `node --version` |
| openssl, curl | any | `openssl version`, `curl --version` |

uv installs Python 3.12 by itself. Supported systems: **macOS** and **Linux**. On **Windows**, use WSL 2: clone the
repository inside the WSL file system (not under `/mnt/c`), enable Docker Desktop's WSL integration and run every
command in the WSL shell; the Makefile and scripts need a POSIX shell. Git Bash and PowerShell do not work: among
other things, the generated secrets in `.secrets/` get CRLF line endings and the database passwords stop matching.

## 2. One-time setup

From the repository root:

```sh
make db-up                          # starts PostgreSQL on 127.0.0.1:5432; creates random DB passwords in .secrets/
(cd backend && make install)        # Python virtualenv from backend/uv.lock
(cd frontend && npm ci)             # Node modules from frontend/package-lock.json
cp backend/.env.example backend/.env
```

Fill in `backend/.env` (it is git-ignored; never commit it). This replaces the two `CHANGE_ME` values with the app
role's database password and a freshly generated key; it works with both GNU and BSD (macOS) `sed`:

```sh
cd backend
APP_PW=$(cat ../.secrets/db_app_password)
MFA_KEY=$(uv run --locked python -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')
sed -i.bak \
  -e "s#^DATABASE_URL=.*#DATABASE_URL=postgresql+psycopg://doctorholiday_app:${APP_PW}@localhost:5432/doctorholiday#" \
  -e "s#^MFA_ENCRYPTION_KEY=.*#MFA_ENCRYPTION_KEY=${MFA_KEY}#" \
  .env && rm .env.bak
cd ..
```

Optional, for [seed data](../../backend/README.md#seed-data) (one account per role): uncomment `SEED_DEV_DATA=true`
in `backend/.env` and set `SEED_PASSWORD` to a passphrase of 12+ characters that you can type at the login.

`.secrets/` survives `make db-reset`, so `backend/.env` stays valid after a reset. Only if you delete `.secrets/`
yourself do you have to run the snippet again.

## 3. Start the stack

Three terminals, all from the repository root:

| # | Command | Check |
| :- | :--- | :--- |
| 1 | `make db-up` (if not running yet) | `docker compose ps` shows `db` as `healthy` |
| 2 | `make -C backend run` | `curl -s http://localhost:8080/readyz` prints `{"status":"ready"}` |
| 3 | `cd frontend && API_PROXY_TARGET=http://localhost:8080 npm run dev` | `curl -i http://localhost:5173/api/v1/auth/me` answers `401` with a JSON body |

Then open **http://localhost:5173** (not `127.0.0.1:5173`, see [Troubleshooting](#6-troubleshooting)). The Vite dev
server forwards `/api` to the backend, so the browser sees one origin, as behind the ingress.

Without `API_PROXY_TARGET`, `npm run dev` answers `/api` with a **mock** that accepts any password and fakes
endpoints the backend does not have yet ([frontend/README.md](../../frontend/README.md#dev-server)). It is useful for
UI work, but it proves nothing about the backend. Use the real backend for anything security-related (status codes,
rate limits, roles).

### Pick a database state

| State | How | Use for |
| :--- | :--- | :--- |
| **Fresh**: no accounts, admin bootstrap still open | `make db-reset` | the first-admin bootstrap (#15), registration |
| **Seeded**: one account per role, working hours, two appointments | `make db-reset && make -C backend seed` | everything that needs `STAFF` or `DOCTOR` accounts |

`make db-reset` deletes all local data, including accounts, sessions and rate limit counters. The backend can keep
running; its pool reconnects.

### Accounts

- **Registration always creates a `PATIENT`** (BR-02).
- **The first successful login on a fresh database becomes `ADMIN`** (#15). On a seeded database the seeded
  `dev-admin@example.com` is the admin and nobody else is promoted.
- **`STAFF` and `DOCTOR`** accounts come from the seed data or from an invitation: the admin invites on the admin page (or `POST /api/v1/users/invitations`), the invited person accepts with the token (`POST /api/v1/auth/invitations/accept`, the frontend page of #179) and enrols MFA at the first login.
- After login the frontend sends each role to its start page: `PATIENT` → `/appointments`, `STAFF`/`DOCTOR` →
  `/staff`, `ADMIN` → `/admin`. The account menu at the top right (initials and name) holds "Abmelden".
- **`STAFF`, `DOCTOR` and `ADMIN` must use MFA** (#21): their first login, also of a seeded account or the
  bootstrapped admin, leads to `/mfa` for the enrolment (enter the password again, then the first code); later logins ask for a code. You need a TOTP app
  (Google Authenticator, Authy, 1Password, …), or print the current code in a terminal for the key the page shows
  under "Schlüssel manuell eingeben" (spaces may stay in):
  `cd backend && uv run --locked python -c 'import pyotp,sys; print(pyotp.TOTP(sys.argv[1].replace(" ","")).now())' '<KEY>'`.
  A `PATIENT` is offered MFA once after login and may decline it. Lost the device? `make db-reset` (local only).
- Use a private window (or a second browser) to be logged in as two accounts at once.

### Patient booking (#25)

Needs the **seeded** state: a fresh database has no doctors and no working hours, so nothing can be booked. Log in
as `dev-patient-1@example.com` (MFA offer: „Ohne zweiten Faktor fortfahren“). Things worth trying:

- **Book**: „Termin buchen“ → pick a day and time → reason → „Termin verbindlich buchen“. „Blutabnahme (nüchtern)“
  shows the fasting hint. A time inside the cancellation deadline shows an amber warning in the dialog.
- **Time just taken (409)**: open the dialog for a time in one window, book the same time as
  `dev-patient-2@example.com` in a private window, then confirm in the first one. The dialog says the time was
  just taken and the list reloads without it.
- **Overview**: „Meine Termine“ greets by the time of day, sums up open appointments (of 5), the next free time
  and the last visit, and lists the history (past and cancelled appointments) next to the upcoming ones.
- **Reschedule / cancel**: on „Meine Termine“. Both disappear inside the deadline (`cancellationDeadlineHours`,
  default 24) and the card says to contact the practice. A sixth open appointment is refused (BR-09). After a
  cancellation the toast „Ihr Termin am … wurde abgesagt.“ appears and the focus is on „Anstehende Termine“; an error
  of the cancel dialog stays inside the dialog.
- E-mail addresses need a real-looking domain such as `@example.com`; `.test` and `.localhost` are rejected.

### Testing the API with curl

The login response already contains the role. To call endpoints that need a session, copy the token from the
`Set-Cookie` header:

```sh
API=http://localhost:8080/api/v1/auth
PW='correct horse battery staple'
reg()   { curl -s -o /dev/null -w '%{http_code}\n' -H 'Content-Type: application/json' -d "{\"email\":\"$1\",\"password\":\"$PW\"$2}" "$API/register"; }
login() { curl -s -i -H 'Content-Type: application/json' -d "{\"email\":\"$1\",\"password\":\"${2:-$PW}\"}" "$API/login"; echo; }

reg a@example.com                     # 202
login a@example.com                   # 200, Set-Cookie: __Host-dh_session=<token>; body with "role"
curl -s -H 'Cookie: __Host-dh_session=<token>' "$API/me"
curl -s -X POST -o /dev/null -w '%{http_code}\n' -H 'Cookie: __Host-dh_session=<token>' "$API/logout"   # 204
```

### Everything in containers (`make dev`, #29)

If you only want to see the app (no hot reload), `make dev` builds the backend and the frontend images and starts
them with the database and a small edge proxy from `compose.yaml`:

```sh
make dev        # creates .secrets/ and the git-ignored .env (scripts/dev-env.sh), builds, starts, waits until healthy
make dev-down   # stops the containers, keeps the database
```

Open **http://localhost:8080**. The edge proxy (`infrastructure/compose/edge.conf`) plays the part of the ingress:
`/api` goes to the backend, everything else to the frontend, so the browser sees one origin as in the cluster. The
containers run with the flags of the cluster: non-root user, read-only root filesystem, `/tmp` as tmpfs, no
capabilities, `no-new-privileges`. There is no secret in `compose.yaml`: the backend reads `DATABASE_URL` and
`MFA_ENCRYPTION_KEY` from `.env` (template: `.env.example`; an existing `.env` is never overwritten, because the key
encrypts stored TOTP secrets). Only the edge port is published, on `127.0.0.1`. Set `APP_PORT` or `DB_PORT` if a
port is taken (Windows can reserve port 5432). The first account that registers becomes admin (BR-04). It is not the
cluster: use `make up` for that, and the sections above for development with hot reload.

## 4. Look into the database

```sh
docker compose exec -e PGPASSWORD="$(cat .secrets/db_superuser_password)" db \
  psql -h 127.0.0.1 -U postgres -d doctorholiday
```

Useful queries:

```sql
SELECT email, role, is_active FROM users ORDER BY created_at;
SELECT * FROM admin_bootstrap;
SELECT timestamp, action, outcome, actor_id, target, ip, details FROM audit_events ORDER BY timestamp DESC LIMIT 20;
SELECT user_id, state, created_at, last_seen_at FROM sessions;
```

This connects as the superuser; the backend itself only has the grants of `doctorholiday_app`
([backend/README.md](../../backend/README.md#database-roles)). Change data by hand only to set up a test (e.g.
deactivating an account), and reset afterwards.

## 5. Manual test scenarios

Each scenario lists the starting state, the steps and what you should see. Automated tests cover the same rules;
manual testing checks that the pieces work together in a real browser.

### Authentication (#14)

Start: any database state, real backend.

| # | Steps | Expected |
| :- | :--- | :--- |
| A1 | Register at `/register`, log in at `/login` | After registering, `/login` (no query string) shows the toast "Vielen Dank für Ihre Registrierung. Sie können sich jetzt anmelden.", which closes after about 5 s; reloading shows no toast. Login lands on the start page of the role; the header shows the account menu (initials and name or e-mail) with "Abmelden". |
| A2 | DevTools → Application/Storage → Cookies → `localhost:5173` | One cookie `__Host-dh_session`, `HttpOnly`, `Secure`, `SameSite=Strict`, `Path=/`, no expiry (session cookie). |
| A3 | Open the account menu at the top right, choose "Abmelden" | Back on `/login` (no query string) with the toast "Sie wurden abgemeldet."; the cookie is gone; going back to the start page asks for a login again. |
| A4 | Log in with a wrong password, then with an unknown e-mail | Both show "E-Mail-Adresse oder Passwort ist falsch." The API answers `401 INVALID_CREDENTIALS` for both, identical apart from the request ID. |
| A5 | Register an e-mail that already exists | Same success message as A1; nothing changes (no account enumeration). The old password still works. |
| A6 | Fail the login of one e-mail 5 times, then try the correct password | The 6th attempt shows "Zu viele Versuche. …" (`429`, header `Retry-After`) and the correct password is refused too, for 15 minutes. |
| A7 | Register with an 11-character password | The form shows "Bitte verwenden Sie mindestens 12 Zeichen." and sends nothing. The API rejects it too: `reg x@example.com` with `PW='short pass1'` gives `422`. 12 characters work. |
| A8 | Register with a common password, e.g. `passwordpassword` | API: `422 PASSWORD_TOO_COMMON`. The page shows the toast "Dieses Passwort ist zu häufig oder zu leicht zu erraten. Bitte wählen Sie ein anderes." ([#90](https://github.com/jankrus/doctorholiday/issues/90)), not the generic error |
| A9 | `docker compose exec … psql` (section 4): `SELECT action, outcome, details FROM audit_events ORDER BY timestamp DESC LIMIT 10;` | `USER_REGISTERED`, `LOGIN` (`SUCCESS`, or `FAILURE` with `reason`), `LOGOUT`; never an e-mail address or password. |

### Multi-factor authentication (#21)

Start: **seeded database** (`make db-reset && make -C backend seed`), real backend. Codes from the app or the
one-liner in [Accounts](#accounts). Design and rules: [mfa.md](../architecture/mfa.md).

| # | Steps | Expected |
| :- | :--- | :--- |
| M1 | Log in as `dev-staff@example.com` | `/mfa` "Zweiten Faktor einrichten"; nothing else works yet: `curl` with the cookie on `/api/v1/users` answers `403 MFA_REQUIRED`, `/me` shows only `{"state":"MFA_ENROLLMENT_REQUIRED"}`. |
| M2 | "Einrichtung starten", scan the QR code (or enter the key), enter the code | "Wiederherstellungscodes sichern" with ten codes `xxxxx-xxxxx`, shown once; after the checkbox and "Weiter" the staff page. The session cookie has a new value. |
| M3 | Log out, log in again, enter `000000` | Toast "Der Code ist ungültig oder abgelaufen."; the API answers `400 INVALID_MFA_CODE`. |
| M4 | Then "Wiederherstellungscode verwenden" with one of the codes from M2 | Staff page. Using the same code at the next login fails (`400`), another code works. |
| M5 | Log in once more with the current app code, log out, log in again within the same 30 s and enter the same code | The first login works; the second is rejected (replay protection). Wait for the next code. |
| M6 | Log in, enter 5 wrong codes, then the right one | The 6th attempt shows "Zu viele Versuche. …" (`429`, `Retry-After`), also with the right code, for 15 minutes; logging in again does not help. |
| M7 | Log in as `dev-patient-1@example.com` | "Konto zusätzlich schützen?"; "Ohne zweiten Faktor fortfahren" leads to `/appointments`, and the next login does not ask again (`/me` has no `mfaOfferPending`). "Zweiten Faktor einrichten" instead works like M2. |
| M8 | psql (section 4): `SELECT mfa_secret_enc FROM credentials WHERE mfa_enabled;` and `SELECT code_hash, used_at FROM recovery_codes LIMIT 3;` | Binary ciphertext, not the key from M2; recovery codes only as `$argon2id$…` hashes, the code of M4 with `used_at`. |
| M9 | `SELECT action, outcome, details FROM audit_events WHERE action::text LIKE 'MFA%';` | `MFA_ENROLLED` (`STARTED`, `CONFIRMED`), `MFA_VERIFIED` (`SUCCESS`, `FAILURE` with `reason` and `method`), `MFA_RECOVERY_CODE_USED` with `remaining`; never a key or code. |

### First-admin bootstrap (#15)

Start: **fresh database** (`make db-reset`, no seed) for B1 to B4, a reset before each of B2 to B4.

| # | Steps | Expected |
| :- | :--- | :--- |
| B1 | Register A and B. Log in as A, then as B (private window), then as A again | A lands on `/admin` ("Verwaltung"), B on `/appointments` (greeting „Guten Morgen/Tag/Abend“), A again on `/admin`. The login response and `/api/v1/auth/me` show `"role": "ADMIN"` for A right away. |
| B1 (DB) | Queries from section 4 | `admin_bootstrap`: `bootstrapped = t`, `admin_id` = A's id. `users`: A `ADMIN`, B `PATIENT`. Exactly one `ADMIN_BOOTSTRAPPED` event: actor and target A, your IP, `details` empty. |
| B2 | Register X, log in with a wrong password; then register Y and log in correctly | X's failed login changes nothing (`admin_bootstrap.bootstrapped = f`); Y becomes `ADMIN`. |
| B3 | Register X, fail 5 times, then the correct password (`429`); then register Y and log in | No admin after X; Y becomes `ADMIN`. |
| B4 | Register X, deactivate it in psql (`UPDATE users SET is_active = false WHERE email = '…';`), log in with the correct password; then register Y and log in | X gets `401` and is not promoted; Y becomes `ADMIN`. |
| B5 | `reg c@example.com ',"role":"ADMIN"'` (curl helpers above) | `422 VALIDATION_ERROR`, no account created; the same for `"role":"PATIENT"`. |
| B6 | Seeded database: register and log in a new account | Stays `PATIENT`; `admin_bootstrap.admin_id` stays the seeded admin. |

Two parallel first logins becoming admin at once cannot be reproduced reliably by hand (all local requests share one
IP and its rate limit counter, which already serialises them); `make test-db` covers it with
`test_concurrent_first_logins_promote_exactly_one`.

The first login of the new admin leads to the MFA enrolment (#21, like M1 and M2 above) and then to the `/setup` page (`setupRequired`, #175); the admin page (`/admin`, #177) lists and manages the accounts. Invitations (#55): invite a doctor, accept the token in a private window (no session), log in as the doctor: the MFA enrolment follows. To see appointments as admin, unlock access first (`POST /api/v1/admin/appointment-access` with a `purpose`, 30 minutes); without it the list answers `403 ACCESS_GRANT_REQUIRED`.

### Password reset with a code (#61, #78)

Start: seeded database (`make -C backend seed`), real backend. The scenario uses curl; in the frontend the same steps are
the "Passwort-Codes" tab of `dev-staff@example.com` (R1), the admin list's "Passwort-Code" button and the login page's
link "Mit dem Code der Praxis zurücksetzen" (`/forgot-password`, R2 to R5). The seeded accounts use `SEED_PASSWORD`, and
the new password is any other passphrase of 12+ characters.

| # | Steps | Expected |
| :- | :--- | :--- |
| R1 | Log in as `dev-staff@example.com` (copy the cookie as shown above), then `curl -s -X POST -H 'Content-Type: application/json' -H 'Cookie: __Host-dh_session=<token>' -d '{"email":"dev-patient-1@example.com"}' http://localhost:8080/api/v1/users/password-reset-codes` | `201` with `{"code":"xxxxx-xxxxx","expiresAt":…}`, 15 minutes ahead. The code appears only here. Asking for `dev-admin@example.com` or an unknown e-mail gives `404`. |
| R2 | Without a cookie: `curl -s -i -X POST -H 'Content-Type: application/json' -d '{"email":"dev-patient-1@example.com","code":"<code>","newPassword":"correct horse battery staple"}' http://localhost:8080/api/v1/auth/password-reset` | `204 No Content` with `Set-Cookie` that clears `__Host-dh_session`; nobody is logged in. |
| R3 | Log in as `dev-patient-1@example.com` with the old password, then with the new one | Old password: `401 INVALID_CREDENTIALS`. New password: `200`. Any session of that patient from before R2 is gone. |
| R4 | Repeat R2 with the same code | `400 INVALID_RESET_CODE`, the same body as for a wrong code or an unknown e-mail. |
| R5 | Issue a new code, then send a wrong one (`aaaaa-aaaaa`) 5 times, then the right one | Every wrong try is `400`; after the fifth, the right code fails too. Issue a new one to continue. |
| R6 | Send wrong codes for any e-mail from one machine until the answer is `429` (failures from R4 and R5 within the last 15 minutes count too; the limit is 10) | `429 RATE_LIMITED` with `Retry-After`, also for a correct code, for 15 minutes. |
| R7 | `SELECT action, outcome, details FROM audit_events WHERE action IN ('PASSWORD_RESET_CODE_ISSUED','PASSWORD_RESET') ORDER BY timestamp DESC LIMIT 10;` | `PASSWORD_RESET_CODE_ISSUED` with the staff account as actor; `PASSWORD_RESET` `SUCCESS` and `FAILURE` with `details.reason`; never a code, e-mail or password. |

A user with MFA keeps it: after a reset, the login with the new password answers `{"state": "MFA_PENDING"}` and asks for
the TOTP or a recovery code (also tested).

### Toasts (#72)

Start: any state; works with the real backend or the dev server's mock (`npm run dev` without `API_PROXY_TARGET`,
where the password `falsch` fails a login).

| # | Steps | Expected |
| :- | :--- | :--- |
| T1 | Log in with a wrong password, twice | One red toast bottom right "E-Mail-Adresse oder Passwort ist falsch."; the second attempt replaces it instead of adding one. It stays until closed. The form does not move when it appears. |
| T2 | After T1, log in correctly | The error toast is gone on the start page. |
| T3 | After T1, press F8, then Tab, then Escape | F8 moves the focus to the toasts, Tab to the toast, Escape closes it. The close button („Meldung schließen“) closes it too. |
| T4 | Log out, hover the toast for 10 s, then move the mouse away | The confirmation stays while hovered and closes about 5 s after the mouse leaves. |
| T5 | DevTools device mode, 360 px wide: repeat T1 | The toast spans the bottom edge and does not cover the „Anmelden“ button; scrolling down moves every link of the page above it. |
| T6 | Screen reader (VoiceOver: Cmd+F5): repeat T1 and log out | The error is read out at once, interrupting; the confirmation politely after the current output. |

## 6. Troubleshooting

Start with `curl -s http://localhost:8080/readyz`: `{"status":"ready"}` means backend and database are fine.

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| Every page or form shows "Etwas ist schiefgelaufen. Bitte versuchen Sie es erneut."; the backend terminal shows a long traceback; `/readyz` says `not_ready` | The backend cannot reach the database: DB not running, or `DATABASE_URL` in `backend/.env` has the wrong port or password. Port `55432` belongs to the throwaway database of `make test-db` and is never right here. | `docker compose ps`; `make db-up`; set `DATABASE_URL` again with the snippet in [section 2](#2-one-time-setup); restart the backend. |
| API calls through the dev server return `404` with an empty body; `curl localhost:8080/readyz` returns `404` | Another program listens on port 8080 (often bound to `127.0.0.1`, which wins over the backend's all-interfaces socket) | Find it: `lsof -nP -iTCP:8080 -sTCP:LISTEN` (macOS/Linux). Stop it, or run the backend elsewhere: `PORT=8081` in `backend/.env` and `API_PROXY_TARGET=http://localhost:8081`. |
| Login accepts any password; e-mails like `admin@…` behave specially | The dev server runs the mock | Restart it with `API_PROXY_TARGET=http://localhost:8080`. |
| `http://127.0.0.1:5173` refuses the connection | The dev server may listen on IPv6 `::1` only | Open `http://localhost:5173`. |
| The first login did not become `ADMIN` | The bootstrap is already used: an earlier login on this database, or seed data | `make db-reset` (without seeding) and log in first. |
| `429` / "Zu viele Versuche" during testing | All local requests come from one IP: 20 failed logins per 15 minutes (any account) or 10 registrations per 60 minutes lock it | Wait, or `make db-reset` (deletes the counters). For long manual sessions you may raise `REGISTRATION_MAX_PER_IP` / `LOGIN_MAX_FAILURES_PER_IP` in your own `backend/.env`; never in shared config. |
| `make db-up`: port 5432 is already allocated | A local PostgreSQL or another container uses it | `DB_PORT=5433 make db-up` and use `:5433` in `DATABASE_URL`. |
| The backend exits at start with `invalid configuration` | Missing or invalid variable in `backend/.env`; the log names the variables, never their values | Compare with `backend/.env.example`; every `CHANGE_ME` must be replaced. |
| `make -C backend seed` says `refused` | `SEED_DEV_DATA` is not `true`, `DATABASE_URL` is not local, or `SEED_PASSWORD` is too common | See [Seed data](../../backend/README.md#seed-data). |
| `uv` complains about its version | `backend/pyproject.toml` requires uv 0.12.23 to < 0.13 | `uv self update` or install a matching version. |
| „Termin buchen“ never shows a free time | No doctor has working hours: fresh database without seed data | `make db-reset && make -C backend seed`. |
| An app page has no data | Fresh database without seed data: no doctor, no appointments, no staff account | `make db-reset && make -C backend seed` (local only). In a cluster a doctor comes from an invitation (#55): the admin invites, the doctor accepts the token. |

**Network exposure:** the backend binds to `127.0.0.1` by default (`HOST`, [#91](https://github.com/jankrus/doctorholiday/issues/91)), so only your machine can reach port 8080; the container image sets `HOST=0.0.0.0`. Do not set `HOST=0.0.0.0` in `backend/.env` on a shared network, and never put real data into the local database. If the Vite proxy cannot reach the backend (`localhost` resolving to `::1` first), set `API_PROXY_TARGET=http://127.0.0.1:8080`.
