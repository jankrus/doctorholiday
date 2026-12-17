# AGENTS.md

Read this first. Then read the exam brief and every issue listed under *Dependencies* of your ticket.

## Purpose
**Doctor Holiday**: appointment booking system for a doctor's practice (frontend + backend), built for the exam
"Security by Design" (STG-TINF24F). Security and a reproducible supply chain matter more than features.
Deviations from the brief are allowed only if justified in `docs/report/deviations.md`.

- Exam brief: [docs/sbd_pruefungsleistung_3er.pdf](docs/sbd_pruefungsleistung_3er.pdf)
- Tech stack decision: [ADR-001](docs/architecture/adr/ADR-001-tech-stack.md); Python tooling: [ADR-002](docs/architecture/adr/ADR-002-python-package-manager.md) (uv); data access: [ADR-003](docs/architecture/adr/ADR-003-synchronous-data-access.md) (synchronous); frontend libraries: [ADR-004](docs/architecture/adr/ADR-004-frontend-libraries.md)
- Project board / tickets: https://github.com/users/jankrus/projects/1/

## Directory map (layout fixed by exam brief §7a)
| Path | Content |
| :--- | :--- |
| `frontend/` | React 19 + TypeScript + Vite SPA, served by nginx-unprivileged |
| `backend/` | Python 3.12 + FastAPI REST API (`backend/openapi.yaml` = API contract) |
| `infrastructure/k8s/` | Kubernetes manifests (Kustomize) |
| `infrastructure/kind/` | kind cluster config |
| `infrastructure/postgres/` | DB role init script and migration runner; migrations live in `backend/migrations/` |
| `compose.yaml` | Local PostgreSQL for development (`make db-up`) |
| `.github/workflows/` | CI/CD pipeline |
| `scripts/` | Helper scripts (quality gate, packaging, cluster setup) |
| `evidence/<image>/{run,sast,sbom,sca,secrets,signing}/` | Pipeline reports per image (`frontend`, `backend`) |
| `docs/architecture/`, `threat-model/`, `report/`, `presentation/` | Documentation |
| `docs/development/` | Developer guides: [local stack and manual testing](docs/development/local-testing.md) |
| `VERSION.txt` | SemVer, single line, used as image tag |
| `Makefile` | Project blueprint: `make up` must yield a healthy cluster and print `Ready` |

## Stack (details in ADR-001 to ADR-004)
- Frontend: React 19, TypeScript 5, Vite 8, Radix Themes, React Router 8, `openapi-fetch` (types generated from `backend/openapi.yaml`), ESLint 10, Prettier, Vitest 5; Node.js 22.22.2+
- Backend: FastAPI 0.110+, SQLAlchemy 2 (synchronous, psycopg 3), Pydantic 2 (+ `email-validator`), `argon2-cffi` (Argon2id, no `passlib`), `pyotp` (TOTP), `ruff`, `pytest`
- Backend tooling: **`uv`** manages Python 3.12, the virtualenv and `backend/uv.lock`. Never use `pip install` or hand-edit `uv.lock`; add dependencies with `uv add` (see `backend/README.md`)
- DB: PostgreSQL 16
- Auth: server-side sessions in `HttpOnly; Secure; SameSite=Strict` cookies (no JWT in browser storage)
- Pipeline: GitHub Actions, GHCR, Syft (SBOM), Semgrep (SAST), Trivy (SCA/image), Gitleaks, cosign (key-based)
- Deploy: local `kind` + Traefik (ingress, ADR-005), driven by the Makefile
- Base images: `python:3.12-alpine` (backend, see D-03 in `docs/report/deviations.md`), `nginxinc/nginx-unprivileged:alpine`, `postgres:16-alpine`; **pinned by sha256 digest**

## Naming
- Kubernetes namespace: `doctorholiday`
- Images: `ghcr.io/jankrus/doctorholiday-frontend`, `ghcr.io/jankrus/doctorholiday-backend`
- Containers listen on unprivileged ports (8080), numeric non-root UID (e.g. 10001)

