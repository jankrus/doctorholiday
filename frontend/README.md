# frontend

React 19 + TypeScript SPA built with Vite into static assets, served by nginx-unprivileged (#28).
Libraries and versions: [ADR-001](../docs/architecture/adr/ADR-001-tech-stack.md) and
[ADR-004](../docs/architecture/adr/ADR-004-frontend-libraries.md) (Radix Themes, React Router 8, `openapi-fetch`).

## Setup

Requires Node.js 22.22.2+ (`engines` in `package.json`; React Router 8 needs 22.22, jsdom 31 22.22.2; `.nvmrc` selects it for nvm). Install exactly what the
lockfile pins:

```sh
npm ci
```

**Adding or updating a dependency by hand** (`npm install <package>`): check that the version is at least seven days old
(`npm view <package> time`). The pipeline cannot enforce it: `min-release-age` needs npm 11.10, Node 22 ships npm 10, which
accepts the setting and silently ignores it (deviations.md, "Scanner exceptions"). Dependabot already waits seven days
(`.github/dependabot.yml`), and `npm ci` installs exactly what the lockfile pins.

## Commands

| Task                               | Command                                                          |
| :--------------------------------- | :--------------------------------------------------------------- |
| Dev server (http://localhost:5173) | `npm run dev` (mock API, see [Dev server](#dev-server))          |
| Production build to `dist/`        | `npm run build` (type check + Vite)                              |
| Lint and format check              | `npm run lint`                                                   |
| Format                             | `npm run format`                                                 |
| Unit tests                         | `npm test`                                                       |
| Regenerate API types               | `npm run gen:api` (after every change to `backend/openapi.yaml`) |

## Dev server

### Without a backend (default)

`npm run dev` starts a mock API inside the dev server ([`dev-mock-api.ts`](dev-mock-api.ts)), so all pages can be
viewed and the auth and booking flows clicked through. It answers the session, login, registration, logout, MFA and
settings endpoints and, for patients, the doctors list, availability and their own appointments (book, cancel,
reschedule); other API calls get `500`. The e-mail address used to log in picks the flow (any password works, except
`falsch`):

| E-mail                                          | Flow                                                                 |
| :---------------------------------------------- | :------------------------------------------------------------------- |
| any other address (e.g. a newly registered one) | patient; MFA offer until this address accepts or declines it (BR-26) |
| `mfa@…`                                         | MFA code required (every code works except `000000`)                 |
| `staff@…`, `doctor@…`, `admin@…`                | MFA enrolment first; the first admin then sees `/setup`              |
| `limit@…`                                       | `429` too many attempts                                              |

Mock patients are called „Erika Mustermann“ and have a few past and cancelled appointments, so the overview's
history and tiles have content. The mock keeps its state in memory per e-mail address, like the backend does per account; restarting the dev
server resets it.

For the patient pages the mock has two doctors with working hours Monday to Friday, 08:00-12:00 and 14:00-17:00
(one of them not on Wednesdays) and a few appointments: one inside the 24-hour change deadline, one with a fasting
blood test, one booked by the practice, a past one and one cancelled by the practice. Booking a time at minute 45
(e.g. 08:45) answers `409 TIME_ALREADY_BOOKED`, as if another patient had been faster, and the time disappears from
the list. Switching the session via `/__mock/session` resets the appointments.

The staff page (`/staff`, #176) works against the same mock: the working hours of a doctor can be changed and saved,
absences can be added and removed (one of doctor 2 is there from the start), and the patient pages then offer only
the times that remain. `?as=DOCTOR` is doctor 1 and sees only their own plan; `?as=STAFF` can choose. An absence over a
booked appointment answers `409 ABSENCE_HAS_APPOINTMENTS`, overlapping ranges `409 WORKING_HOURS_OVERLAP`.

The practice appointment pages (`/staff/appointments`, #178, #212) use the same appointments: besides the patient's own
ones there are appointments of a second patient (`max@example.test`), two guests and a deleted account, which only
`?as=STAFF` and `?as=DOCTOR` see (the patient's own view never contains `patient` or `guest`). Staff book for
`patient@example.test`, `max@example.test` or any address that has booked as a patient itself, by e-mail (another address
answers `404`) or for a guest with an E.164 phone number; both or neither answer `422`. A patient signed in with any
other address books and sees their own appointments like `patient@example.test`. Staff and doctors cancel and move
until the start, without the patient's deadline. An admin gets `403 ACCESS_GRANT_REQUIRED` for the list (no
time-limited grant in the mock).

The admin page (`/admin`, #177) has 26 accounts in the mock (the admin, a staff member, two doctors of which one is
deactivated, 22 patients), so the filters and the paging have something to do. An invitation shows a random token once
and nothing is sent; an address that is already known answers `409 CONFLICT`. A role change of a patient answers
`409 ROLE_CHANGE_NOT_ALLOWED`, demoting or deactivating the only active admin `409 LAST_ADMIN`, as the backend does
(#18). Switching the session resets the accounts, except the open invitations and the accounts made by accepting one
(#179, below).

Accepting an invitation (`/invitation`, #179) works against the mock: make an invitation on the admin page, switch to
`?as=none` (the token survives the switch) and enter the token shown there once, then switch back to `?as=ADMIN`:
the new account is in the list, and its address can no longer be invited; a second use and any other token
answer the same `400 INVALID_INVITATION`, the fixed token `Demo-Token-` followed by zeros `409 CONFLICT`, a password
under 12 characters `422`, `passwordpassword` `422 PASSWORD_TOO_COMMON`. The real backend (#55) is not built yet and
answers 404.

The audit log (`/admin/audit`, #226) has 30 events of the last two weeks in the mock, one of them an anonymous failed
login, and every role change, deactivation, reactivation, invitation and MFA reset made in the mock adds one, done by
the signed-in admin. The MFA reset answers `409 MFA_NOT_ENABLED` for an account without a second factor (the patients)
and `403` for the own account; after a reset the account shows no second factor any more. Switching the session resets
the log.

The account page (`/account`, #65) works against the mock too: as a patient, the current password `falsch` answers
`403 REAUTHENTICATION_FAILED` for the password change and for the deletion of the account, a new password under 12
characters `422` and `passwordpassword` `422 PASSWORD_TOO_COMMON`. A deletion ends the session and leads to `/login`.
A patient without a second factor sets it up on `/account/mfa` (#65): the password `falsch` answers
`403 REAUTHENTICATION_FAILED`, every code is accepted except `000000`, and the account shows "aktiv" afterwards.

The password reset (#62) works against the mock too: on `/forgot-password` the code `abcde-23456` is the valid one for
every address, any other well-formed code answers the same `400 INVALID_RESET_CODE`, the address `limit@example.test`
`429`, a new password under 12 characters `422` and `passwordpassword` `422 PASSWORD_TOO_COMMON`. `?as=STAFF` opens
`/staff/reset-codes` and issues a random code for the patient addresses of the admin list (`patientin.nr.1@example.test`
and so on; any other address is `404`); `?as=ADMIN` has a "Passwort-Code" button on every other active account (the own
account answers `403`, so it has none). The real backend has the two endpoints since #61; the three ways in (the link on the login page, the `Passwort-Codes`
tab, the admin button) can be switched off with `PASSWORD_RESET_ENABLED` in `src/features.ts` (on by default), the
pages themselves can then still be opened by their URL.

To jump to a state directly, open one of these URLs; it redirects to the matching start page:

| URL                                                             | Session                    |
| :-------------------------------------------------------------- | :------------------------- |
| `/__mock/session?as=none`                                       | none (default)             |
| `/__mock/session?as=PATIENT` (or `STAFF`, `DOCTOR`, `ADMIN`)    | logged in with that role   |
| `/__mock/session?as=PATIENT_MFA_OFFER`                          | patient, MFA offer pending |
| `/__mock/session?as=ADMIN_SETUP`                                | admin, setup pending       |
| `/__mock/session?as=MFA_PENDING` (or `MFA_ENROLLMENT_REQUIRED`) | waiting for MFA            |

The mock only exists in the dev server; it is never part of `npm run build`.

### With a backend

Set `API_PROXY_TARGET` to forward `/api` to a running backend instead of the mock:

```sh
API_PROXY_TARGET=http://localhost:8080 npm run dev
```

Either way the frontend only calls its own origin, so no CORS is needed. The whole local stack, manual test
scenarios and troubleshooting: [docs/development/local-testing.md](../docs/development/local-testing.md).

## Structure

```text
src/
  api/client.ts      typed API client (same origin, session cookie, CSRF hook for #19)
  api/errors.ts      maps API errors to fixed, generic user-facing texts
  api/schema.d.ts    generated from backend/openapi.yaml, do not edit
  auth/session.ts    current session via GET /api/v1/auth/me
  auth/guards.ts     route guards (UX only; the backend authorises every request)
  auth/validation.ts client-side checks mirroring the API contract (server stays authoritative)
  auth/logout.ts     logout action (POST /auth/logout, back to /login)
  appointments/      practice time zone helpers, reason labels, availability and appointment requests
  components/        shared UI: form fields, toasts, notices, QR code, copy and logout buttons, account menu, logo, icons
  components/appointments/  availability browser, booking/reschedule dialog, appointment card, history
  pages/auth/        split-screen auth layout; login, register, MFA and setup pages
  pages/patient/     appointment overview, booking and rescheduling (#25)
  pages/staff/       working hours and absences of the doctors (#176); practice appointment list, booking for patients and guests, rescheduling (#178)
  staff/             schedule types and checks of hours and absences; practice-side checks and texts (booking party, error map)
  pages/account/     own account: details, two-factor status, password change, deletion of a patient account (#65)
  pages/admin/       accounts, role change, invitations (#177)
  admin/             account types, role labels and the checks of the invitation form
  pages/             app layout, error and not-found pages
  routes.tsx         route table
```

## Design

Colours, typography, layout and form patterns are described in the
[UI design guide](../docs/architecture/ui-design.md). `/login` and `/register` are the reference implementation.

## Routes

| Path                                 | Who                                                                                                         | Built in  |
| :----------------------------------- | :---------------------------------------------------------------------------------------------------------- | :-------- |
| `/login`, `/register`                | no session                                                                                                  | #24       |
| `/invitation`                        | public: accept an invitation with its token and a new password (A02)                                        |
| `/mfa`                               | MFA verification or enrolment pending, or a patient's MFA offer (BR-26)                                     | #24       |
| `/setup`                             | `ADMIN` whose practice setup is pending (BR-18)                                                             | #24       |
| `/logout`                            | form target (`POST`) of every logout button and the account menu                                            | #24       |
| `/account`                           | every role: own details, two-factor status, password change (A22, A23); `PATIENT`: delete the account (A24) | #65       |
| `/appointments`                      | `PATIENT`: overview of own appointments and history, cancel (A11, A09)                                      | #25       |
| `/appointments/book`                 | `PATIENT`: availability browser and booking (A07, A08)                                                      | #25       |
| `/appointments/:id/reschedule`       | `PATIENT`: move an own appointment (A30)                                                                    | #25       |
| `/staff`                             | `STAFF`, `DOCTOR`: working hours and absences of a doctor (A13, A14, A31)                                   | #176      |
| `/staff/appointments`                | `STAFF`, `DOCTOR`: all appointments by week and doctor, cancel (A12, A10)                                   | #178      |
| `/staff/appointments/book`           | `STAFF`: book for a patient (e-mail) or a guest (A08, BR-09, BR-24)                                         | #178      |
| `/staff/appointments/:id/reschedule` | `STAFF`, `DOCTOR`: move an appointment until its start (A30)                                                | #178      |
| `/admin`                             | `ADMIN`: accounts, roles, (de)activation, invitations, reset codes (A34), MFA reset (A25, #226)             | #177, #62 |
| `/admin/audit`                       | `ADMIN`: audit log, filtered by action, outcome, person and days (A21)                                      | #226      |
| `/staff/reset-codes`                 | `STAFF`: issue a one-time password reset code for a patient (A34)                                           | #62       |
| `/forgot-password`                   | public: set a new password with the code of the practice (A35)                                              | #62       |

Without a session every protected route redirects to `/login`; other roles are sent to their own start page.
The booking and reschedule pages keep the shown week and the doctor filter in the query string
(`?week=2026-11-16&doctor=<id>|all`), so the back button and a reload keep the view; invalid values fall back to
the current week and all doctors.
The first login creates the admin (BR-04, #15); `GET /api/v1/auth/me` then returns `setupRequired: true` and
every route forwards the admin to `/setup` until the practice settings are saved for the first time.

## Container image

`frontend/Dockerfile` builds the static SPA with Node (`npm ci --ignore-scripts`, then `npm run build`) and serves it with `nginx-unprivileged` (issue #28). The runtime image has no Node and no sources. It runs as UID 101 on port 8080 with a read-only root filesystem (it also starts under another numeric UID, for example `--user 10001` as the issue lists, so Kubernetes may set one common `runAsUser`); pid file and temporary files go to `/tmp`. `nginx.conf` answers `GET /healthz` for the Kubernetes probes, falls back to `index.html` for client-side routes and sets security headers (`security-headers.conf`) including a strict `Content-Security-Policy` without `unsafe-inline` or `unsafe-eval` (#27). Radix adds three `<style>` elements while a menu, a select or a dialog is open (the scroll lock, the ScrollArea and the viewport of a Select); the `style-src` allows the scroll lock by a per-response nonce, which nginx writes into `index.html` (`sub_filter` in `nginx.conf`) and `src/cspNonce.ts` hands to the library, and the two fixed rules by their hashes. `src/radixCsp.test.tsx` opens the Radix parts that the app uses and compares every `<style>` with the policy in both directions, so a Radix update that changes or adds one fails the build. Static analysis: ESLint forbids `eval`, `new Function`, `javascript:` URLs, `dangerouslySetInnerHTML`, `innerHTML`/`outerHTML` assignments, `insertAdjacentHTML` and `document.write`; `src/securityHeaders.test.ts` pins the CSP and checks that `index.html` has no inline script, style or event handler. The bundle holds no secrets: nothing reads `import.meta.env`, and `vite.config.ts` has no `define` or `VITE_` variables. The API is not served here: the ingress (Traefik) routes `/api` to the backend (#40).

```sh
docker build -t doctorholiday-frontend frontend --build-arg VERSION="$(cat VERSION.txt)" --build-arg REVISION="$(git rev-parse HEAD)"
docker run --rm --read-only --tmpfs /tmp --user 101 --cap-drop ALL --security-opt no-new-privileges -p 127.0.0.1:8081:8080 doctorholiday-frontend
```
