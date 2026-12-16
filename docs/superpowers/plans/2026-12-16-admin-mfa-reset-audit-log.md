# Admin MFA reset and audit log view – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An admin resets another account's second factor from the account list and reads the audit log on `/admin/audit`.

**Architecture:** The reset is a fourth `ActionDialog` kind on `AdminPage` with a new `adminAction` intent. The log is a new route page `src/pages/admin/AuditPage.tsx` with its filter/fetch/label helpers in `src/admin/audit.ts`, following `src/admin/users.ts` and the account list (query string → loader → page). The dev mock gets both endpoints.

**Tech Stack:** React 19, React Router 8 (data routers, loaders/actions, `useFetcher`), Radix Themes, `openapi-fetch`, Vitest + Testing Library.

**Spec:** `docs/superpowers/specs/2026-12-16-admin-mfa-reset-audit-log-design.md` (issue #226)

## Global Constraints

- German UI, formal "Sie", wording rules of `docs/architecture/ui-design.md` section 9; dates via `Intl` `de-DE`, practice time zone `Europe/Berlin` (`src/appointments/time.ts`).
- Never show a server `message`; texts come from fixed maps (`api/errors.ts` or the page's own switch).
- Contract `backend/openapi.yaml` is not changed. `limit` 20; `offset` max 10 000.
- No new dependencies. Lint (`npm run lint`), typecheck and build (`npm run build`) stay clean.
- Commits: Conventional Commits, scope `frontend`, reference `#226`; no Claude attribution lines.

## Review Focus

- A hand-edited query string (`?action=FOO&offset=-5&from=2026-13-40`) must fall back to "no filter", never send an invalid request → `auditFilterFromSearch` tests.
- A date range with `to` before `from` must not be sent and must say why → test in Task 3.
- The last page near the offset limit: "Weiter" must be off when `offset + 20 > 10000` → test in Task 3.
- An event without `actorId`, `target` or `ip` (anonymous login failure) must render without "undefined" → test in Task 3.
- After a successful reset the list reloads and the button disappears (no second reset that answers 409) → test in Task 1.

---

### Task 1: MFA reset in the account list

**Files:**
- Modify: `frontend/src/pages/admin/AdminPage.tsx`
- Test: `frontend/src/pages/admin/AdminPage.test.tsx`

**Interfaces:**
- Produces: `AdminResult['done']` gains `'mfaReset'`; intent `'mfaReset'` with hidden `id`.

- [ ] **Step 1: Write the failing tests** in a new `describe('MFA reset')`; add handler `POST /api/v1/users/<id>/mfa/reset` per account in `setup` (records `{ method: 'POST', path: '<email>/mfa/reset' }`, default `new Response(null, { status: 204 })`, overridable by `answers['mfaReset:<id>']`).
  - `it('offers the reset only on other accounts with MFA')`: button `Zwei-Faktor zurücksetzen: Sabine Wagner` exists; none for `Praxis Administration` (own) and none for `Erika Mustermann` (patient, `mfaEnabled: false`).
  - `it('resets after the confirmation and reloads the list')`: click button, dialog shows text containing `alle Anmeldungen`, click `Zurücksetzen`; `calls` contains the reset; toast text `Der zweite Faktor wurde zurückgesetzt. Die Person ist abgemeldet.`; `queries.length` grows (list reloaded).
  - `it('explains a reset of an account without MFA')`: answer `apiError('MFA_NOT_ENABLED', 409)` → dialog shows `Für dieses Konto ist kein zweiter Faktor eingerichtet. Bitte laden Sie die Seite neu.`, no server text.
- [ ] **Step 2: Run** `cd frontend && npx vitest run src/pages/admin/AdminPage.test.tsx` → the three new tests FAIL.
- [ ] **Step 3: Implement.** `DIALOG.mfaReset = { button: 'Zwei-Faktor zurücksetzen', title: 'Zweiten Faktor zurücksetzen?', submit: 'Zurücksetzen', color: 'red' }`; description: `` `Die Authenticator-App und die Wiederherstellungscodes von ${name} gelten danach nicht mehr, alle Anmeldungen werden beendet. Ein Konto des Praxisteams richtet den zweiten Faktor bei der nächsten Anmeldung neu ein. Setzen Sie ihn nur zurück, wenn Sie die Person persönlich oder telefonisch erkannt haben.` ``. Shown in `UserCard` when `user.mfaEnabled && !isMe`. `adminAction`: `intent === 'mfaReset'` → `api.POST('/api/v1/users/{id}/mfa/reset', { params: { path: { id } } })`; success is `response.ok` (204 has no body). `adminError`: `MFA_NOT_ENABLED` → the text above; `FORBIDDEN` for `mfaReset` → `Den eigenen zweiten Faktor können Sie hier nicht zurücksetzen.`; `NOT_FOUND` for `mfaReset` → `Dieses Konto wurde nicht gefunden. Bitte laden Sie die Seite neu.`. `DONE_TEXT.mfaReset` as in the test. Update the loader comment / page header text to mention "zweiten Faktor zurücksetzen".
- [ ] **Step 4: Run** the same command → all PASS.
- [ ] **Step 5: Commit** `feat(frontend): reset another account's second factor on the admin page (#226)`.

### Task 2: Audit helpers `src/admin/audit.ts`

**Files:**
- Create: `frontend/src/admin/audit.ts`, `frontend/src/admin/audit.test.ts`

**Interfaces:**
- Produces:
  - `type AuditEvent = components['schemas']['AuditEvent']`, `type AuditEventPage = components['schemas']['AuditEventPage']`, `type AuditAction`, `type AuditOutcome` (from schema).
  - `AUDIT_PAGE_SIZE = 20`, `MAX_AUDIT_OFFSET = 10000`.
  - `type AuditFilter = { action?: AuditAction; outcome?: AuditOutcome; actor?: string; from?: string; to?: string; offset: number }` (`from`/`to` are `YYYY-MM-DD` keys).
  - `auditFilterFromSearch(params: URLSearchParams): AuditFilter` — unknown action/outcome dropped, `actor` only if a UUID, dates only if `isDateKey`, offset a safe integer in `1..10000` else 0; `to < from` keeps both (the page reports it).
  - `auditRangeError(filter: AuditFilter): string | undefined` → `Das Enddatum liegt vor dem Startdatum.` when both set and `to < from`.
  - `fetchAuditEvents(filter: AuditFilter): Promise<AuditEventPage>` — query `action`, `outcome`, `actorId`, `from: startOfDay(from).toISOString()`, `to: startOfDay(addDays(to, 1)).toISOString()`, `limit: 20`, `offset`; throws `ApiRequestError` like `fetchUsers`.
  - `AUDIT_ACTION_LABEL: Record<AuditAction, string>`, `AUDIT_OUTCOME_LABEL: Record<AuditOutcome, string>` (`SUCCESS` „Erfolgreich“, `FAILURE` „Fehlgeschlagen“, `DENIED` „Verweigert“).
  - `describeTarget(target: string | undefined): string | undefined` — `user:…` → `Konto 1a2b3c4d`, `appointment` → `Termin`, `absence` → `Abwesenheit`, `admin_access_grant` → `Terminzugriff`, other types → the type; the ID shortened to its first 8 characters.
  - `shortId(id: string): string` (first 8 characters).

- [ ] **Step 1: Write the failing tests** in `audit.test.ts`: `auditFilterFromSearch` (all valid values kept; `action=FOO`, `outcome=x`, `actor=abc`, `from=2026-13-40`, `offset=-5`/`20000`/`1.5` dropped); `auditRangeError` (`from 2026-12-10, to 2026-12-09` → text; equal dates → undefined); `fetchAuditEvents` with a stubbed `fetch` sends `from=2026-12-09T23:00:00.000Z` and `to=2026-12-11T23:00:00.000Z` for `from 2026-12-10, to 2026-12-11` (CET); `describeTarget('user:00000000-0000-4000-8000-000000000011')` → `Konto 00000000`, `undefined` → `undefined`; every enum value of `AuditAction` has a non-empty label.
- [ ] **Step 2: Run** `npx vitest run src/admin/audit.test.ts` → FAIL (module missing).
- [ ] **Step 3: Implement** the module per the interface block.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(frontend): filters, labels and fetch for the audit log (#226)`.

### Task 3: Audit page, route, navigation, link from accounts

**Files:**
- Create: `frontend/src/pages/admin/AuditPage.tsx`, `frontend/src/pages/admin/AuditPage.test.tsx`
- Modify: `frontend/src/routes.tsx`, `frontend/src/pages/AppLayout.tsx`, `frontend/src/pages/admin/AdminPage.tsx`, `frontend/src/pages/AppLayout.test.tsx` (if it asserts the admin nav)

**Interfaces:**
- Consumes: everything of Task 2.
- Produces: `auditLoader(args): Promise<AuditData | Response>`, `AuditPage`, `type AuditData = { events: AuditEventPage | null; filter: AuditFilter; meId: string; error?: string; rangeError?: string }`.

- [ ] **Step 1: Write the failing tests** (`AuditPage.test.tsx`, `freezeTime()`, handler `GET /api/v1/audit-events` recording search params):
  - `it('lists the events newest first with labels')`: three events → rows show `AUDIT_ACTION_LABEL` texts, `Verweigert` badge, `Sie` for `actorId === me`, `Konto 00000000`.
  - `it('renders an anonymous event without actor, target and IP')`: no text `undefined`, shows `Unbekannt`.
  - `it('sends the filters of the query string')`: `/admin/audit?action=LOGIN&outcome=FAILURE&actor=<uuid>&from=2026-12-10&to=2026-12-11&offset=20` → request has those params (dates as UTC bounds).
  - `it('does not send a range that ends before it starts')`: `from=2026-12-11&to=2026-12-10` → text `Das Enddatum liegt vor dem Startdatum.`, no request.
  - `it('stops paging at the offset limit')`: `offset=9990`, `total: 20000` → `Weiter` disabled and hint `Ältere Einträge finden Sie über den Zeitraum.` visible.
  - `it('removes the person filter')`: badge with remove button `Filter Person entfernen` → URL loses `actor`.
  - `it.each(['PATIENT', 'STAFF', 'DOCTOR'])('redirects %s without asking for the log')`: no audit request made, not on `/admin/audit`.
  - In `AdminPage.test.tsx`: `it('links each account to its log entries')` → link `Protokoll: Sabine Wagner` has `href` `/admin/audit?actor=<id>`.
- [ ] **Step 2: Run** `npx vitest run src/pages/admin` → new tests FAIL.
- [ ] **Step 3: Implement.** Loader: `requireRole(['ADMIN'])` first; if `auditRangeError` → return without fetch. Page: `PageHeader title="Protokoll"` (text: what is logged, entries are read-only, no personal data in the log beyond the IP address); filter row (action select with „Alle Aktionen“, outcome select with „Alle Ergebnisse“, date fields `Von`/`Bis` that update the query on change, person badge `Person 00000000` with an icon button) — every change resets `offset`; a list of `Card`s (time `formatDateTime`, action label, outcome badge green/amber/red, `Durch: Sie | Konto xxxxxxxx | Unbekannt`, target, `IP …` if present); paging like `Accounts` with `Weiter` disabled when `last >= total || offset + 20 > MAX_AUDIT_OFFSET`, the hint shown in the latter case; empty state `Keine Einträge mit dieser Auswahl.`. Route `admin/audit` in `routes.tsx` before `*`. Nav for `ADMIN`: `Verwaltung` matches `/admin` but not `/admin/audit`; `Protokoll` → `/admin/audit`. `UserCard` gets a `Link` (Radix `Button asChild variant="ghost"` + `RouterLink`) `Protokoll` with `aria-label` `Protokoll: <name>`.
- [ ] **Step 4: Run** `npx vitest run` (whole suite) → PASS; `npm run lint` clean.
- [ ] **Step 5: Commit** `feat(frontend): audit log page for admins (#226)`.

### Task 4: Dev mock, docs, final checks

**Files:**
- Modify: `frontend/dev-mock-api.ts`, `frontend/README.md`, `docs/architecture/ui-design.md`

- [ ] **Step 1: Mock.** `POST /v1/users/{id}/mfa/reset` (non-admin 403, own 403, unknown 404, `!mfaEnabled` 409 `MFA_NOT_ENABLED`, else `mfaEnabled = false`, 204). `GET /v1/audit-events` (non-admin 403): about 30 seeded events over the last two weeks across several actions/outcomes, one anonymous `LOGIN` `FAILURE`; filters `action`, `outcome`, `actorId`, `from` (incl.), `to` (excl.), newest first, `page(...)`. Role change, deactivate, reactivate, invite and MFA reset in the mock push an event (actor = session user).
- [ ] **Step 2: Docs.** `ui-design.md` rollout point 6: replace "Not built: MFA reset … audit log view" with what is built; add point for `/admin/audit`; note the banner decision (non-goal of the spec). `frontend/README.md`: route table row `/admin/audit`, mock notes.
- [ ] **Step 3: Verify** `cd frontend && npm test && npm run lint && npm run build` → all clean; check by hand on `npm run dev` with the mock as admin: reset Sabine Wagner, the event appears in the log, filters and paging work.
- [ ] **Step 4: Commit** `feat(frontend): mock and docs for the MFA reset and the audit log (#226)`.
