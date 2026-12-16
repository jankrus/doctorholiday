# ADR-004: Frontend Libraries and Toolchain

## 1. Context
ADR-001 fixes React 18, Vite 5, ESLint 8 and Vitest for the frontend but leaves open the UI components, routing and
how the browser talks to the API. The frontend skeleton (#23) needs these decisions, and every later frontend
ticket (#24-#27) builds on them. Each added package becomes part of the SBOM and the SCA scan, so the dependency
set should stay small.

## 2. Considered Options

### 2.1. UI components
*   **Option A: Radix Themes**
    *   *Pros:* Complete, accessible component set (focus management, keyboard navigation, ARIA) with a consistent
        look out of the box. Styling ships as one prebuilt CSS file; there is no CSS-in-JS runtime. Three parts add
        a `<style>` element while they are open: the scroll lock of dialogs and menus (`react-remove-scroll`), the
        ScrollArea inside menus and the viewport of a Select. The browser blocked all of them under
        `style-src 'self'`; the CSP now allows them one by one, the scroll lock by a per-response nonce and the two
        fixed rules by their hashes, and still has no `'unsafe-inline'` (#27, `frontend/security-headers.conf`,
        checked by `src/radixCsp.test.tsx`). One runtime package.
    *   *Cons:* Larger stylesheet (≈ 80 kB gzipped); styling is limited to the theme's tokens and props.
*   **Option B: Radix Primitives + Tailwind CSS (e.g. via shadcn/ui)**
    *   *Pros:* Full control over styling; component source is copied into the repo.
    *   *Cons:* More code to own and review, an additional build toolchain (Tailwind), and the scroll-lock helper
        of some primitives injects `<style>` tags at runtime.

### 2.2. API client
*   **Option A: `openapi-typescript` + `openapi-fetch`**
    *   *Pros:* Types are generated from `backend/openapi.yaml`, so request and response shapes cannot drift from
        the contract unnoticed. The runtime part is a thin `fetch` wrapper without dependencies.
    *   *Cons:* Generated file must be regenerated when the contract changes.
*   **Option B: Hand-written `fetch` calls with hand-written types**
    *   *Pros:* No dependency.
    *   *Cons:* Types duplicate the contract and drift silently.

### 2.3. Routing
*   **Option A: React Router 7 (data mode)**
    *   *Pros:* De-facto standard; loaders run before a page renders, so route guards redirect without
        flashing protected screens. Supports React 18.
    *   *Cons:* React Router 8 already requires React 19, so a React upgrade will bring a router migration.

### 2.4. QR code for MFA enrolment (added with #24)
The `otpauth://` URI contains the TOTP secret, so the QR code must be generated in the browser; a QR web
service would receive the secret.
*   **Option A: `uqr`**
    *   *Pros:* No dependencies, MIT, about 80 kB unpacked, TypeScript types. `encode()` returns the module
        matrix, which React renders as an SVG `<path>`: no `innerHTML`, no canvas, no data URL.
    *   *Cons:* Version 0.x from a small maintainer group (unjs).
*   **Option B: `qrcode` (node-qrcode)**
    *   *Pros:* Most widely used.
    *   *Cons:* Pulls in `pngjs`, `yargs` and `dijkstrajs` (CLI and PNG support the browser does not need).
*   **Option C: `qrcode-generator`**
    *   *Pros:* No dependencies, mature.
    *   *Cons:* About 550 kB unpacked, no own types.
*   **Option D: Own encoder**
    *   *Pros:* No dependency.
    *   *Cons:* Reed-Solomon coding and masking are easy to get subtly wrong; a broken code locks users out.

### 2.5. Toasts for transient messages (added with #72)
Radix Themes has no toast component. Page messages were callouts that every page placed itself, and confirmations
after a redirect travelled as URL flags (`?registered`). Toasts need a live region, a keyboard shortcut, a timer that
pauses on hover and focus, and focus handling that does not trap the user.
*   **Option A: `@radix-ui/react-toast`**
    *   *Pros:* From the same maintainers as Radix Themes and already in the lockfile as a dependency of it (through
        `radix-ui`), so pinning it directly adds no package to the SBOM. Handles the announcements (assertive or
        polite per toast), F8 to reach the toasts, Escape, pause on hover/focus/window blur, and swipe to dismiss.
        Unstyled: it takes the Radix Themes tokens and the existing callout look. Styles it needs (`user-select`,
        swipe offsets) are set through the DOM style API, not `<style>` tags, so a strict `style-src` CSP (#27)
        still works.
    *   *Cons:* Another direct runtime dependency to keep in step with Radix Themes' version of it.
*   **Option B: Own implementation**
    *   *Pros:* No dependency, full control.
    *   *Cons:* Live-region timing (screen readers skip content inserted together with its region), the hotkey,
        pause and resume of the timer and focus return on close are easy to get subtly wrong, and they are exactly
        what makes a toast accessible.
*   **Option C: A toast library such as `sonner` or `react-hot-toast`**
    *   *Pros:* Popular, little code to write.
    *   *Cons:* New packages in the SBOM, their own look outside the Radix tokens, and `react-hot-toast` injects
        styles at runtime (CSS-in-JS), which conflicts with the CSP plan.

## 3. Decision Outcome
*   **UI:** Radix Themes (`@radix-ui/themes`), no Tailwind.
*   **Routing:** React Router 7 in data mode (`createBrowserRouter`), React Router 8 since #171 (see §5); guards are loaders based on
    `GET /api/v1/auth/me` and are UX only, since the backend authorises every request.
*   **API client:** `openapi-typescript` (dev) generates `frontend/src/api/schema.d.ts`; `openapi-fetch` sends
    same-origin requests with `credentials: 'include'`. Error texts shown to users come from a fixed local map,
    never from the server's `message`.
*   **QR code:** `uqr`, pinned like every package; rendered as SVG in `frontend/src/components/QrCode.tsx`.
*   **Toasts:** `@radix-ui/react-toast`, pinned to the version Radix Themes already pulls in; provider, viewport and
    `useToast()` in `frontend/src/components/Toasts.tsx`, styled with Radix Themes tokens (`ui-design.md`,
    section 7).
*   **Tooling:** TypeScript 5, ESLint 10 (flat config; first decided with ESLint 8, migrated in #172) with `typescript-eslint` and `eslint-plugin-react-hooks`,
    Prettier, Vitest with jsdom and Testing Library.

### 3.1. Deviation from ADR-001: Vite 8 and Vitest 5 instead of Vite 5 and Vitest 3
`npm audit` reports advisories against the latest Vite 5 (5.4.21) and Vitest 3 (3.2.7) that are fixed only in
newer majors, among them HIGH (Vite: path traversal, files outside `server.fs.allow` served) and CRITICAL
(Vitest/tinypool: prototype pollution to RCE). These packages are build and test tools and never reach the
nginx image, but they run on developer machines and in CI. Starting a security-focused project on known
vulnerable tooling contradicts the quality gate's intent (CVSS ≥ 7.0 blocks), so the frontend uses Vite 8,
`@vitejs/plugin-react` 6 and Vitest 5. React stays at 18 and ESLint at 8 as decided in ADR-001.

## 4. Consequences
*   **Security (Pros):** `npm audit` is clean at the time of writing. Only seven direct runtime packages
    (`react`, `react-dom`, `react-router`, `@radix-ui/themes`, `@radix-ui/react-toast`, `openapi-fetch`, `uqr` and
    their transitive deps) end up in the bundle; `@radix-ui/react-toast` was already one of the transitive ones. ESLint forbids `dangerouslySetInnerHTML`, `eval` and similar escape hatches. No secrets or
    API keys exist in the frontend; the build reads no `VITE_*` variables.
*   **Development (Cons):** Node.js ≥ 22.13 is required (Vitest 5, jsdom 29), ≥ 22.22 since #171 (React Router 8), ≥ 22.22.2 since #213 (jsdom 31). ESLint 8 was end of life; the
    migration to ESLint 10 (#172) needed no new decision beyond this one, but it turned on the React compiler rules of
    `eslint-plugin-react-hooks` 7 (no `Date.now()` while rendering, no state set in an effect), which the code now follows
    instead of disabling them. The Radix Themes stylesheet is large; it can be split into its token,
    component and utility parts if bundle size becomes a problem.

## 5. Update: React 19 and React Router 8 (#171)
React 18 (ADR-001) blocked every further router update: React Router 8 requires React ≥ 19.2.7 and Node.js ≥ 22.22.
The frontend therefore moved to React 19.3 with `@types/react` 19 and React Router 8.5 together, without peer
overrides. The libraries chosen here all support React 19 (Radix Themes and `@radix-ui/react-toast` list it in their
peer ranges; so does `@testing-library/react` 16.3). The data-mode API used here (`createBrowserRouter`, loaders,
actions, `useFetcher`, `RouterProvider` from `react-router/dom`) is unchanged in version 8; the removed APIs (the
`react-router-dom` package, `hasErrorBoundary`, the `future.v8_*` flags) were never used. Deviation from ADR-001:
[D-13](../../report/deviations.md).