## Rules (non-negotiable)
1. **No hardcoded secrets.** All config via environment variables, validated at startup. Only dummy values in `.env.example`. Never commit `.env`, `*.key`, `*.pem`.
2. **Every endpoint is input-validated (Pydantic) and authorized** (RBAC + object-level checks; foreign objects return 404).
3. **Errors never leak internals**: generic messages to clients, details only in structured logs. Never log passwords, session IDs, MFA secrets or full bodies.
4. **Parametrized queries only** (SQLAlchemy); no string-built SQL.
5. **Read-only root filesystem**: write only to `/tmp`.
6. **Least privilege in K8s**: own namespace, minimal ServiceAccount, `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`, NetworkPolicy default deny.
7. **Supply chain**: pin dependencies via lockfile (`backend/uv.lock`, committed together with every `pyproject.toml` change), pin GitHub Actions by commit SHA and images by digest. The quality gate blocks on secrets, CVSS >= 7.0 (HIGH/CRITICAL) and missing/invalid signatures.
8. Keep changes scoped to your ticket; open a follow-up issue for anything else.
9. Update affected docs in the same PR.

## Git / PR conventions
- Never push to `main` directly. Use feature branches, e.g. `feat/<ticket>-<slug>`, `docs/...`, `fix/...`.
- [Conventional Commits](https://www.conventionalcommits.org/): `feat(backend): add login endpoint`.
- PR description contains `Closes #<n>`; PR merges only when the ticket's acceptance criteria are checked off.
- Pushes to `main` trigger the pipeline.

## Run tests and linters locally
| Task | Command |
| :--- | :--- |
| All tests / lint | `make test` / `make lint` |
| Backend setup | `cd backend && make install` (= `uv sync --locked`; needs [uv](https://docs.astral.sh/uv/) 0.12.x) |
| Backend tests | `make -C backend test` (= `uv run --locked pytest`; skips the database tests) |
| Backend tests with database | `make test-db` (throwaway migrated PostgreSQL, deleted afterwards; responses are checked against `backend/openapi.yaml`) |
| Backend lint | `make -C backend lint` (= `uv run --locked ruff check . && uv run --locked ruff format --check .`) |
| Backend run | `make -C backend run` (reads `backend/.env`, copy from `.env.example`) |
| Backend dev seed data | `make -C backend seed` (local DB only, needs `SEED_DEV_DATA=true` and `SEED_PASSWORD` in `backend/.env`) |
| Guest data cleanup (daily job, BR-24) | `make -C backend cleanup-guests` (reads `backend/.env`) |
| SQL-from-strings check | `make sast-sql` (Semgrep rule in `.semgrep/`, needs Docker) |
| API contract lint | `cd backend && npx @redocly/cli@2.60.0 lint openapi.yaml` |
| Frontend tests | `cd frontend && npm ci && npm test` |
| Frontend lint | `cd frontend && npm run lint` (ESLint + Prettier) |
| Frontend build | `cd frontend && npm run build` (static assets in `frontend/dist/`) |
| Frontend API types | `cd frontend && npm run gen:api` (after changing `backend/openapi.yaml`) |
| Build and push an image (needs a registry login) | `scripts/build-image.sh frontend` / `backend`, optionally `REGISTRY=localhost:5000` for a test registry |
| SBOM and scans (Docker) | `scripts/scan.sh sbom` / `sast` / `sca` / `secrets`, reports in `reports/` |
| Pinning check / workflow lint | `make check-pinning` / `make lint-actions` (needs Docker) |
| Cluster up / down / verify | `make up` / `make down` / `make verify` (needs Docker, kind, kubectl; see `infrastructure/k8s/README.md`) |
| Demo accounts / smoke test on the cluster | `make demo` right after `make up` (admin, doctor with working hours, patient; only through the API, passwords printed once) / `make smoke` (books an appointment) |
| Signed images only, checked at admission | `make up IMAGE_SOURCE=registry` installs Kyverno and the policies; `make verify-admission` proves it (#45) |
| Local DB up (+ migrations) / down / reset | `make db-up` / `make db-down` / `make db-reset` |
| Full local stack + manual test scenarios | [docs/development/local-testing.md](docs/development/local-testing.md) |

Commands become valid as the respective skeleton tickets land; update this table when they do.
