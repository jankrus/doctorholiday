# Admin: MFA reset of another account and the audit log view (#226, part of #26)

## Intent

#26 (staff and admin UI) is the umbrella for the frontend of the practice roles, graded under *Umsetzung
Anforderungen* and *Berechtigungskonzept*. Its parts #176 to #179 cover the working hours, the admin page, the
staff booking and the accept-invitation page. Two optional items of its scope are in none of them: resetting
another account's second factor (A25) and reading the audit log (A21). Both endpoints exist on `main`. This
change builds the two screens, so that #26 can close once its parts and the end-to-end check are done.

## Goals

- An admin resets the second factor of another account (BR-16), behind a confirmation.
- An admin reads the audit log (FR-28, BR-19) with the filters the contract offers.

## Non-goals

- The "MFA required" banner of #26. With #207 a practice account without MFA gets `MFA_ENROLLMENT_REQUIRED`
  and the guard sends it to `/mfa`; it never reaches `/admin`, so a banner would never show. Recorded in
  `ui-design.md`.
- Names for the UUIDs in the log. The contract returns IDs only (no personal data in the log), and there is no
  "user by ID" endpoint; the link from an account to its log entries covers the common question "what did this
  person do".
- Any backend or contract change.

## Anti-goals

- Showing the server's error text (rule 3 of AGENTS.md): every text comes from a fixed local map.
- A reset button that fails on every real account: it shows only where `mfaEnabled` is true.

## Approaches

1. **Both on the admin page.** The log as a third section under the accounts. One route, but two pagings and
   two filter sets in one query string, and a long page.
2. **Reset in the account list, log on its own page `/admin/audit` (chosen).** The reset belongs to an
   account, like the other account actions; the log is a different task with its own filters and paging, and
   a tab "Protokoll" next to "Verwaltung" makes it findable. Approved by the user on 2026-12-16 together with
   the plan.
3. **Reset behind a feature flag like `PASSWORD_RESET_ENABLED`.** Not needed: the button depends on
   `mfaEnabled`, which is false for every account on a real system until #207 lets accounts enrol, and true for
   the practice accounts of the dev mock. The data switches it on; no flag to remember.

## Design

### MFA reset

- `UserCard` gets a fourth `ActionDialog` kind `mfaReset` ("Zwei-Faktor zurücksetzen"), shown when
  `user.mfaEnabled && !isMe`. The dialog text: the second factor and the recovery codes of the person are
  deleted and all their sessions end; a practice account must set up the second factor again at the next
  login, a patient can do so later. Only after confirming the person's identity in person or by phone.
- `adminAction` handles `intent === 'mfaReset'`: `POST /api/v1/users/{id}/mfa/reset`, `204` → `done: 'mfaReset'`
  with the toast "Der zweite Faktor wurde zurückgesetzt. Die Person ist abgemeldet." The list reloads, so the
  "Zwei-Faktor" badge and the button go away.
- Errors in the dialog: `409 MFA_NOT_ENABLED` → "Für dieses Konto ist kein zweiter Faktor eingerichtet. Bitte
  laden Sie die Seite neu."; `403` → "Den eigenen zweiten Faktor können Sie hier nicht zurücksetzen."; `404` →
  the existing reload text; the rest from `errorMessage`.

### Audit log `/admin/audit`

- Route `admin/audit` with `requireRole(['ADMIN'])` in the loader; the guard redirects before any request.
  Navigation for `ADMIN`: "Verwaltung" (`/admin`, not `/admin/audit`) and "Protokoll" (`/admin/audit`).
- `src/admin/audit.ts`: the filter from the query string (`action`, `outcome`, `actor`, `from`, `to` as
  `YYYY-MM-DD`, `offset`); unknown values fall back to "no filter", like `filterFromSearch` of the accounts. A
  date range turns into UTC bounds with `startOfDay` of the practice time zone (`from` inclusive, `to` + 1 day
  exclusive, as the contract's `To` is exclusive); a `to` before `from` is shown as a form error and not sent.
  `fetchAuditEvents` with `limit` 20. German labels for every `AuditAction` and `AuditOutcome` (typed as
  `Record<…>`, so a new enum value fails the type check).
- The page: filters (action select, outcome select, two date fields, the active person filter as a removable
  badge), the list newest first (time, action, outcome as a coloured badge, the person as "Sie" or a short ID
  with the full ID as title text, the target as type label and short ID, the IP address). Paging "Zurück" /
  "Weiter" like the accounts; "Weiter" stops when the next offset would pass 10 000 (contract maximum), with
  the hint to narrow the dates. Empty and error states like the account list.
- Each account in the admin list gets a link "Protokoll" to `/admin/audit?actor=<id>`.

### Mock and tests

- `dev-mock-api.ts`: `POST /v1/users/{id}/mfa/reset` (own account `403`, no MFA `409 MFA_NOT_ENABLED`, else
  `mfaEnabled = false` and `204`); `GET /v1/audit-events` with seeded events of several actions, the filters and
  paging applied. Admin actions in the mock add events, so the log shows what was just done.
- Component tests in `AdminPage.test.tsx` (reset) and a new `AuditPage.test.tsx`; unit tests for
  `src/admin/audit.ts`.

## Constraints

- Contract `backend/openapi.yaml` unchanged; types from `npm run gen:api` are already current.
- German UI, wording rules of `ui-design.md` section 9; Radix Themes components only.
- AGENTS.md rules 2 and 3: the UI only hides; the backend decides and its text is never shown.

## Left to the builder

Layout details of the log rows, the exact German labels of the actions, the mock's seed events.
