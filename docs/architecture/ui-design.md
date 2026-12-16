# UI design guide

How the Doctor Holiday frontend looks and why. This guide grows with each screen. It started with `/login` and
`/register` (#24), which act as the reference implementation: other screens adopt the patterns below once they have
been reviewed there. The patient screens (#25) added the app shell and the booking patterns (sections 6 and 7).

Built on Radix Themes ([ADR-004](adr/ADR-004-frontend-libraries.md)). Everything below uses the theme's tokens
(`--accent-*`, `--gray-*`, `--space-*`, `--radius-*`), so a palette or dark-mode change happens in one place.

## 1. Principles

| Principle            | Meaning in practice                                                                                                                                                            |
| :------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Calm**             | Soft green tints, plenty of white space, one primary action per screen. Patients often open the app while unwell or stressed; nothing should feel loud or urgent unless it is. |
| **Clear**            | Short sentences, labels above inputs, errors that say what to do next. Users range from teenagers to elderly patients.                                                         |
| **Trustworthy**      | Consistent look on every screen, honest wording (no promises the system does not keep), no third-party content.                                                                |
| **Accessible**       | WCAG 2.2 AA as the target: contrast, keyboard use, screen reader labels, 40 px touch targets.                                                                                  |
| **Secure by design** | The design must not weaken the security controls: no inline styles, no external assets, no server texts in the UI (section 8).                                                 |

## 2. Colour

**Accent: Radix `jade`. Gray: Radix `sage`.** Set once on `<Theme>` in `frontend/src/main.tsx`.

Why green: it is the colour most associated with health, nature and calm, it is easy on the eyes over long
viewing, and it reads as positive. Why `jade` among the Radix greens:

| Option           | Verdict                                                                                                                                                  |
| :--------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `green`, `grass` | Saturated "success" greens. Every button would look like a confirmation, and success messages would lose their meaning.                                  |
| `teal`, `cyan`   | The skeleton's default. Leans blue and feels colder and more technical.                                                                                  |
| `mint`           | Very light; its solid step is too pale for white button text.                                                                                            |
| **`jade`**       | A cool, slightly blue-tinted green: clean and clinical but friendly, and clearly different from error red for colour-blind users when paired with icons. |

`sage` is Radix's gray tuned for green accents. Neutral surfaces and text get a faint green tint, so they belong to
the same family as the accent instead of clashing with it (as a pure or blue-gray would).

### How the 12 steps are used

| Steps | Use                               | Example                                                |
| :---- | :-------------------------------- | :----------------------------------------------------- |
| 1-2   | App and panel backgrounds         | Page background, start of the brand panel gradient     |
| 3-5   | Subtle fills, tints, hover states | Brand panel gradient end, decorative circles (alpha 5) |
| 6-8   | Borders, focus rings              | Panel divider (alpha 5), outline circle (alpha 6)      |
| 9-10  | Solid fills                       | Primary button, logo tile (darkened, see below)        |
| 11    | Low-contrast text, icons, links   | Icons, met requirements, links                         |
| 12    | High-contrast text                | Brand name, claim                                      |

### Contrast (WCAG 2.2 AA: 4.5:1 for text)

Radix scales are tuned for APCA, and some step combinations miss the WCAG 2 ratio. Measured for the light theme:

| Pair                                              | Radix default | What we use                                                                                                            |
| :------------------------------------------------ | :------------ | :--------------------------------------------------------------------------------------------------------------------- |
| White on jade 9 (primary button)                  | 3.2:1 ✗       | Jade 9/10 overridden to `#1c8164` / `#177a5e` in `global.css`: 4.8:1 / 5.3:1                                           |
| Jade 11 on white (links, met requirements)        | 4.7:1 ✓       | unchanged                                                                                                              |
| Jade 11 on jade 3-4 (brand panel texts)           | 3.9-4.2:1 ✗   | Gray 11 instead: ≥ 4.5:1 on every gradient step                                                                        |
| Step 11 on step 3 (soft callouts, toasts)         | ≈ 4.2:1 ✗     | Callouts and toasts use `highContrast` (step 12 text); toasts sit on an opaque panel, so the page never shines through |
| Jade 12 on jade 4 (brand claim, highlight titles) | 10.2:1 ✓      | unchanged                                                                                                              |

Rule: text on a tinted surface uses step 12 or gray 11; accent 11 only on white or step 1-2.

### Semantic colours

- **Accent (jade)**: primary actions, links, confirmations (`role="status"` callouts) and met requirements. A separate
  "success green" is not needed and would compete with the accent.
- **Red**: errors (`role="alert"` callouts, field errors) and the confirm button of a destructive action („Termin
  absagen“ in its confirmation dialog). Never decorative.
- **Amber**: things the patient must know before acting: an appointment inside the change deadline, the fasting
  reminder (BR-10), the open-appointment limit (BR-09). Always `highContrast` or step 11 on white, always with an
  icon.
- **Gray**: secondary text, hints, unmet requirements.

Colour never carries meaning alone: every error has an icon and text, every met requirement turns into a tick.

## 3. Typography

- **Font: the system font stack** (Radix default: San Francisco, Segoe UI, Roboto, …). No web font, because it
  would have to be loaded from a third party (blocked by the CSP `default-src 'self'` of #27, and embedding Google
  Fonts from their servers violates the GDPR, LG München I, 3 O 17493/20) or bundled (more bytes, no real gain).
  System fonts render sharply and look familiar to users on every device.
- **Scale** (Radix `size`):

  | Element                            | Size                                                                 | Weight          |
  | :--------------------------------- | :------------------------------------------------------------------- | :-------------- |
  | Page title (`h1`) on auth screens  | 7 (German compounds such as „Wiederherstellungscodes“ need the room) | bold            |
  | Brand claim                        | 8                                                                    | bold, accent 12 |
  | Intro text below the title         | 3                                                                    | regular, gray   |
  | Labels                             | 2                                                                    | medium          |
  | Body, hints, errors, links in text | 2                                                                    | regular         |

- **Normal German capitalisation** in titles and buttons ("Konto erstellen"); no English-style title case.
- Large headings get slight negative letter spacing (`-0.02em`) and `text-wrap: balance` to avoid lone words.

## 4. Shape, spacing and depth

- **Radius `large`** on the theme: rounded corners feel softer and friendlier, fitting a health context.
- **Spacing** uses the Radix scale only (`--space-1` … `--space-9`, or `gap`/`p` props):

  | Between                                   | Space                   |
  | :---------------------------------------- | :---------------------- |
  | Label and input, input and hint           | 2                       |
  | Form fields                               | 5                       |
  | Page sections (title, form, footer links) | 6                       |
  | Panel padding                             | 5 (mobile), 8 (desktop) |

- **Depth** is used sparingly: flat surfaces, a single `--shadow-2` on the highlight icons. Separation comes from
  tint and borders, not shadows.

## 5. Icons and imagery

- **Icons** are a small in-repo set in `frontend/src/components/icons.tsx`: line icons on a 24 px grid, stroke
  1.75, round caps, `currentColor`. No icon package, so the SBOM stays small (ADR-004). Icons are `aria-hidden`; the
  text next to them or an `aria-label` carries the meaning.
- **Logo** (`BrandMark`): a rounded medical cross on a jade tile, drawn as inline SVG and coloured through CSS
  classes with theme tokens.
- **No photos or stock illustrations.** Decoration is abstract and made with CSS (soft gradients, circles). It
  keeps the bundle small, needs no external hosting and avoids the generic "smiling doctor" look.

## 6. Layout patterns

### Split screen (auth screens)

Used by `AuthLayout` for every step before the app: `/login`, `/register`, `/mfa` and `/setup`.

```text
≥ 900 px                                   < 900 px
┌──────────────┬─────────────────────┐     ┌─────────────────────┐
│ Logo         │                     │     │ Logo (brand header) │
│              │   Title             │     ├─────────────────────┤
│              │   Intro             │     │ Title               │
│ Claim        │   [Form]            │     │ Intro               │
│ Highlights   │   Footer links      │     │ [Form]              │
│          ◯   │                     │     │ Footer links        │
└──────────────┴─────────────────────┘     └─────────────────────┘
   5 fr (≥ 380 px)      7 fr
```

- **Brand panel**: light jade gradient (accent 2 → 4) with the logo at the top and, on wide screens, a claim and
  three highlights at the bottom. It explains what the app is for before users commit to an account.
- **Form column**: max. 420 px wide (comfortable line length, short eye travel between label and input), vertically
  centred on wide screens.
- **Mobile first**: on narrow screens the panel collapses to a header with only the logo, so the form is visible
  without scrolling.

### App shell

`AppLayout` for everything after login (#25):

```text
┌────────────────────────────────────────────────────────────────┐
│ [+] Doctor Holiday │ Praxis am Park           ( EM  Name  ⌄ )  │  white header, gray border
│ Meine Termine   Termin buchen                  ┌────────────┐  │  TabNav (only for roles with > 1 area)
├────────────────────────────────────────────────│ EM Name    │──┤
│                                                │    e-mail  │  │  gray 2 page background,
│   Page content                                 │ ────────── │  │  white cards on it
│                                                │ ⏎ Abmelden │  │
│                                                └────────────┘  │
└────────────────────────────────────────────────────────────────┘
```

- **Header**: logo (links to the start page), the practice name from the settings (A26; hidden below 640 px and when
  it is still the default) and the **account menu** (`UserMenu`): a pill button with the initials (solid `Avatar`,
  white on jade 9), the name or e-mail (visually hidden below 640 px, but always the button's accessible name) and a
  chevron. It opens a Radix `DropdownMenu` with the name and e-mail and „Abmelden“. The first version had a visible
  „Abmelden“ button; review found it cluttered the header. An avatar with name and chevron is the pattern people
  know from other apps, so logout is still found in one click, and the menu has room for account entries later.
- **Navigation**: Radix `TabNav` below the header with the role's areas; the current one is marked
  (`aria-current="page"`). Roles with a single area get no tabs.
- **Content**: `Container size="4"` (max. 1136 px), gray 2 background so white cards stand out without shadows. The
  first version used 880 px, which left most of a laptop screen empty; the overview now uses the width for a second
  column, and the booking browser for wider day and time grids.
- **Data**: the layout's loader (`id: 'app'`) reads the practice settings once; pages read them with
  `usePracticeSettings()` and still work if the request fails (they then hide only the deadline hints).

### Patient overview

`/appointments`, the patient's start page (#25):

```text
≥ 1024 px
┌──────────────────────────────────────────────────────────────┐
│ Samstag, 14. November                                        │  welcome band: gradient and circles
│ Guten Tag, Erika Mustermann                  [+ Termin buchen]│  like the auth brand panel
│ Ihr nächster Termin ist morgen um 09:00 Uhr bei …            │
└──────────────────────────────────────────────────────────────┘
┌ Offene Termine ──┐ ┌ Nächster freier Termin ┐ ┌ Letzter Besuch ┐  overview tiles
│ 3 von 5  ▬▬▬▭▭   │ │ Montag, 16. November   │ │ Montag, 2. Nov.│
└──────────────────┘ └────────────────────────┘ └────────────────┘
Anstehende Termine                          ┌ Verlauf ──────────┐
┌ [15] NÄCHSTER TERMIN          Morgen ┐    │ ● Montag, 2. Nov. │  history timeline
└──────────────────────────────────────┘    │ ○ Abgesagt …      │
┌ [20] Freitag, 20. November  In 6 Tagen┐   └───────────────────┘
└──────────────────────────────────────┘    ┌ Gut zu wissen ────┐
                                            └───────────────────┘
```

- **Welcome band**: today's date, a greeting by the time of day and the account's name (`h1`), and one sentence
  about the next appointment („heute“, „morgen“, „übermorgen“, otherwise the date). The greeting follows the
  practice clock like every other time (`greeting()` in `appointments/time.ts`: „Guten Morgen“ from 5:00, „Guten
  Tag“ from 11:00, „Guten Abend“ from 18:00). The band reuses the auth brand panel's gradient and circles, so the
  app and the login look like one product; the text on it follows the contrast rule (step 12 or gray 11).
- **Overview tiles**: open appointments against the limit of BR-09 (number and a five-segment meter), the next free
  time with a link to its week in the booking browser (hidden if the request fails; „Derzeit keiner“ if nothing is
  free within a year), and the last visit (the newest past appointment that was not cancelled). They answer the
  questions patients come with before they read any list.
- **Two columns** from 1024 px: upcoming appointments (main) and a 360 px side column with the history and „Gut zu
  wissen“ (change deadline, the limit, reason categories instead of symptoms, emergency numbers 112 and 116 117 as
  `tel:` links). Below 1024 px the side cards follow the list. Everything is visible without opening anything:
  the history is no longer a collapsed `<details>`.

## 7. Component and form patterns

| Pattern                      | Component                                                                  | Rules                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| :--------------------------- | :------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Field                        | `FormField`                                                                | Label above the input; "(optional)" marker instead of an asterisk on required fields; one message line below: the hint, replaced by the error when there is one. Wires `id`, `aria-invalid` and `aria-describedby`.                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Password                     | `PasswordField`                                                            | Show/hide toggle (`aria-pressed`), so long passphrases can be checked. Only switches the input type.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Live checklist               | `Requirement`                                                              | Rules that can be met while typing (password length, passwords match). Gray dot → jade tick. Positive feedback only; no red while the user is still typing.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Page title                   | `PageHeader`                                                               | `h1` and one intro paragraph in gray: what this page is for and what happens next.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| Toast                        | `useToast()` from `Toasts.tsx` (`@radix-ui/react-toast` + Radix `Callout`) | The only way to raise a transient message: the result of a submit (errors) or of an action that ends on another page (registered, logged out). Errors: red, announced assertively. Confirmations: accent, announced politely. Always with an icon, always `highContrast`, always a close button („Meldung schließen“). Details below.                                                                                                                                                                                                                                                                                                                       |
| Inline message               | `Notice` (Radix `Callout`)                                                 | Only for messages that are part of the page content and stay as long as the page, e.g. „Die Zwei-Faktor-Authentifizierung ist aktiv.“ next to the recovery codes or a list that could not be loaded, and for messages inside a modal dialog (see „What stays inline“). Same colours as a toast; errors `role="alert"`, confirmations `role="status"`.                                                                                                                                                                                                                                                                                                       |
| Code input                   | `OtpInput` (app codes), `CodeInput` in `MfaPage`                           | One box per digit, two groups of three like the apps show it. Focus moves on with each digit, Backspace goes back, arrows navigate, a pasted or autofilled code fills all boxes; only digits are accepted. Screen readers get one labelled group with „Ziffer 1 von 6“ … per box. Recovery codes keep a single monospace field. After a wrong code the input is cleared and focused. No auto-submit: the user confirms with the button.                                                                                                                                                                                                                     |
| Steps                        | `.mfa-steps`                                                               | Numbered accent circles joined by a thin line, for tasks that happen outside the app (scan with the phone, then type the code).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| QR code                      | `QrCode`                                                                   | Always black on white in a card, whatever the theme (scanners need contrast). Generated locally; the key for manual entry sits in a `<details>` below it, grouped in fours, with a copy button.                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| One-time secrets             | `RecoveryCodes` in `MfaPage`                                               | Shown once in a card with „Codes kopieren“ and „Herunterladen“ (.txt). „Weiter“ stays disabled until the user confirms they saved them. Held only in component state.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Copy                         | `CopyButton`                                                               | Soft button, label turns into „Kopiert“ with a tick for two seconds (announced politely).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Leave the flow               | `LogoutButton` / `LeaveEnrollment`                                         | Ghost button at the end of every step page, so nobody is stuck in a half-finished login. Mandatory steps offer „Abbrechen und abmelden“; the optional MFA offer for patients (BR-26) offers „Ohne zweiten Faktor fortfahren“ and says it will not ask again.                                                                                                                                                                                                                                                                                                                                                                                                |
| Primary action               | Radix `Button` `size="3"`                                                  | One per form, solid, full width, at the end of the form. Shows a spinner (`loading`) while submitting, which also blocks double submits.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Secondary navigation         | Radix `Link`                                                               | Below the form, as a sentence: „Noch kein Konto? Jetzt registrieren“.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Inputs                       | Radix `TextField` `size="3"`                                               | 40 px high: a comfortable touch target. Numbers get their unit inside the field („Stunden“, „Minuten“) and the allowed range in the hint.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| App page title               | `PatientPageHeader`                                                        | Booking and rescheduling: `h1` (size 7, 8 on wide screens), one intro sentence, optional primary action on the right (stacked on mobile) and an optional „← Meine Termine“ link above. The overview uses the welcome band instead.                                                                                                                                                                                                                                                                                                                                                                                                                          |
| Account menu                 | `UserMenu`                                                                 | Pill button (initials, name, chevron) opening a `DropdownMenu` with name, e-mail and „Abmelden“ (logout icon). Logging out submits to the `/logout` action like `LogoutButton`; the chevron turns into a spinner meanwhile.                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| Availability browser         | `AvailabilityBrowser`                                                      | Doctor `Select` („Alle Ärztinnen und Ärzte“ first), a highlighted „Nächster freier Termin“ card with a one-click „Diesen Termin wählen“, then one card per week: previous/next week buttons (disabled outside today … 365 days, BR-23), seven day `RadioCards` with the number of free times (days without any are disabled; they scroll sideways on phones), and the chosen day's times as buttons grouped into Vormittag / Nachmittag / Abend. With „Alle“ each time button names the doctor or „2 zur Auswahl“. An empty week offers a jump to the week of the next free time. The first free day is preselected.                                        |
| Time dialog                  | `TimeDialog`                                                               | Radix `Dialog` that confirms a chosen time: day, time range, doctor (as `RadioCards` if several are free), reason as eight `RadioCards` (booking only; visible at once, no dropdown to discover), the fasting hint for „Blutabnahme (nüchtern)“, and the online change deadline as a sentence (amber if the time already lies inside it). Rescheduling shows the old time struck through and says the old appointment stays until the new one is confirmed. Success replaces the form with a confirmation (tick, time, doctor, deadline). A `409` replaces it with the error and „Andere Uhrzeit wählen“, while the route reloads the free times behind it. |
| Appointment card             | `AppointmentCard`                                                          | Calendar tile (month, day, weekday), day, time range, doctor, reason badge plus status badges (nüchtern, booked or cancelled by the practice). Every upcoming card has a relative-day badge at the top right („Morgen“, „In 6 Tagen“). The next appointment is the featured variant: „Nächster Termin“, a solid jade date tile and badge, and a jade border. A footer line says until when it can be changed online, or, inside the deadline (BR-11), says so in amber and hides the buttons.                                                                                                                                                               |
| Appointment history          | `AppointmentHistory`                                                       | Timeline of past and cancelled appointments, newest first: day, time range and doctor, reason badge and, if cancelled, who cancelled it (struck-through day, hollow dot). Past appointments get no „wahrgenommen“ badge, because the system does not record attendance. Shows four entries, then „Alle n anzeigen“ (`aria-expanded`).                                                                                                                                                                                                                                                                                                                       |
| Confirm a destructive action | Radix `AlertDialog`                                                        | Title as a question („Termin absagen?“), what exactly happens, a softer alternative where one exists („Verschieben Sie den Termin …“), then „Termin behalten“ (default focus, soft gray) and the red confirm button. Errors appear inside the dialog. After success the dialog closes, the outcome is a toast („Ihr Termin am … wurde abgesagt.“) and the focus moves to the list heading („Anstehende Termine“), since the card and its dialog are gone.                                                                                                                                                                                                   |

### Toasts

`ToastProvider` is mounted once in `main.tsx`, around the router, so a toast survives navigation. Pages never place a
message box of their own.

- **Position:** one fixed viewport above the page content, bottom right on wide screens, full width at the bottom
  below 600 px. Opening a toast never shifts the layout. On narrow screens the auth layout keeps room for a two-line
  toast below its content, so the form, its primary action and its links can always be scrolled above a toast.
- **Lifetime:** confirmations close after 5 s; the timer pauses while a toast is hovered or focused (and while the
  window is in the background). Errors stay until the user closes them, submits again (form or fetcher) or follows a
  link to another page (`ToastRouteSync` in the root route). A new error replaces the old one instead of stacking.
  At most three toasts are visible; the oldest goes first.
- **Keyboard and screen readers:** F8 moves the focus to the toasts („Meldungen (F8)“), Tab reaches each toast and
  its close button, Escape closes the focused toast. Errors are announced assertively, confirmations politely. The
  close button's label is not part of the announcement. Swiping right also closes a toast.
- **Raising one:** components call `useToast()` (`toast.success(text)`, `toast.error(text)`). For an action's error
  result, `useErrorToast(result)` does that. A route action that ends in a redirect calls `toast` from
  `toastStore.ts` before redirecting. This replaces flags like `?registered` in the URL, so a reload or a shared link
  shows no message again.
- **Content:** plain strings, rendered as text. Error texts come from `api/errors.ts`, never from the server's
  `message`. Never credentials, codes, recovery codes or MFA secrets.

**What stays inline.** A message stays in the page when it is part of the page content rather than the outcome of an
action: it describes the state the page shows and must still be there when the user looks again. Examples: the
„Zwei-Faktor-Authentifizierung ist aktiv“ callout next to the recovery codes (`Notice`), a loader error that takes the
place of the content (appointments that could not be loaded on „Meine Termine“, free times on the booking and
rescheduling pages), the amber hints (limit of open appointments reached, change deadline passed), the error page's callout
(`ErrorPage.tsx`), field errors under their field (`FormField`, `aria-describedby`; after a failed submit the focus
still moves to the first invalid field) and `CopyButton`'s „Kopiert“.

**Inside a modal dialog, messages stay in the dialog.** A modal `Dialog`/`AlertDialog` makes everything outside it
inert and traps the focus: a toast would not be reachable with F8, and clicking it would count as a click outside and
close the dialog. So the errors of the cancel dialog and of `TimeDialog` (including the `409` view) and the
`TimeDialog` success view stay inside the dialog. Once a dialog closes on success, its outcome becomes a toast, as
after a cancellation.

### Form behaviour

1. **Validate on submit**, not on blur: users are not interrupted while filling in the form. `noValidate` replaces
   the browser's inconsistent bubbles with our own messages.
2. After a failed submit, **focus moves to the first invalid field**; its error is announced via `aria-describedby`.
3. **Client checks mirror the API contract** (`frontend/src/auth/validation.ts`) and only give early feedback. The
   server stays authoritative. Password length is counted in code points like the backend.
4. **`autocomplete` attributes** on every field (`username`, `email`, `current-password`, `new-password`, `name`),
   so password managers work. That matters because BR-01 encourages long passphrases.
5. **Failed login**: the e-mail stays, the password is cleared and focused.
6. Submission uses React Router actions (`<Form method="post">`, or a fetcher where one page holds several steps),
   so pending and error states follow one pattern on every screen.
7. **Defaults are prefilled** where the system has sensible ones (practice setup), so the common case is one click.

## 8. Security-driven design rules

| Rule                                                                                                      | Reason                                                                                                                                                                                                                                                                   |
| :-------------------------------------------------------------------------------------------------------- | :----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Styles live in CSS files using theme tokens; no `style` attributes, no CSS-in-JS.                         | Keeps a strict `style-src` CSP possible (#27). The three `<style>` elements that Radix adds at run time (scroll lock, ScrollArea, Select viewport) are allowed by a per-response nonce and two hashes, not by `'unsafe-inline'`.                                         |
| No external fonts, images, icons or scripts.                                                              | CSP `default-src 'self'`, no tracking by third parties, GDPR.                                                                                                                                                                                                            |
| User-facing error texts come from a fixed local map (`api/errors.ts`), never from the server's `message`. | Server details cannot leak into the UI (ADR-004).                                                                                                                                                                                                                        |
| Login shows one generic error for every failure.                                                          | Does not reveal whether an account exists (BR-03).                                                                                                                                                                                                                       |
| The registration confirmation is worded the same whether or not the e-mail was new.                       | The API answers `202` either way (BR-02); the UI must not hint otherwise.                                                                                                                                                                                                |
| Nothing from a form is written to `localStorage`/`sessionStorage` or the URL.                             | Acceptance criterion of #24 (covered by a test). Confirmations after a redirect are toasts held in memory, not URL flags (#72). The booking pages add the shown week and the doctor filter (`?week=…&doctor=…`): navigation state, a public doctor ID, no personal data. |
| Toasts show only fixed texts, rendered as text; never credentials, codes, recovery codes or MFA secrets.  | A toast is visible to anyone looking at the screen and is read out by screen readers.                                                                                                                                                                                    |
| Names and other server data are rendered as React text only.                                              | No `innerHTML`/`dangerouslySetInnerHTML` (ESLint rule); a test renders a doctor name containing HTML and checks that no element is created (#25).                                                                                                                        |
| Reasons are categories, never free text.                                                                  | BR-10: no symptoms or diagnoses are stored, and the field cannot carry injected content. The dialog says so („Details besprechen Sie in der Praxis“).                                                                                                                    |
| All dates and times are shown in the practice time zone (`Europe/Berlin`).                                | Working hours are defined there (BR-08); a patient abroad still sees the practice's clock. Week bounds are converted to UTC per date, so DST weeks work.                                                                                                                 |
| The TOTP secret and recovery codes live only in component state and are shown once.                       | BR-06, BR-07; they disappear when the user continues. The QR code is drawn locally, never by a web service.                                                                                                                                                              |
| MFA is mandatory for practice roles and offered once to patients; only patients can skip it.              | BR-05, BR-26. The skip is stored on the account (A36), not in the browser, so it holds on every device.                                                                                                                                                                  |
| No "forgot password" link that promises a reset.                                                          | Password reset by e-mail is out of scope; the page says to contact the practice instead.                                                                                                                                                                                 |

## 9. Language, voice and wording

**The UI is German.** The practice and its patients are in Germany, and patients must understand every step without
effort, including older people and people who are unwell. Code, comments and documentation stay in English.

- **German only, no i18n framework.** Texts are written directly in the components and in the error map
  (`api/errors.ts`). A translation library would add a dependency (SBOM, SCA) for a second language nobody has
  asked for; if one is needed later, the texts are easy to find.
- **`<html lang="de">`**, so screen readers pronounce the texts correctly and browsers hyphenate and spell-check in
  German.
- **Formal address „Sie“**, the norm for a medical practice. Friendly and direct, short sentences, no jargon
  („zweiter Faktor“ is explained on the MFA screen, not assumed).
- **Gender-neutral without special characters**: neutral nouns („Mitarbeitende“, „Praxisteam“) or both forms
  („Patientinnen und Patienten“). No gender star or colon: screen readers read them out awkwardly and they hurt
  readability for some users.
- **One verb per action**: „Anmelden“ (never „Einloggen“ or „Login“), „Registrieren“ / „Konto erstellen“,
  „Abmelden“ (never „Ausloggen“).
- **Errors say what to do**: „Bitte verwenden Sie mindestens 12 Zeichen.“ rather than „Ungültiges Passwort“.
- **Spelling**: „E-Mail-Adresse“, German quotation marks („…“) and the en dash (–) with spaces.
- **Formats** for later screens: dates as `23.10.2026`, times as `14:30 Uhr` (24-hour clock), weekdays written out
  („Freitag, 23. Oktober“). Use `Intl` with the locale `de-DE`, not hand-built strings.

## 10. Rollout and open points

1. **Done**: `/login` and `/register` as the reference.
2. **Done**: `/mfa` (code entry, enrolment with QR code and recovery codes) and `/setup` on the same `AuthLayout` and
   form patterns.
3. **Done**: `AppLayout` (header, navigation, account menu) and the patient screens `/appointments` (overview),
   `/appointments/book` and `/appointments/:id/reschedule` (#25).
4. **Done, `/staff` (#176)**: working hours per weekday (up to 5 ranges, 5-minute steps, Europe/Berlin) and whole-day
   absences of one doctor. Staff choose the doctor (`?doctor=<id>`); a doctor sees only their own plan, and the
   backend enforces that as well. The checks in `src/staff/schedule.ts` only save a round trip: the server decides.
   Errors use the fixed texts of the page, never the server message. Not built: absences with times of day (the API
   allows them; the page lists them but creates whole days only).
5. **Done, `/staff/appointments` (#178)**: the practice's appointment list (one week, doctor and status filter in the
   query string), booking for a patient by e-mail or for a guest by name and phone, cancel and reschedule until the
   start (BR-11, BR-22). It reuses `AvailabilityBrowser` and `AppointmentCard`; `StaffTimeDialog` replaces
   `TimeDialog` because the practice speaks about a third person and has no online deadline. The patient or guest is
   shown under each card; guest contact data is typed into a form with `autocomplete="off"` and never put into the
   URL. Texts come from a fixed map in `src/staff/appointments.ts` (e.g. a `404` on a booking means the patient
   e-mail), never from the server. `DOCTOR` sees the list and may cancel or move, but does not book (A08 is
   `PATIENT` and `STAFF` only).
6. **Done, `/admin` (#177)**: the accounts with the filters role and status, paging (20 per page, in the query
   string), role change, deactivation and reactivation, each behind a confirmation dialog that shows its own error
   (a toast would be inert behind a modal). **Invitations** (A16) are the only way to create staff, doctor and admin
   accounts: the form asks for name, e-mail address and role (`STAFF`, `DOCTOR`, `ADMIN`, never `PATIENT`). The
   one-time token is shown once, with the note that it is not shown again and that nothing is sent by e-mail; it lives
   only in the result of that submit, so the next navigation removes it, "Token ausblenden" removes it at once, and it
   never goes into a URL. A patient account offers the role change too, because the refusal
   (`ROLE_CHANGE_NOT_ALLOWED`) is the backend's decision and its message teaches the admin that practice accounts come
   from invitations. **MFA reset** (A25, #226): "Zwei-Faktor zurücksetzen" on every other account with a second
   factor, behind a confirmation that says what follows (authenticator and recovery codes void, all sessions end, a
   practice account enrols again at the next login, only after recognising the person). It depends on `mfaEnabled`,
   not on a feature flag: until #207 no account can enrol on a real system, so the button does not show there. The
   own account never gets it (BR-16). Each account also links to its entries in the audit log ("Protokoll").
   Not built: the "MFA required" banner of #26. With #207 a practice account without MFA gets
   `MFA_ENROLLMENT_REQUIRED` and the guard sends it to `/mfa`, so it never reaches `/admin` and the banner would
   never show.
7. **Done, `/admin/audit` (#226)**: the audit log (A21, FR-28), read-only, newest first, a second tab "Protokoll" for
   `ADMIN`. Filters in the query string: action, outcome, person (`actor`, set by the link from an account and
   removable) and a range of practice days (`from` and `to` both included; sent as UTC bounds, `to` as the start of
   the next day because the contract's `to` is exclusive). A range that ends before it starts is explained at the
   field and not sent. A typed date counts only once it is complete (from 1900 on): a date field reports the year
   digit by digit (0002, 0020, …), and those must not become filters; leaving a field empty removes its filter. 20 entries per page; "Weiter" stops at the contract's maximum offset of 10 000 with the hint to
   narrow the days. The log holds IDs, not names: a person and a target show as type and the last 8 characters of the
   ID ("Konto 3f9c2a1b"), the own entries as "Sie", an anonymous request as "Unbekannt".
8. **Done, `/account` (#65)**: every role sees its e-mail address, name and role, and the state of the two-factor
   sign-in ("aktiv" or "nicht eingerichtet"; practice roles are told it is mandatory and cannot be turned off).
   **Change password** (A23) takes the current password, the new one and a repeat with the same length hint as the
   registration; a saved change empties the fields and says that all other sessions ended (BR-15), and the errors are
   toasts from the fixed map (`REAUTHENTICATION_FAILED` has its own text). **Delete the account** (A24) is shown to
   patients only: it explains the consequences, asks for the password in an `AlertDialog` that shows its own error
   (a toast would be inert behind the modal) and ends at `/login` with a notice. Linked from the account menu in the
   header ("Mein Konto"). **Setting up the second factor later** (A05, a patient who has none, for example after
   declining the offer): the button "Zwei-Faktor-Anmeldung einrichten" opens `/account/mfa`, which shows the steps of
   the login offer (password again, QR code and key, first code, recovery codes once) inside the app. It has no
   "decline" and no logout, only "Abbrechen und zurück zum Konto", and ends at `/account`. Practice roles and patients
   with a second factor are sent to `/account`; the page does not revalidate after the confirmation, so the guard does
   not leave before the recovery codes were shown. Until the box "Ich habe die Codes sicher aufbewahrt" is ticked, a
   click on the header, the back button or a logout opens the dialog "Codes noch nicht gesichert" ("Hier bleiben" or
   "Ohne Sichern verlassen"), and a reload or closing the tab triggers the browser's own warning: the codes are shown
   once and cannot be made again (BR-07), and MFA is already on. The login flow has the same guard. Turning the second
   factor off is not part of the contract.
9. **Done, the password reset screens (#62)**: the public page `/forgot-password` ("Passwort zurücksetzen", linked
   from the login page as "Passwort vergessen?") takes the e-mail address, the code `xxxxx-xxxxx` and a new password
   with the hints of the registration; it brings the code into shape (blanks, capitals, a missing dash), shows one text
   for every `400 INVALID_RESET_CODE` and never what the server wrote, handles `429`, and leads to the login page
   without logging in. The code and the password live in the form data of one request: not in the URL, not in storage,
   not in the action's result. A code is issued (A34) in two places, both showing it **once** (`ResetCodeNotice`: the
   code, its expiry, a copy button, "Code ausblenden"; never in a toast): `/staff/reset-codes` for `STAFF` (an e-mail
   field and nothing else, no patient search; a `404` says "kein passendes Patientenkonto" for an unknown address and
   for one that is not a patient) and a dialog "Passwort-Code" on every other active account in the admin list. The
   page's result is gone with the page; the dialog resets its fetcher once it has closed. While a code is being
   issued the dialog cannot be closed (Escape and "Abbrechen" do nothing), and on the staff page the button is off
   and the field read-only while a code is shown (a second submit would make the code already read out invalid).
   The screens are tested against the contract and the mock and were checked end to end against the backend of
   #61. The three ways in (the link on the login page, the staff tab and the admin button) hang on
   `PASSWORD_RESET_ENABLED` in `src/features.ts`, which is on since #61; against a backend without the two
   endpoints every address would be reported as "kein passendes Patientenkonto".
10. **Done, `/invitation` (#179)**: a person who got a token from the admin page enters it with a new password
    (the rules and hints of the registration); the page is for guests (a signed-in user is sent away) and is linked from
    the login page ("Einladung annehmen"). The token is cleaned of blanks and line breaks from copying and checked
    locally (43 base64url characters, case kept). One text covers an unknown, an expired and a used token
    (`400 INVALID_INVITATION`, never the server's text), `409 CONFLICT` says that the address has an account now, `422`
    and `429` have their own texts. After an answer with an error the passwords are cleared, and the token too only when it is of no
    use any more (`INVALID_INVITATION`, `CONFLICT`); after `422`, `429` or a network failure it stays, because it is still
    valid and may have been dictated over the phone. A refusal on the page itself keeps everything. The token and the password travel in the body of a POST: not in the URL, not in
    storage, not in the result. The endpoint does not log in, so a success leads to the login page with a notice that
    the second factor is set up at the first login. The backend (#55) is not built, so the page is checked against the
    contract and the mock.
11. **Later**: dark mode. All colours are tokens, so it is mostly a matter of setting `appearance` on `<Theme>` and
    checking the brand panel.

Open questions for review: wording of the brand claim and highlights, and whether the name field belongs in
registration.
