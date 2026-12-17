# STRIDE Selection: Three Categories Implemented, Three Justified

The exam brief (§2) asks that only **three** of the six STRIDE categories are implemented or partially implemented, and that the other three are not implemented for a documented reason. This document records the choice, links each selected category to its implementing issues and verification, and justifies the other three.

- **Issue:** [#9 – Select 3 STRIDE categories to implement and justify the other 3](https://github.com/jankrus/doctorholiday/issues/9)
- **Grading:** Threat Modeling → *STRIDE-Bedrohungsanalyse mit Umsetzung* (6 points); brief §2.
- **Builds on:** [stride.md](stride.md) (89 threats TH-01 … TH-89; the column *Sel.* marks the selected threats), [security-requirements.md](../architecture/security-requirements.md).

## 1. Decision

| Category | Decision | One-line reason |
| --- | --- | --- |
| **S**poofing | **Selected**, see [section 2.1](#21-spoofing-s) | Login is mandatory in the brief; stolen identities are the entry point to everything else. |
| **E**levation of privilege | **Selected**, see [section 2.2](#22-elevation-of-privilege-e) | Role model, object-level checks and Kubernetes least privilege are mandatory in the brief and carry the most severe impact. |
| **I**nformation disclosure | **Selected**, see [section 2.3](#23-information-disclosure-i) | Appointment data is health data; the brief names error handling without leaks and no hard-coded secrets. |
| **T**ampering | Not selected, see [section 3.1](#31-tampering-t) | Largest number of threats, but the strong controls belong to other requirements (SR-03, SR-06, SR-07). |
| **R**epudiation | Not selected, see [section 3.2](#32-repudiation-r) | No High-rated threat; only a basic audit log is needed. |
| **D**enial of service | Not selected, see [section 3.3](#33-denial-of-service-d) | Local single-node cluster without internet exposure; real flood protection needs infrastructure out of scope. |

**What "selected" and "not selected" mean here.** *Selected* categories get threat-driven mitigations with a verification method per threat. *Not selected* categories get no dedicated countermeasure beyond what the project builds anyway for other requirements. These controls are honestly named in section 3 and they reduce the risk, but they are not implemented because of this analysis. The residual risk is accepted and explained.

The numbers: 46 of the 89 threats belong to the selected categories and 43 to the others (counts in [stride.md](stride.md#4-summary)).

## 2. Selected categories

For every selected category: threats, implementing issues, how to verify them, and the state today. *Merged* means the issue is closed on `main`; on 17 December 2026 every implementing issue of the three categories is merged.

### 2.1 Spoofing (S)

**Threats:** TH-01, TH-03, TH-05, TH-07, TH-11, TH-23, TH-24, TH-35 are the active ones; TH-09, TH-17 and TH-41 are accepted (operator machine and local scope), and TH-89 is accepted as a residual risk (the identity check before a password reset code is organisational, see below).

| Threat | Mitigation | Issues | Verification | State |
| --- | --- | --- | --- | --- |
| TH-01, TH-23 Credential stuffing, brute force | Argon2id, 12+ character policy, common-password check, rate limit per IP and account with lockout, generic errors | [#14](https://github.com/jankrus/doctorholiday/issues/14), [#76](https://github.com/jankrus/doctorholiday/issues/76)–[#79](https://github.com/jankrus/doctorholiday/issues/79) | Integration tests: identical response for wrong e-mail and wrong password; 6th failed login returns `429`; no password or hash in logs | Implemented (login, sessions, limits and password reset; MFA optional for patients, BR-26) |
| TH-24 Session hijacking and fixation | Random 256-bit token stored as SHA-256, `__Host-` cookie with `HttpOnly; Secure; SameSite=Strict`, ID rotation, idle and absolute timeout, server-side logout | #14, [#19](https://github.com/jankrus/doctorholiday/issues/19) | Tests: cookie flags, old session ID invalid after login, logged-out session rejected | Implemented |
| TH-03, TH-05 Takeover of staff and admin accounts | Mandatory TOTP MFA, recovery codes, admin bootstrap in one locked transaction, MFA enrolment forced for the first admin | [#21](https://github.com/jankrus/doctorholiday/issues/21), [#55](https://github.com/jankrus/doctorholiday/issues/55), [#15](https://github.com/jankrus/doctorholiday/issues/15) | Tests: staff session in `MFA_ENROLLMENT_REQUIRED` receives `403` elsewhere; two simultaneous first logins give one admin | Implemented (mandatory TOTP and recovery codes, #21; bootstrap race tested; accounts only by invitation, #55) |
| TH-11 Forged client IP | Ingress sets the client IP, backend trusts only the proxy | [#75](https://github.com/jankrus/doctorholiday/issues/75), [#40](https://github.com/jankrus/doctorholiday/issues/40) | Test: forged `X-Forwarded-For` does not change the rate-limit key | Implemented (#75): tests and code, checked in the cluster (`externalTrafficPolicy: Local` on the Traefik Service) |
| TH-35 Impersonated GitHub Action | Actions pinned by commit SHA, Dependabot for actions | [#31](https://github.com/jankrus/doctorholiday/issues/31), [#46](https://github.com/jankrus/doctorholiday/issues/46) | Script check: every `uses:` is a 40-character SHA | Implemented |
| TH-07 Impersonated developer | Pull request with review of another person, GitHub 2FA | [#48](https://github.com/jankrus/doctorholiday/issues/48) (merged), #31 | Ruleset `protect-main` (enforcement needs GitHub Pro on a private repository) | Partially (ruleset `protect-main` active; required status checks not set) |
| TH-89 Caller poses as a patient to get a reset code | Identity check by the issuer (organisational, cannot be enforced in code); code shown once to the issuer, 15 minutes, single use, 5 attempts, per-IP limit, revoked by deactivation, password change and deletion, sessions ended, MFA data left untouched (a code alone will not pass MFA once #21 enforces it), issuer audited | [#61](https://github.com/jankrus/doctorholiday/issues/61), [#78](https://github.com/jankrus/doctorholiday/issues/78) | Integration tests of the code rules and the limit (`backend/tests/db/test_password_reset.py`); the check itself is not testable | Accepted (residual risk, brief §5e) |

**Merged issues for this category:** [#14](https://github.com/jankrus/doctorholiday/issues/14) (login and sessions), [#15](https://github.com/jankrus/doctorholiday/issues/15) (first admin), [#21](https://github.com/jankrus/doctorholiday/issues/21) (MFA), [#24](https://github.com/jankrus/doctorholiday/issues/24) (auth screens in the frontend), [#48](https://github.com/jankrus/doctorholiday/issues/48) (ruleset), [#55](https://github.com/jankrus/doctorholiday/issues/55) (invitations) and [#61](https://github.com/jankrus/doctorholiday/issues/61) (password reset).

### 2.2 Elevation of privilege (E)

**Threats:** TH-16, TH-22, TH-32, TH-33, TH-34, TH-40, TH-46.

| Threat | Mitigation | Issues | Verification | State |
| --- | --- | --- | --- | --- |
| TH-32 IDOR and role bypass | Default-deny RBAC from the permission matrix, object-level checks against the session, foreign objects return `404` | [#16](https://github.com/jankrus/doctorholiday/issues/16), [#22](https://github.com/jankrus/doctorholiday/issues/22) | Role × endpoint test matrix generated from `x-roles`; test that fails for a route without a rule; IDOR tests between two patients | Implemented (default deny, role matrix, IDOR test, admin API (#18) and the audit of every denial (#100)) |
| TH-33 Bootstrap race, role self-assignment | Locked single-row bootstrap, roles only by invitation or admin endpoint, last-admin protection, `extra="forbid"` | [#15](https://github.com/jankrus/doctorholiday/issues/15), [#18](https://github.com/jankrus/doctorholiday/issues/18), #55 | Concurrency test; test that a `role` field in registration is rejected | Implemented (bootstrap race and last-admin protection under concurrency tested, #15, #18; the role comes only from the invitation, #55) |
| TH-34 Admin reads health data | 30-minute TBAC grant with a purpose, checked on every request, audited | #55 | Test: `403 ACCESS_GRANT_REQUIRED` without a grant and after expiry | Implemented (grant with a purpose through A19, checked on every request; activation, accesses and expiry audited, #55) |
| TH-22, TH-46 Container escape, ServiceAccount token abuse | `runAsNonRoot`, read-only root filesystem, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`, seccomp RuntimeDefault, no mounted API token, no Role bindings | [#28](https://github.com/jankrus/doctorholiday/issues/28), [#37](https://github.com/jankrus/doctorholiday/issues/37), [#38](https://github.com/jankrus/doctorholiday/issues/38) | Manifest check in CI for the four security-context fields; `kubectl auth can-i --list` for the ServiceAccounts | Implemented |
| TH-40 Over-privileged CI token | Top-level `permissions: {}`, write rights per job only | #31 | Workflow lint: no job has broader permissions than listed | Implemented |
| TH-16 Controller compromise | Traefik (maintained, [ADR-005](../architecture/adr/ADR-005-ingress-controller.md)) watches only the namespace `doctorholiday` through a namespaced Role, so it has no access to other namespaces' secrets; own namespace under Pod Security `restricted`, non-root, read-only filesystem, image pinned by digest | [#40](https://github.com/jankrus/doctorholiday/issues/40), [#41](https://github.com/jankrus/doctorholiday/issues/41) | `kubectl auth can-i` for the controller's ServiceAccount shows no cluster-wide secret access; manifest check for the security context | Implemented |

**Merged issues for this category:** [#15](https://github.com/jankrus/doctorholiday/issues/15) (first admin), [#16](https://github.com/jankrus/doctorholiday/issues/16) (authorisation), [#18](https://github.com/jankrus/doctorholiday/issues/18) (admin API), [#55](https://github.com/jankrus/doctorholiday/issues/55) (invitations and TBAC) and the Kubernetes issues #37 to #41. The acceptance criterion "at least one merged implementation issue" holds (see [section 5](#5-open-points)).

### 2.3 Information disclosure (I)

**Threats:** TH-14, TH-20, TH-28, TH-29, TH-38, TH-44, TH-49, TH-53, TH-57, TH-61, TH-65, TH-67, TH-71, TH-74 and the flows that carry secrets, logs or artefacts (TH-67, TH-71, TH-74, TH-76 … TH-88).

| Threat | Mitigation | Issues | Verification | State |
| --- | --- | --- | --- | --- |
| TH-28 Errors leak internals | One error schema with request ID, no docs endpoints, log redaction, no bodies logged, path without query string | [#11](https://github.com/jankrus/doctorholiday/issues/11) (merged), [#13](https://github.com/jankrus/doctorholiday/issues/13) | Tests trigger `500` paths and assert the generic body; test that logs contain no secrets; `/docs`, `/redoc`, `/openapi.json` return `404` | Implemented |
| TH-29 User enumeration | `202` on register, identical `401`, hash computed in every case | #14 | Tests compare response and timing class | Implemented |
| TH-20 Secrets or internals in the frontend | No `VITE_*` variables, no source maps, error texts from a fixed local map | [#23](https://github.com/jankrus/doctorholiday/issues/23) (merged), [#27](https://github.com/jankrus/doctorholiday/issues/27) (merged) | `grep` over `dist/`; ESLint rules | Partially (no automated bundle scan) |
| TH-57, TH-38, TH-65, TH-80, TH-84 Secrets in the repository, logs or CI | `.env.example` placeholders, push protection, Gitleaks over the full history, secrets scoped to the sign job | [#30](https://github.com/jankrus/doctorholiday/issues/30), [#33](https://github.com/jankrus/doctorholiday/issues/33), [#35](https://github.com/jankrus/doctorholiday/issues/35) | Gitleaks: 0 findings on the full history (pipeline gate); manifest check: only `secretKeyRef` | Implemented |
| TH-44, TH-53, TH-76, TH-77, TH-86 Secrets in the cluster | Generated at deploy time, mounted only where needed, minimal RBAC, startup validation without printing values | #30, [#37](https://github.com/jankrus/doctorholiday/issues/37), [#39](https://github.com/jankrus/doctorholiday/issues/39), [#42](https://github.com/jankrus/doctorholiday/issues/42) | Manifest check; test that invalid configuration logs names only | Partially (TH-53: etcd encryption accepted) |
| TH-49 PHI and hashes in the database | Argon2id hashes, TOTP secrets encrypted, separate `credentials` table, data minimisation | [#12](https://github.com/jankrus/doctorholiday/issues/12), #21 | Test: DB columns are not plain text; code review of the table layout | Partially (Argon2id hashes, TOTP secrets encrypted with AES-256-GCM, #21; volume encryption accepted) |
| TH-67, TH-14 Traffic in transit | HTTPS only, HSTS, `Secure` cookie, `no-store` for personal data, TLS key as a Secret | #40, #19 | `curl -k -I` shows TLS and headers on the running cluster | Implemented |
| TH-71, TH-74 Plain traffic inside the cluster | NetworkPolicy default deny; no TLS inside (accepted) | [#41](https://github.com/jankrus/doctorholiday/issues/41) | Network test: pod without allow rule cannot reach backend or database | Accepted |
| TH-61, TH-81, TH-82 Private artefacts | No secret in the repository or its history, read-only `imagePullSecret` for a later switch to private | [#28](https://github.com/jankrus/doctorholiday/issues/28), [#34](https://github.com/jankrus/doctorholiday/issues/34) | Gitleaks over the whole history; the image layers are not scanned for secrets (Trivy runs the vulnerability scanner only) | Partially (TH-61 accepted: repository and packages stay public by decision, D-14) |
| TH-87, TH-88 Verbose health output, secrets in logs | Status word only on probes; structured logs with redaction, no bodies, path without query string | #11, [#20](https://github.com/jankrus/doctorholiday/issues/20) | Tests on `/healthz` and `/readyz` bodies; test that logs contain no secrets | Implemented |

**Merged issues for this category:** [#11](https://github.com/jankrus/doctorholiday/issues/11) (backend skeleton), [#12](https://github.com/jankrus/doctorholiday/issues/12) (schema and data access), [#13](https://github.com/jankrus/doctorholiday/issues/13) (error handling), [#14](https://github.com/jankrus/doctorholiday/issues/14) (login and sessions), [#19](https://github.com/jankrus/doctorholiday/issues/19) (HTTP hardening), [#20](https://github.com/jankrus/doctorholiday/issues/20) (audit log), [#21](https://github.com/jankrus/doctorholiday/issues/21) (MFA), [#23](https://github.com/jankrus/doctorholiday/issues/23) (frontend skeleton), [#27](https://github.com/jankrus/doctorholiday/issues/27) (frontend hardening and CSP), [#28](https://github.com/jankrus/doctorholiday/issues/28) (Dockerfiles), [#30](https://github.com/jankrus/doctorholiday/issues/30) (secret management), [#33](https://github.com/jankrus/doctorholiday/issues/33) (SAST, SCA and Gitleaks), [#34](https://github.com/jankrus/doctorholiday/issues/34) (images to GHCR), [#35](https://github.com/jankrus/doctorholiday/issues/35) (signing), [#48](https://github.com/jankrus/doctorholiday/issues/48) (secret scanning with push protection) and the Kubernetes issues [#37](https://github.com/jankrus/doctorholiday/issues/37), [#39](https://github.com/jankrus/doctorholiday/issues/39) to [#42](https://github.com/jankrus/doctorholiday/issues/42).

## 3. Justification for the three other categories

The three remaining categories are not implemented as dedicated, threat-driven countermeasures. For each: reason, what is covered anyway, residual risk, and what a production system would add. The controls that exist for other requirements are named so that the analysis does not claim more or less than the project does.

### 3.1 Tampering (T)

**Reason.** Tampering has the largest number of threats (28, tied with Denial of service), but the strongest countermeasures belong to other graded topics: image signing and the quality gate are CI/CD requirements (SR-06, SR-07), and SQL injection protection is part of the general secure-coding requirement (SR-03). Adding a separate threat-driven programme (integrity protection of data at rest, mutual TLS inside the cluster, tamper-evident storage) needs infrastructure that does not fit a single-node local cluster and would add components (service mesh, key management) without improving what the brief examines.

**Covered anyway (not counted as implementation of this category):**

| Threat | Control | Requirement |
| --- | --- | --- |
| TH-25, TH-73 | Pydantic validation, ORM with bound parameters, Semgrep rule against SQL from strings | SR-03 |
| TH-47 | Database constraints (exclusion constraint, check constraints), separate DB role | SR-03 |
| TH-59, TH-81, TH-82, TH-83 | Digest references, cosign signature, verification before deploy | SR-07 |
| TH-18, TH-36 | Lockfiles, SBOM, SCA, reviewed workflow changes | SR-06 |
| TH-26 | `SameSite=Strict` and an `Origin` check | SR-11 |

**Residual risk.** A compromised backend can change data in the database it may write to; a compromised pod can alter plain in-cluster traffic (TH-69, TH-70). Rated Medium for a local demo. **In production:** mTLS or a service mesh, row-level integrity checks for security-critical tables, and immutable registry tags (admission-time signature enforcement is in place since [#45](https://github.com/jankrus/doctorholiday/issues/45)).

### 3.2 Repudiation (R)

**Reason.** None of the 15 repudiation threats is rated High. The application needs only a basic audit log for its own functions (admin audit view, TBAC grants, role changes), which [#20](https://github.com/jankrus/doctorholiday/issues/20) builds as part of the admin features. A forensic-grade, tamper-evident log (hash chain, write-once storage, trusted time stamps, central collection) needs a logging platform that is out of scope for the exam and for one practice running locally.

**Covered anyway:**

| Threat | Control | Requirement |
| --- | --- | --- |
| TH-02, TH-04, TH-06, TH-27 | Audit events with actor, action, target, IP and outcome (BR-19), app role cannot change them | SR-10 |
| TH-08, TH-56 | Git history, pull request records | SR-06 |
| TH-13, TH-37 | Backend access log with request ID; run logs and evidence per pipeline run | SR-06, SR-10 |

**Residual risk.** An attacker with database administrator rights could alter audit rows; actions on the cluster and the operator's machine leave no audit trail (TH-10, TH-43, TH-52, accepted). Rated Low to Medium. **In production:** append-only or externally shipped logs, Kubernetes audit policy, signed log entries.

### 3.3 Denial of service (D)

**Reason.** Availability matters for a booking system, but the deployment is a local single-node kind cluster, not reachable from the internet (assumption A4), and the brief names no availability requirement. Real protection against network-level floods needs infrastructure the project does not have: a CDN or WAF, autoscaling, redundant replicas, a replicated database. Spending the limited time on those would not be examined and would pull effort from the selected categories.

**Covered anyway:**

| Threat | Control | Requirement |
| --- | --- | --- |
| TH-30, TH-72 | Rate limits on credential endpoints (built for Spoofing), bounded password length, body size limit | SR-01, SR-03 |
| TH-31 | At most 5 open appointments per patient and per guest phone | SR-02 |
| TH-45 | Resource requests and limits, restarting probes | SR-08 |
| TH-50, TH-75 | Pool limits, bookings serialised per doctor | SR-03 |
| TH-15, TH-68 | Ingress rate-limit annotations | SR-11 |

**Residual risk.** A determined flood or a failed node makes the application unavailable until it restarts; the single database is a single point of failure. Every denied request writes one `ACCESS_DENIED` event (#100) and only the ingress limit per client IP bounds them, so a logged-in user can grow the append-only audit table; the actor of every row is known, so the account can be deactivated. Rated Low to Medium for a local demo. **In production:** WAF and rate limiting at the edge, a per-user limit on denied requests, horizontal scaling with several replicas, a replicated database, load tests and alerting.

## 4. Consistency with stride.md

- The column *Sel.* in [stride.md](stride.md) marks every threat as selected (*yes*) or not selected (*no*). A threat with several categories counts as selected if one of them is S, E or I. Result: 46 selected, 43 not selected.
- The *Status* column keeps the factual state on `main` for every threat. It is *not* set to *Accepted* just because the category is not selected: SQL injection (TH-25) is partially mitigated even though Tampering is not selected, and the table says so.
- Accepted risks that apply to both groups (plain in-cluster traffic, no etcd or volume encryption, no Kubernetes audit log) are listed in the open points of stride.md and have to be named under brief §5e.

## 5. Open points

- **Merged implementation issues.** The acceptance criterion of #9 asks for at least one merged implementation issue per selected category. It holds for all three: Spoofing ([#14](https://github.com/jankrus/doctorholiday/issues/14), [#15](https://github.com/jankrus/doctorholiday/issues/15)), Elevation of privilege ([#16](https://github.com/jankrus/doctorholiday/issues/16), [#38](https://github.com/jankrus/doctorholiday/issues/38)) and Information disclosure ([#11](https://github.com/jankrus/doctorholiday/issues/11), [#23](https://github.com/jankrus/doctorholiday/issues/23), [#48](https://github.com/jankrus/doctorholiday/issues/48)).
- **Counts and statuses** change with every merge. The states in section 2 were brought up to date on 2026-12-17 together with the *Status* column of [stride.md](stride.md); the authoritative mapping from requirement to threat, implementation, verification and evidence is the [traceability matrix](../report/traceability.md).
- **Presentation.** The justification in section 3 is the answer to the examiner's question why three categories were left out; it names the controls that exist anyway on purpose.
