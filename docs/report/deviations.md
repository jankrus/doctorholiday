# Deviations from the exam brief and from our own decisions

The brief allows deviations "sofern sie schlüssig begründet und reflektiert werden". This file lists every deviation, why it was made and what we accept as a consequence. Add an entry in the same PR that introduces a deviation (AGENTS.md, rule 9).

Brief §5e ("Erklärung aller nicht-sicheren Parts mit Begründung") draws on this file and on the residual risks named in [roles-and-permissions.md](../architecture/roles-and-permissions.md).

## D-01: Vite 8 and Vitest 5 instead of Vite 5 and Vitest 3

- **Decided in:** [ADR-004 §3.1](../architecture/adr/ADR-004-frontend-libraries.md), deviating from [ADR-001 §3.1](../architecture/adr/ADR-001-tech-stack.md).
- **Why:** `npm audit` reports HIGH (Vite) and CRITICAL (Vitest/tinypool) advisories against the latest Vite 5 and Vitest 3 that are fixed only in newer majors. A project whose quality gate blocks on CVSS ≥ 7.0 should not start on vulnerable tooling.
- **Consequence:** Node.js ≥ 22.13 is required (≥ 22.22 since D-13). React stayed at 18 and ESLint at 8 as decided in ADR-001; React moved to 19 later (D-13). Both tools are build and test tooling only and never reach the nginx image.
- **Follow-up:** ADR-001 §3.1 still names Vite 5. Mark it as superseded by ADR-004.

## D-02: `argon2-cffi` directly instead of `passlib`

