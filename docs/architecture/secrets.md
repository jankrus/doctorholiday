# Secret management (SR-05, #30)

Which secrets the project has, where each one lives, how it is created, who can read it and how it is rotated. No secret is stored in git. Placeholders (`CHANGE_ME`) are the only values that appear in `.env.example` files.

## Inventory

| Secret | Purpose | Stored in | Created by | Read by | Rotation |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `db_superuser_password` | PostgreSQL superuser, used by the image's init only | K8s Secret `db-credentials` (mounted as a file into the database pod); locally `.secrets/db_superuser_password` | `openssl rand -hex 32` in `scripts/k8s-secrets.sh` (`make secrets`); locally the Makefile rule for `.secrets/` | the database pod | delete the Secret, `make down`, `make up` (the password lives in the database volume) |
| `db_owner_password` | Role `doctorholiday_owner` that owns the schema and applies the migrations | `db-credentials` (file); locally `.secrets/db_owner_password` | same as above | the database pod and the `db-migrate` job (this one only) | as above |
| `db_app_password` | Role `doctorholiday_app`, the only role the backend uses (SELECT/INSERT/UPDATE rights, no DDL, `audit_events` append-only) | `db-credentials` (file); locally `.secrets/db_app_password` | same as above | the database pod; copied into `DATABASE_URL` | as above |
| `DATABASE_URL` | SQLAlchemy URL with the app password; `config.py` requires it | K8s Secret `backend-secrets` (`secretKeyRef`); locally `backend/.env` | `scripts/k8s-secrets.sh` builds it from `db_app_password` of the cluster, so URL and database always match | the backend container and the guest-cleanup CronJob (BR-24, #99; this key only, through `secretKeyRef`) | rotate `db_app_password`, then recreate `backend-secrets` |
| `MFA_ENCRYPTION_KEY` | AES-256-GCM key for the TOTP secrets at rest (#21); `config.py` requires it | `backend-secrets` (`secretKeyRef`); locally `backend/.env` | `openssl rand 32` as base64url with padding, the format `config.py` validates (44 characters), otherwise the backend refuses to start | the backend container only | **re-encrypt first**: a new key makes every stored TOTP secret unreadable, so rotating needs a migration that decrypts with the old and encrypts with the new key (not built; see the risk below) |
| TLS private key | Self-signed certificate of the ingress for `doctorholiday.localhost` | K8s Secret `doctorholiday-tls` (`tls.key`, `tls.crt`) | `openssl req -x509 -newkey rsa:2048 -nodes`, valid 365 days | Traefik | delete the Secret and run `make secrets`; the key is only valid for the local kind cluster |
| `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD` | Signing of the images and their SBOM attestations ([signing.md](signing.md)) | encrypted secrets of the GitHub environment `signing`, which only the branch `main` may use | `scripts/setup-signing-key.sh` (once; the private key file is deleted afterwards) | the `sign` jobs on `main` | `scripts/setup-signing-key.sh` again, commit the new `cosign.pub` |
| `GITHUB_TOKEN` | Pushing to GHCR, pulling the images, evidence branch, workflow API | created by GitHub for each job | GitHub | the job, with the permissions the job lists (least privilege, `packages: write` only where an image is pushed) | expires with the job |
| `GHCR_USER`, `GHCR_TOKEN` | Pull secret `ghcr-pull`, only if the packages are private (#43) | environment of the person running `make up IMAGE_SOURCE=registry`; the K8s Secret `ghcr-pull` of the throwaway cluster | `scripts/k8s-pull-secret.sh` writes the Docker config to a private temporary file and removes it | the kubelet | a token with `read:packages` only; revoke on GitHub |
| `SEED_PASSWORD` | Password of the seeded development accounts (`make -C backend seed`) | local `backend/.env`, optional | chosen by the developer | the seed script, which refuses to run unless `DATABASE_URL` points to localhost | not applicable; never set in the cluster |

Not secrets: the **public** cosign key `infrastructure/signing/cosign.pub`, the `ALLOWED_ORIGINS` list and the other settings of `config.py`. There is **no bootstrap token** (the first login becomes admin, see [roles-and-permissions.md](roles-and-permissions.md)) and **no session secret**: `SESSION_SECRET` was removed in #59 because nothing is signed (the session cookie is a random token, only its SHA-256 hash is stored, and CSRF is an `Origin` check).

## What `config.py` requires

`DATABASE_URL`, `MFA_ENCRYPTION_KEY` and `ALLOWED_ORIGINS` have no default, so the backend does not start without them. The first two are secrets and are in the inventory above; `ALLOWED_ORIGINS` is a plain setting (it is in the ConfigMap, not in a Secret). `backend/tests/test_secrets_doc.py` fails if this list and the code differ, and if `.env.example` does not cover a required variable.

## Where secrets are created and used

- **Kubernetes:** `make secrets` runs `scripts/k8s-secrets.sh`. It writes each value into a private temporary directory (mode 700), hands it to `kubectl create secret` and deletes the directory. No value appears in the output, in the process list or in git. An existing Secret is never overwritten, so `make up` can run twice. The pods read them through `secretKeyRef` or a mounted file, and only the containers that need them: the frontend gets none, the migration job gets only the owner password, the backend gets `backend-secrets`, the guest-cleanup CronJob only its `DATABASE_URL`.
- **Local development:** `.secrets/` (git-ignored, mode 700) holds the database passwords of `compose.yaml`; `backend/.env` (git-ignored) is copied from `backend/.env.example`. The setup is in [local-testing.md](../development/local-testing.md).
- **CI:** only the environment secrets of `signing` and the job token. Workflows have no personal access tokens.

## Keeping secrets out of git

| Layer | What | Where |
| :--- | :--- | :--- |
| Ignore | `.env`, `.env.*` (except `.env.example`), `*.key`, `*.pem`, `.secrets/` | `.gitignore` |
| Local | Gitleaks on the staged changes before each commit | `.pre-commit-config.yaml` (`pre-commit install`, needs Docker; same pinned image as the pipeline) |
| Pipeline | Gitleaks on the full history of every push, blocking in the quality gate | `scripts/scan.sh secrets`, `scripts/quality_gate.py` |
| Rules | The default rules plus rules for our own variables: a `DATABASE_URL` with a real password and a `MFA_ENCRYPTION_KEY` with a real key | `.gitleaks.toml` |
| Test of the rules | Fixtures that must be found and placeholders that must not | `scripts/test-secret-rules.sh` (`make test-secret-rules`) |
| Platform | GitHub secret scanning and push protection | repository settings ([repository_configuration.md](../report/repository_configuration.md)) |

Placeholders that pass the rules: `CHANGE_ME`, shell and template references (`${APP_PW}`, `%s`, `$tmp/...`) and the fixed dummy values of the tests (`*-sentinel`). A value that looks real is found even in a test file.

## Why runtime tokens are not managed as secrets

Session tokens, invitation tokens, password reset codes and MFA recovery codes are **runtime data**: they are created per user and per request, so there is nothing to deploy or rotate centrally. They are random, shown to the user once and stored **only as a SHA-256 hash** in the database (BR-07, BR-14). A copy of the database therefore does not let anyone log in or redeem a code, and a leak of the table is not a leak of credentials. The only key the application holds for user data is `MFA_ENCRYPTION_KEY`, because a TOTP secret has to be read back to verify a code and so cannot be hashed.

## Known gaps

- **No rotation of `MFA_ENCRYPTION_KEY` without a migration.** Losing or changing the key makes the enrolled TOTP secrets useless; users would have to enrol again (an admin reset, A25). Key versioning is not built.
- **Secrets of the cluster are Kubernetes Secrets**, which are base64, not encrypted at rest, in a local kind cluster. A production cluster would use encryption at rest (KMS) or an external secret store.
- **The self-signed TLS key** is created per cluster and is only trusted by the developer who accepts it.
