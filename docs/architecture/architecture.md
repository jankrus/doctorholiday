# Architecture

System landscape of Doctor Holiday, from the users through every runtime component to the CI/CD pipeline, and a description of each element in the diagram.

- **Issue:** [#6 – Create the architecture diagram of the full system landscape](https://github.com/jankrus/doctorholiday/issues/6)
- **Grading:** Anforderungen & Architektur → *Architektur(-diagramm)* (5 points) and *Konsistenz Architektur/Umsetzung* (5 points); exam brief §1, §5a, §5b.
- **Builds on:** [ADR-001](adr/ADR-001-tech-stack.md) (stack), [roles-and-permissions.md](roles-and-permissions.md), [requirements.md](requirements.md), [security-requirements.md](security-requirements.md).
- **Feeds:** the system model and DFD ([#7](https://github.com/jankrus/doctorholiday/issues/7)): the zones below are its trust boundaries.
- **Diagram source:** [`architecture.mmd`](architecture.mmd) (Mermaid). Exports: [`architecture.svg`](architecture.svg), [`architecture.png`](architecture.png). The diagram below is a copy of the source; if you change it, change `architecture.mmd`, embed it here and re-export (see [Re-rendering](#re-rendering)).

> **Status of the diagram.** It shows the target architecture, and every runtime and supply-chain element is implemented (state of 14 December 2026); the status of each element is in the [component catalogue](#component-catalogue), and [Consistency with the implementation](#consistency-with-the-implementation) maps the elements to files. Application features that are still missing (MFA, invitations) are listed in the [open points](#open-points). The diagram does not show Kyverno, the admission check of the cluster; it is described in the catalogue.

## Goal

Doctor Holiday is a booking system for **one** medical practice (patients, staff, doctors, admin). The architecture serves the exam focus: security by design and a reproducible supply chain from `git push` to a local Kubernetes cluster. Appointment data is health data (GDPR Art. 9), so the design minimises what is stored, separates components by network policy and keeps every secret out of the repository.

## Tech stack

| Layer | Technology | Decision |
| --- | --- | --- |
| Frontend | React 19, TypeScript, Vite 8, Radix Themes, React Router 8, served by `nginxinc/nginx-unprivileged` | [ADR-001](adr/ADR-001-tech-stack.md), [ADR-004](adr/ADR-004-frontend-libraries.md) |
| Backend | Python 3.12, FastAPI, Pydantic 2, SQLAlchemy 2 (synchronous, psycopg 3), Argon2id, TOTP (`pyotp`) | ADR-001, [ADR-003](adr/ADR-003-synchronous-data-access.md) |
| Python tooling | `uv` with `uv.lock` | [ADR-002](adr/ADR-002-python-package-manager.md) |
| Database | PostgreSQL 16 | ADR-001, [database.md](database.md) |
| Session | Server-side session, cookie `__Host-dh_session` (`HttpOnly; Secure; SameSite=Strict`) | ADR-001 |
| Container images | `python:3.12-alpine` (backend, [D-03](../report/deviations.md)), `nginx-unprivileged:alpine` (frontend), `postgres:16-alpine`, all pinned by digest | ADR-001 §3.2 |
| Pipeline | GitHub Actions, Syft, Semgrep, Trivy, Gitleaks, cosign, GHCR | ADR-001 §3.3 |
| Runtime | local `kind` cluster with the ingress controller Traefik ([ADR-005](adr/ADR-005-ingress-controller.md)) and an enforcing CNI (Calico), driven by the Makefile | ADR-001, [#40](https://github.com/jankrus/doctorholiday/issues/40), [#41](https://github.com/jankrus/doctorholiday/issues/41) |

## Diagram

```mermaid
flowchart TB
    classDef actor fill:#fff7e6,stroke:#b7791f,color:#1a202c
    classDef app fill:#e6f4ea,stroke:#2f855a,color:#1a202c
    classDef data fill:#e8f0fe,stroke:#2b6cb0,color:#1a202c
    classDef infra fill:#f1f5f9,stroke:#475569,color:#1a202c
    classDef ci fill:#fde8e8,stroke:#c53030,color:#1a202c
    classDef sec fill:#fffbea,stroke:#975a16,color:#1a202c,stroke-dasharray: 4 3

    subgraph ZU["Zone 1: Untrusted (browsers on the operator machine)"]
        direction TB
        PAT["Patient"]:::actor
        STF["Staff / Doctor<br/>(MFA required)"]:::actor
        ADM["Admin<br/>(MFA required)"]:::actor
    end

    DEV["Developer<br/>git push / pull request"]:::actor
    OPS["Operator<br/>make up, kubectl"]:::actor

    subgraph ZG["Zone 4: GitHub (supply chain, private repository)"]
        direction TB
        REPO["Git repository<br/>main branch + ruleset"]:::infra
        subgraph PIPE["GitHub Actions pipeline (push to main)"]
            direction TB
            TEST["1 test + lint"]:::ci
            SBOM["2 SBOM<br/>Syft, CycloneDX"]:::ci
            SCAN["3 SAST Semgrep<br/>SCA Trivy<br/>Secrets Gitleaks"]:::ci
            BUILD["4 build images<br/>pinned base images"]:::ci
            SIGN["5 sign + attest<br/>cosign (key-based)"]:::ci
            GATE{"6 Quality gate<br/>secret found?<br/>CVSS >= 7.0?<br/>signature valid?"}:::ci
            DEPLOY["7 deploy<br/>verify, then apply"]:::ci
            EVID["8 evidence<br/>run, sast, sbom,<br/>sca, secrets, signing"]:::ci
            TEST --> SBOM --> SCAN --> BUILD --> SIGN --> GATE
            GATE -- "pass" --> DEPLOY --> EVID
        end
        GHS["GitHub encrypted secrets<br/>cosign key + password,<br/>GITHUB_TOKEN"]:::sec
        GHCR[("GHCR registry<br/>doctorholiday-frontend<br/>doctorholiday-backend<br/>referenced by digest")]:::infra
    end

    subgraph ZH["Zone 2: Operator machine (Docker)"]
        subgraph KIND["kind cluster (local Kubernetes), created by make up"]
            ING["Traefik<br/>namespace traefik<br/>TLS termination, self-signed"]:::infra
            subgraph NS["Zone 3: namespace doctorholiday (default-deny NetworkPolicy)"]
                direction TB
                FE["frontend pod<br/>React SPA on nginx-unprivileged<br/>:8080, UID non-root, read-only FS"]:::app
                BE["backend pod<br/>FastAPI, Python 3.12<br/>:8080, UID non-root, read-only FS<br/>sessions, RBAC, audit log"]:::app
                DB[("PostgreSQL 16<br/>StatefulSet + PVC<br/>:5432, no Ingress")]:::data
                KS["Kubernetes Secrets<br/>DB password, MFA key<br/>generated by make up"]:::sec
                SA["ServiceAccounts<br/>one per workload,<br/>no token mounted"]:::sec
            end
        end
    end

    PAT & STF & ADM -- "HTTPS 443<br/>cookie __Host-dh_session" --> ING
    ING -- "HTTP 8080<br/>path /" --> FE
    ING -- "HTTP 8080<br/>path /api" --> BE
    BE -- "PostgreSQL 5432<br/>SQL, bound parameters" --> DB
    KS -.-> BE
    KS -.-> DB

    DEV -. "git push, PR + review" .-> REPO
    REPO -. "trigger on main" .-> TEST
    GHS -. "sign key, push token" .-> SIGN
    BUILD -. "push, OCI" .-> GHCR
    SIGN -. "signature + SBOM attestation" .-> GHCR
    DEPLOY -. "kubectl apply, image digests" .-> KIND
    GHCR -. "pull by digest (OCI)<br/>cosign verify first" .-> KIND
    EVID -. "commit evidence/" .-> REPO
    OPS -. "make up: kind create, secrets,<br/>kubectl apply" .-> KIND

    style ZU fill:#fffaf0,stroke:#b7791f
    style ZH fill:#f8fafc,stroke:#475569
    style KIND fill:#f1f5f9,stroke:#475569
    style NS fill:#f0fff4,stroke:#2f855a
    style ZG fill:#fff5f5,stroke:#c53030
    style PIPE fill:#ffffff,stroke:#c53030
```

Legend: solid arrows are runtime data flow, dashed arrows are supply chain or control flow; dashed boxes hold secrets or identities.

## Trust zones

The zones are the trust boundaries of the threat model; every arrow that crosses a zone border is analysed in the STRIDE table ([#8](https://github.com/jankrus/doctorholiday/issues/8)).

| Zone | Contains | Trust level |
| --- | --- | --- |
| Zone 1: untrusted | Browsers of patients, staff, doctors and admins | None. Every request is validated and authorised server-side. |
| Zone 2: operator machine | Docker, the kind cluster, Traefik | Controlled by the operator; ingress is reachable only from this machine (ports 80/443 mapped to localhost). |
| Zone 3: namespace `doctorholiday` | Frontend, backend, PostgreSQL, Secrets, ServiceAccounts | Trusted workloads, separated by a default-deny NetworkPolicy. The database is reachable only from the backend, the migration job and the daily guest-cleanup job. |
| Zone 4: GitHub | Repository, Actions runners, secrets, GHCR | Trusted for building, but a supply-chain target: protected by review, pinned actions, signing and the quality gate. |

## Data flows

| # | From → to | Protocol, port | Data | Crosses zone | Protection |
| --- | --- | --- | --- | --- | --- |
| F1 | Browser → Traefik | HTTPS 443 | Credentials, session cookie, booking data | 1 → 2 | TLS (self-signed), HSTS, `Secure` cookie |
| F2 | Traefik → frontend | HTTP 8080 | Static SPA files | 2 → 3 | NetworkPolicy allows only the ingress namespace |
| F3 | Traefik → backend | HTTP 8080, path `/api` | JSON API requests | 2 → 3 | NetworkPolicy, validation, authentication, RBAC |
| F4 | backend → PostgreSQL | PostgreSQL 5432 | SQL with bound parameters | inside 3 | NetworkPolicy (only backend, migration job and guest-cleanup CronJob), DB user without superuser rights, password from a Secret |
| F5 | Developer → repository | HTTPS (git) | Source code | 1 → 4 | Pull request, review, secret push protection |
| F6 | Repository → pipeline | GitHub internal | Source, `VERSION.txt` | inside 4 | Trigger on `main` only, least-privilege `permissions` |
| F7 | Pipeline → GHCR | HTTPS (OCI) | Images, signatures, SBOM attestations | inside 4 | `GITHUB_TOKEN` with `packages: write` on the push job only |
| F8 | GHCR → kind cluster | HTTPS (OCI) | Images pulled by digest | 4 → 2 | Digest pinning, `cosign verify` before loading, `imagePullSecret` (private repository) |
| F9 | Pipeline deploy job → cluster | Kubernetes API | Manifests with image digests | 4 → 2 | Quality gate must pass, signature verified again in the job |
| F10 | Pipeline → repository | HTTPS (git) | Evidence reports under `evidence/` | inside 4 | `contents: write` on the evidence job only, `paths-ignore` avoids loops |
| F11 | Operator → cluster | Kubernetes API (HTTPS), local | `make up`: cluster creation, manifests, generated secrets | inside 2 | Local-only API server, secrets generated at deploy time and never committed |

## Component catalogue

Each element of the diagram: purpose, technology, ports, credentials it holds and its security controls. Status: *implemented* = merged to `main`, *in review* = open pull request, *planned* = issue open.

### Actors

**Patient.** Self-registered user; books, reschedules and cancels own appointments. Uses a browser. Holds a password (and optionally a TOTP device). Controls: Argon2id password policy, rate limiting, optional MFA, object-level authorisation ([SR-01](security-requirements.md#sr-01-strong-authentication-and-session-management), [SR-02](security-requirements.md#sr-02-authorisation-with-default-deny-and-object-level-checks)).

**Staff / Doctor.** Invited by an admin. Staff manage working hours and absences of all doctors and book on behalf of patients; doctors manage only their own schedule. Both MUST use MFA ([SR-09](security-requirements.md#sr-09-multi-factor-authentication-with-totp)).

**Admin.** The first user who logs in becomes admin; manages accounts, settings and audit log. MUST use MFA. Access to appointment data only through a time-limited grant (TBAC). Residual risk of the first-login rule: [roles-and-permissions.md](roles-and-permissions.md#bootstrapping-the-first-admin).

**Operator.** Runs `make up` on the local machine: creates the kind cluster, generates the secrets and applies the manifests. Trusted by assumption (the machine itself is out of scope of the threat model, see [system-model.md](../threat-model/system-model.md)). Holds admin rights on the local cluster.

**Developer.** Pushes branches and opens pull requests; never pushes to `main` directly (AGENTS.md). Holds GitHub credentials; no deployment credentials.

### Runtime

**Traefik** (*implemented*, [#40](https://github.com/jankrus/doctorholiday/issues/40), [ADR-005](adr/ADR-005-ingress-controller.md)). Ingress controller of the cluster, installed by `make ingress` from `infrastructure/kind/traefik.yaml` (image pinned by digest, CRDs by checksum) in its own namespace `traefik` under Pod Security `restricted`: non-root, read-only root filesystem, no hostPort. It watches only the namespace `doctorholiday` through a namespaced Role, so a compromised controller cannot read other namespaces' secrets. Terminates TLS (self-signed certificate generated at `make up`, never committed) for host `doctorholiday.localhost`, routes `/` to the frontend and `/api` to the backend, redirects HTTP to HTTPS and adds HSTS, a request limit per client IP and a body limit through middlewares. The kind node maps the host's ports 80 and 443 (bound to `127.0.0.1`) to its NodePorts. Holds the TLS private key as a Secret. Also provides the client IP that the backend uses for rate limits and audit ([#75](https://github.com/jankrus/doctorholiday/issues/75)).

**Frontend pod** (*implemented*: the app with the patient, staff and admin pages, the image built by `frontend/Dockerfile` in [#28](https://github.com/jankrus/doctorholiday/issues/28), the manifests of [#38](https://github.com/jankrus/doctorholiday/issues/38)). React single-page application built by Vite, served as static files by `nginx-unprivileged` on port 8080. Talks only to the same origin (`/api`), so no CORS and no cross-site cookies. Holds no secrets: the build reads no `VITE_*` variables. Controls: CSP and safe rendering ([#27](https://github.com/jankrus/doctorholiday/issues/27)), ESLint bans `dangerouslySetInnerHTML` and `eval`, route guards are UX only (the backend authorises), error texts come from a fixed local map. Container: `nginx-unprivileged` (Alpine) as UID 101, which also starts under another numeric UID such as 10001 (checked); read-only root filesystem, pid file and temporary files only in `/tmp` (an `emptyDir`), no capabilities. The image has a shell (`/bin/sh`) and `apk` ([D-03/D-04](../report/deviations.md)).

**Backend pod** (*implemented in part*: authentication and sessions, RBAC, schedule, availability and appointments, practice settings, admin user management, the audit log, TOTP MFA ([#21](https://github.com/jankrus/doctorholiday/issues/21), [mfa.md](mfa.md)), password reset with a practice-issued code ([#61](https://github.com/jankrus/doctorholiday/issues/61), [#78](https://github.com/jankrus/doctorholiday/issues/78)) and the database layer are merged; invitations ([#55](https://github.com/jankrus/doctorholiday/issues/55)) are open; image built by `backend/Dockerfile` in [#28](https://github.com/jankrus/doctorholiday/issues/28)). FastAPI REST API on port 8080, contract in [`backend/openapi.yaml`](../../backend/openapi.yaml). Responsibilities: authentication and sessions, RBAC and object-level checks, availability and appointment logic, admin functions, audit log. Holds `DATABASE_URL` (contains the DB password), and `MFA_ENCRYPTION_KEY`, both from Kubernetes Secrets via `secretKeyRef`. Controls: Pydantic validation with `extra="forbid"`, parameterised SQL, generic error responses with request ID, structured logs without secrets, no API docs at runtime, fail-fast configuration. Container: `python:3.12-alpine` pinned by digest ([D-03](../report/deviations.md): distroless and Chainguard do not offer Python 3.12), only hash-locked wheels, `pip`, `setuptools` and `wheel` removed, numeric non-root UID 10001, read-only root filesystem, writes only to `/tmp`, no capabilities. The image still has a shell (`/bin/sh`) and `apk`; this is a residual risk for code execution in the pod (TH-22, TH-46 in the [threat model](../threat-model/stride.md)).

**PostgreSQL** (*implemented*, [#39](https://github.com/jankrus/doctorholiday/issues/39); schema in [#12](https://github.com/jankrus/doctorholiday/issues/12)). `postgres:16-alpine` as StatefulSet with a PersistentVolumeClaim (kind `standard` storage class). Port 5432 on a ClusterIP service, no Ingress. Holds all application data, including password hashes and the encrypted TOTP secrets in a separate `credentials` table. Application user without superuser rights; credentials from a Kubernetes Secret created by `make up`. Controls: constraints as last line of defence (exclusion constraint against double booking, check constraints), NetworkPolicy allows only the backend, same container hardening as the app pods where the image allows it (otherwise documented in [deviations.md](../report/deviations.md)).

**Kubernetes Secrets** (*implemented*, [#30](https://github.com/jankrus/doctorholiday/issues/30)). DB password, `MFA_ENCRYPTION_KEY` in the format `config.py` validates, TLS key. Generated at deploy time (`openssl rand`), never in git, mounted only into the containers that need them. The inventory is [secrets.md](secrets.md).

**ServiceAccounts** (*implemented*, [#37](https://github.com/jankrus/doctorholiday/issues/37)). One minimal ServiceAccount per workload with no Role bindings and `automountServiceAccountToken: false`, because none of the pods calls the Kubernetes API.

**NetworkPolicies** (*implemented*, [#41](https://github.com/jankrus/doctorholiday/issues/41)). `default-deny-all` for ingress and egress in the namespace, then explicit allows: ingress namespace → frontend and backend on 8080, backend → PostgreSQL on 5432, all pods → DNS. The backend gets no internet egress. kind needs an enforcing CNI (Calico) for this to take effect. The namespace `kyverno` has its own default deny, with explicit allows only for its webhook port, DNS, the API server and HTTPS to the registry ([#45](https://github.com/jankrus/doctorholiday/issues/45)).

**Admission check (Kyverno)** (*implemented*, [#45](https://github.com/jankrus/doctorholiday/issues/45), [#196](https://github.com/jankrus/doctorholiday/issues/196)). With `IMAGE_SOURCE=registry`, `make up` installs Kyverno v1.20 from its checksum-pinned release manifest into the namespace `kyverno`. An `ImageValidatingPolicy` refuses every pod in `doctorholiday` whose image under `ghcr.io/jankrus/doctorholiday-*` is not signed with `cosign.pub` (fail closed; a tag is replaced by the verified digest), and a built-in `ValidatingAdmissionPolicy` refuses every other image except the PostgreSQL image by its digest. `make verify-admission` proves it with three server-side dry runs (signed: admitted; the same image by an unsigned digest and a foreign image: refused), and the deploy job stores the output as evidence. For private packages Kyverno reads the image and its signature with a pull secret in its own namespace (#201). The local build and the archive source (#186) are not covered because their images have no registry digest. Details: [signing.md](signing.md).

**kind cluster and Makefile** (*implemented*, [#40](https://github.com/jankrus/doctorholiday/issues/40), [#42](https://github.com/jankrus/doctorholiday/issues/42)). `make up` creates the cluster from `infrastructure/kind/kind-config.yaml`, installs CNI and ingress, creates namespace and secrets, verifies and loads the images, applies the manifests with `kubectl apply -k infrastructure/k8s`, waits for healthy pods and prints `Ready`. It is the reproducible blueprint required by the exam brief.

### Supply chain

**Git repository** (*implemented*). `jankrus/doctorholiday`, currently **public**; it is switched to private before the submission ([#48](https://github.com/jankrus/doctorholiday/issues/48)). Ruleset `protect-main`: pull request with review, no force push, no deletion (enforced as long as the repository is public; on the Free tier it would not be for a private one, see [repository_configuration.md](../report/repository_configuration.md)). Secret scanning with push protection and Dependabot alerts are enabled. Required status checks are not set yet.

**Pipeline** (*implemented*, [#31](https://github.com/jankrus/doctorholiday/issues/31)–[#36](https://github.com/jankrus/doctorholiday/issues/36), [#43](https://github.com/jankrus/doctorholiday/issues/43), [#44](https://github.com/jankrus/doctorholiday/issues/44)). One workflow `.github/workflows/ci-cd.yml`, triggered by pushes to `main` (release runs) and by pull requests (scans and checks only, nothing is deployed or signed), top-level `permissions` minimal, every action pinned by commit SHA. Jobs run in this order and each failure stops the following jobs:

| Step | Tool | What it does | Output |
| --- | --- | --- | --- |
| 1 test + lint | pytest, ruff, vitest, ESLint | Unit tests and linters of both components | Run log |
| 2 SBOM | Syft | CycloneDX SBOM per image | `evidence/<image>/sbom/` |
| 3 scans | Semgrep (SAST), Trivy (SCA, image), Gitleaks (secrets) | Findings in source, dependencies and history | `sast/`, `sca/`, `secrets/` |
| 4 build | Docker Buildx | Multi-stage images, base images pinned by digest, provenance | Image digests |
| 5 sign | cosign (key-based) | Signs each digest and attaches the SBOM attestation | `signing/` |
| 6 quality gate | script in `scripts/` | Fails on any secret, any finding with CVSS ≥ 7.0 (HIGH/CRITICAL) and any missing or invalid signature | Gate report (JSON) |
| 7 deploy | `make` targets, `cosign verify`, kubectl, Kyverno | Creates a kind cluster on the runner, verifies the signatures again, installs the admission check, applies the manifests, runs the smoke, NetworkPolicy, pod security and admission checks | Deploy log, `deploy/` reports |
| 8 evidence | `scripts/publish-evidence.sh` | Stores all reports and the logs of the run in `evidence/<image>/…`, scanned for secrets before it is published | Commit on the orphan branch `evidence` (D-09) |

**GitHub encrypted secrets** (*implemented*, [#35](https://github.com/jankrus/doctorholiday/issues/35)). `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD`; registry access uses the short-lived `GITHUB_TOKEN`, no personal access token. Readable only by the sign job. The matching public key `cosign.pub` is committed.

**GHCR** (*implemented*, [#34](https://github.com/jankrus/doctorholiday/issues/34)). Container registry between pipeline and cluster, as the exam brief requires. Packages `doctorholiday-frontend` and `doctorholiday-backend`; images are tagged `<VERSION>` and `<VERSION>-<shortsha>` but referenced and deployed only by digest. While the repository is public the packages are public; once it is private the cluster needs a pull secret (`GHCR_USER`, `GHCR_TOKEN`, [#43](https://github.com/jankrus/doctorholiday/issues/43)) and Kyverno one of its own (#201). Holds the signatures next to the images.

## Consistency with the implementation

| Diagram element | In the repository | Status |
| --- | --- | --- |
| Backend API | `backend/` (authentication with TOTP MFA, RBAC, schedule, appointments, settings, admin user management, password reset codes, audit log) | Implemented in part: invitations (#55) |
| Frontend SPA | `frontend/` (auth, patient, staff and admin pages), `frontend/Dockerfile` | Implemented |
| PostgreSQL | `backend/migrations/`, `infrastructure/k8s/postgres.yaml` | Implemented |
| Dockerfiles | `backend/Dockerfile`, `frontend/Dockerfile` ([#28](https://github.com/jankrus/doctorholiday/issues/28)) | Implemented |
| Kubernetes manifests, NetworkPolicies, ServiceAccounts | `infrastructure/k8s/` (namespace, service accounts, backend, frontend, PostgreSQL, migration job, guest-cleanup CronJob, network policies, ingress) | Implemented (#37 to #41, #99) |
| kind config, ingress, `make up` | `infrastructure/kind/kind-config.yaml`, `infrastructure/cluster.mk`, `scripts/k8s-*.sh` | Implemented (#40, #42); image sources `local`, `registry` (#43) and `archive` (#186) |
| Admission check (not in the diagram) | `infrastructure/admission/`, `scripts/k8s-admission.sh`, `scripts/test-admission.sh` | Implemented (#45, #196) |
| Pipeline | `.github/workflows/ci-cd.yml`, `.github/workflows/gate-demo.yml`, `scripts/` | Implemented (#31 to #36, #43, #44) |
| Evidence | `evidence/<image>/…` (READMEs in `main`, the reports on the branch `evidence`) | Implemented; copied into `main` before the submission (D-09) |

Update this table and the diagram whenever one of these rows changes.

## Open points

- The deploy job runs on GitHub Actions against an ephemeral kind cluster on the runner (option A of [#43](https://github.com/jankrus/doctorholiday/issues/43)); [deployment.md](../report/deployment.md) explains why.
- GHCR packages are public while the repository is; the switch to private (#48) needs the pull secrets of the application namespace and of Kyverno (#43, #201). A run with a really private package is still to be recorded (#196).
- Application features that are not built: invitations and the granting of TBAC access (#55). The list with the affected threats is in [traceability.md](../report/traceability.md#known-gaps).