- **Decided in:** PR [#73](https://github.com/jankrus/doctorholiday/pull/73) (not merged yet), deviating from ADR-001 §3.1 and AGENTS.md.
- **Why:** `passlib` is unmaintained (last release 2020) and imports the deprecated `crypt` module. Argon2id stays the hashing algorithm; only the wrapper library is dropped (fewer dependencies, smaller SCA surface).
- **Consequence:** none for the security properties. ADR-001 and AGENTS.md must be updated when #73 merges.

## D-03: `python:3.12-alpine` instead of distroless or Chainguard for the backend image

- **Decided in:** [#28](https://github.com/jankrus/doctorholiday/issues/28), deviating from [ADR-001 §3.2](../architecture/adr/ADR-001-tech-stack.md), which names `cgr.dev/chainguard/python` or `gcr.io/distroless/python3`.
- **Why:** The backend needs Python 3.12 (`requires-python = ">=3.12,<3.13"`, [ADR-002](../architecture/adr/ADR-002-python-package-manager.md)). The Distroless Python images ship 3.11 (Debian 12) or 3.13 (Debian 13), not 3.12. Chainguard publishes version tags such as `3.12` only for paying customers; its free `latest` tag moves to a newer Python and cannot be reproduced. `python:3.12-alpine`, pinned by digest, is the smallest official image with the right interpreter.
- **Consequence:** The image still has a shell (`/bin/sh`) and `apk`. To reduce the surface the runtime stage removes `pip`, `setuptools` and `wheel`, runs as a numeric non-root user, needs no capabilities and works with a read-only root filesystem. The build installs only hash-locked wheels (`uv sync --locked --no-build`). Trivy reports no HIGH or CRITICAL finding.
- **Production alternative:** a distroless image with a matching Python version, or a Chainguard subscription.

## D-04: `apk upgrade` in the frontend image build and mainline nginx for the frontend image

**Status (#98, 14 December 2026): the backend no longer upgrades, the frontend still does.** The text below is the original reasoning; this paragraph says what remains of it.
- **Backend:** `apk upgrade` is removed. The pinned `python:3.12-alpine` (digest of 2026-12-08, same Python 3.12.16) has no HIGH or CRITICAL finding; the previous digest (2026-11-05) had 26. The build depends on the base digest and the sources only. The price is that a base that lags behind Alpine makes the Trivy gate block the release until Dependabot's weekly base image pull request is merged; that is the intended way for fixes to arrive.
- **Frontend:** `apk upgrade` stays. Measured on 2026-12-14 with the Trivy of the pipeline: every tag of `nginxinc/nginx-unprivileged` (`alpine`, `mainline-alpine`, `stable-alpine`, `alpine-slim`) was last built on 2026-10-19 and carries 27, 27, 33 and 10 HIGH or CRITICAL findings (`libcrypto3`, `musl`, `busybox`, `libexpat`, `brotli-libs` and others) that Alpine has fixed. The official `nginx:alpine` (built 2026-12-09, nginx 1.31.11) is much fresher but still has 3 (`busybox`, `busybox-binsh`, `ssl_client`), so it would not remove the need either, and it is a different base (it runs as root by default; ADR-001 chose the unprivileged one). The base image regularly lags behind Alpine, which is the case the issue names for keeping the upgrade.
- **Rebuild cadence:** Dependabot proposes base image updates for both Dockerfiles every week (`.github/dependabot.yml`, ecosystem `docker`); every merged update runs the pipeline (build, scans, gate, signature, evidence). No scheduled rebuild without a base update: with pinned digests it would produce the same image. For the frontend the weekly update is the point at which `apk upgrade` can be dropped, if the `nginx-unprivileged` image is rebuilt more often than it is today.

- **Decided in:** [#28](https://github.com/jankrus/doctorholiday/issues/28).
- **Why (original):** The pinned base images are a few weeks old when they are built. Trivy then reports HIGH and CRITICAL findings in Alpine libraries (for example `krb5-libs`, `libexpat`, `libcurl`, `musl`) whose fixes Alpine has already published. The quality gate (brief §3e) would block every build. Both runtime stages therefore run `apk upgrade --no-cache`. The frontend uses the mainline `nginxinc/nginx-unprivileged:alpine` (ADR-001), because the 1.28 stable line carries nginx findings without a fix in its package repository.
- **Consequence:** An image is no longer a pure function of the base digest and the sources: it also depends on the Alpine package index at build time. Measured in #34: two clean builds of the frontend image have 12 of 13 layers bit-identical (with `SOURCE_DATE_EPOCH` and timestamp rewriting); the `apk upgrade` layer is the only one that differs, so the image digest differs between builds. Reproducibility is restored by the digest of the *built* image (pushed and signed in #34, #35) and by the SBOM, which lists the exact package versions (#32). Two builds on different days can differ in patch versions.
- **Production alternative:** rebuild images on a schedule and bump the base digest through Dependabot (#46) instead of upgrading inside the build.

## D-09: Evidence is published to the `evidence` branch, copied into `main` before the submission (#44)
The brief wants `/evidence/` in the repository. The issue text assumed that the pipeline commits to `main`. The ruleset of `main` requires a reviewed pull request and has no bypass actor; letting the pipeline push to `main` would need one and would weaken the protection of the branch that holds the pipeline definition itself. The `evidence` job therefore pushes to the orphan branch `evidence` (only the `evidence/` tree, files named `<run number>-<short sha>-<file>`, never overwritten). `make evidence-sync` copies that tree into `main` for a normal pull request before the submission; `make package` (#51) reads from `main`. Consequence: until that pull request, `main` shows only the placeholder READMEs in `evidence/`.

## D-10: No upload to the public Rekor transparency log (#35)
The issue lists the Rekor upload as the default and asks for a decision. Images are signed **key-based** (the brief's submission needs the public key and a signature bundle per image, §7b-i-5/6), so there is no identity that a transparency log would make auditable beyond the key itself. An upload would publish the image names and digests of a private project in a public log, make every verification depend on the availability of rekor.sigstore.dev and make an offline check (the submission is verified on a laptop) impossible. cosign 3 therefore signs with a signing config without log services (`infrastructure/signing/signing-config.json`) and verification uses `--insecure-ignore-tlog`. Consequence: no third party can prove *when* a signature was made; the signature still proves *who* (the key holder) and *what* (the digest). Details in [signing.md](../architecture/signing.md).

## D-11: Deployment smoke test without booking, no commit-back of digests (#43)
The issue asks for a smoke test that registers the first admin, sets a doctor's working hours and books an appointment as a patient, and for a job that commits the deployed digests back to `infrastructure/k8s`. Two parts are not done:
- **Booking in the smoke test.** A doctor account only comes into existence through an invitation or a role change (#55, #18), which are not implemented yet, so the cluster has no doctor whose hours could be set. `scripts/smoke-test.sh` checks the first-admin rule, patient registration and login, the read endpoints, authorisation and logout instead. The booking flow is covered by the backend's database tests. When #55 and #18 are in, the smoke test gets the missing steps.
- **Commit-back of digests.** Like the evidence (D-09), a bot that writes to `main` would need a bypass of the ruleset. The deployed digests are in the `deploy` artifact, the job summary and `evidence/<image>/run/…-image-ref.txt`; the committed manifests keep the local tag `dev`, and `scripts/k8s-registry-overlay.sh` produces the manifests for a digest on demand. Consequence: the repository does not reference the last deployed digest; the evidence does.

## D-12: The history scan of Gitleaks skips the `evidence` branch; its files are scanned before they are published (#33, #44)
The `secrets` job scanned all refs twice (JSON and SARIF report). The `evidence` branch holds the reports of every run and grows with it: 204 MB after two weeks, almost all of the 200 MB that Gitleaks had to read. One pass took 6 to 7.5 minutes, the job reached its limit of 15 minutes and every pull request failed its `scan (secrets)` check (all open pull requests on 2026-12-04, while the release runs on `main` were at 12 minutes). The history scan now excludes `refs/remotes/*/evidence` and `refs/heads/evidence` and takes about 3 seconds per pass. The branch is not left unchecked: the `evidence` job (and that of the gate demonstration) runs `scripts/scan.sh evidence evidence-out` on the files of the run **before** `scripts/publish-evidence.sh`; a finding stops the job and nothing is published. Every file on the branch has therefore been scanned once, when it was created, and the files that `make evidence-sync` brings into `main` are scanned again as part of that pull request. Consequence: a secret that someone pushes to the evidence branch by hand is not found by the pipeline. The branch can only be written by the `evidence` job (the ruleset protects `main` only); restricting it further is an open point. Tested on a clone of the repository: 161 commits in 3 seconds instead of 6 minutes, a planted token in a normal file is still found, and the real files of run 144 pass the directory scan while a planted token in the same directory fails it.

## D-13: React 19 and React Router 8 instead of React 18 (#171)

- **Decided in:** [#171](https://github.com/jankrus/doctorholiday/issues/171), deviating from [ADR-001 §3.1](../architecture/adr/ADR-001-tech-stack.md) (React v18); recorded in [ADR-004 §5](../architecture/adr/ADR-004-frontend-libraries.md).
- **Why:** Dependabot could not update React or React Router any more (React Router 8 needs React ≥ 19.2.7 and Node ≥ 22.22), so security fixes of the router would only come as backports to 7. All UI libraries in use declare React 19 in their peer ranges (Radix Themes 3.3, `@radix-ui/react-toast` 1.3, Testing Library 16.3), so the upgrade needs no `--legacy-peer-deps` and no `overrides`.
- **Consequence:** Node.js ≥ 22.22 for development and CI (`frontend/.nvmrc`, `engines`); the frontend image already builds with Node 22.23. Versions chosen with the 7-day cooldown of #96: React 19.3.1, `@types/react` 19.3.3, `@types/react-dom` 19.3.0, React Router 8.5.3 (8.5.4 was 5 days old). The code needed no change; the bundle is the same set of runtime packages.

## Scanner exceptions (#33)

Findings are never hidden silently. Every ignore entry lives in one of the files below, with a justification, and is listed here. Anything not listed is scanned and counted.

| Scanner | Ignored | Where | Justification |
| :--- | :--- | :--- | :--- |
| Gitleaks | (1) the reports of Gitleaks (`evidence/<image>/secrets/*-gitleaks.sarif` and `.json`) and of the gate (`evidence/<image>/run/*-quality-gate.json`); (2) the single line `ENV GPG_KEY=<public key id of the Python release signing key>` | `.gitleaks.toml` (two global `[[allowlists]]`) | The `evidence` branch holds the output of our scanners and Gitleaks scans all refs. (1) The SARIF report lists the description of every rule and the JSON and gate reports quote earlier findings; the scanner runs with `--redact`, so none contains a secret value (20 false findings per run of `sourcegraph-access-token`). (2) The Trivy image reports list the layer history of the python base image, which sets `ENV GPG_KEY=` to the public id of the Python release signing key (the key id is not a secret). Found by the gate demonstration (#36) and by the first failed gate run on main. Any other finding in these files, and every finding elsewhere, still counts. |
| Semgrep | `**/*.test.ts`, `**/*.test.tsx`, `backend/tests/` | `.semgrepignore` | Tests contain fixed dummy values (TOTP secrets, one-time codes, passwords) that the generic-secret rule (`detected-generic-secret`) flags, 4 findings in `MfaPage.test.tsx`, and test-only constructs that the Python packs flag (5 warnings: `hardcoded-password-default-argument`, `len-all-count`, `dynamic-urllib-use-detected`). None is a real credential or runs in production, and test files are not part of any image. |
| Semgrep | `frontend/dev-mock-api.ts` | `.semgrepignore` | Mock of the API that only the Vite dev server loads (`vite.config.ts`), never built into the image. Its demo TOTP secret is a fixed dummy value (`detected-generic-secret`). |
| Semgrep | rule `python.lang.compatibility.python37.python37-compatibility-importlib2` | `scripts/scan.sh` (`--exclude-rule`) | Flags `importlib.resources` as unavailable before Python 3.7. The backend runs on Python 3.12 only (`requires-python`). |
| Trivy | none | `.trivyignore` (empty) | No vulnerability is ignored. |
| Gitleaks | none | `.gitleaks.toml` (default rules, no allowlist) | No leak is ignored. |

## Planned or likely deviations (not decided yet)

| ID | Topic | Note |
| :--- | :--- | :--- |
| D-05 | Signature verification at cluster admission (#45) | Done for `IMAGE_SOURCE=registry` (the deploy job): Kyverno and a ValidatingAdmissionPolicy, see [signing.md](../architecture/signing.md). Not for the local, unsigned `dev` build of `make up`. Kyverno's own images are referenced by tag in its release manifest (like Calico); the manifest is pinned by SHA-256. |
| D-06 | Self-signed TLS certificate on the kind ingress (#40) | No public CA for a local cluster. Clients must trust the certificate manually. |
| D-07 | First-admin bootstrap without a setup token | Brief §4 demands that the first login becomes admin. Residual risk is documented in roles-and-permissions.md. |
