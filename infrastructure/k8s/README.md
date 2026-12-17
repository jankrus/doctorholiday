# infrastructure/k8s

Kubernetes manifests of Doctor Holiday for namespace `doctorholiday` and the `make up` blueprint (issues #37 to #42, brief §4 and §7). The cluster is a local [kind](https://kind.sigs.k8s.io/) cluster; the manifests are plain YAML combined with Kustomize.

## Quick start

Prerequisites: Docker (daemon running), [kind](https://kind.sigs.k8s.io/docs/user/quick-start/#installation) `v0.33.0`, `kubectl` (at most one minor version away from the node's Kubernetes 1.35), `make`, `openssl`, `curl`, bash. Ports 80 and 443 on this machine must be free. On Windows use WSL2 (Ubuntu) with Docker Desktop's WSL integration.

```sh
make up        # cluster, CNI, ingress, namespace, secrets, images, manifests, wait, then prints "Ready"
```

Then open <https://doctorholiday.localhost> (self-signed certificate: accept the browser warning, or `curl -k`). **Run `make demo` right away, or register and log in yourself: the first login becomes the admin** ([roles-and-permissions.md](../../docs/architecture/roles-and-permissions.md#bootstrapping-the-first-admin)). `make demo` (`scripts/demo-setup.sh`, #180) creates an admin, a doctor with working hours and a patient through the API and prints their passwords and TOTP secrets once; a patient can then book in the browser.

| Target | What it does |
| :--- | :--- |
| `make up` | everything below, in this order, idempotent; ends with `Ready` |
| `make check-tools` | checks that the tools are installed and Docker runs |
| `make cluster` | creates the kind cluster from `infrastructure/kind/kind-config.yaml` if it does not exist |
| `make cni` | installs Calico (enforces NetworkPolicies) from a pinned, checksum-verified manifest |
| `make ingress` | installs the ingress controller Traefik (CRDs verified by checksum, Deployment pinned by digest in `infrastructure/kind/traefik.yaml`) and waits for it |
| `make namespace` | creates the namespace with Pod Security `restricted` |
| `make secrets` | generates the secrets (database passwords, MFA key, session secret, TLS certificate); never overwrites existing ones |
| `make db-config` | ConfigMaps for the database init script and the migrations, made from the files in the repository |
| `make images` | builds both images and loads them into the cluster |
| `make deploy` | applies `infrastructure/k8s` with Kustomize and runs the database migrations |
| `make wait` | waits until database, backend and frontend are Ready and the app answers |
| `make admission` | only with `IMAGE_SOURCE=registry`, part of `up` there: installs Kyverno and the policies of `infrastructure/admission/`, so only signed images run in the namespace (#45) |
| `make verify` | proves that the NetworkPolicies are enforced (`scripts/test-netpol.sh`) |
| `make verify-admission` | proves that unsigned and foreign images are refused and the signed one admitted (`scripts/test-admission.sh`, #45) |
| `make status`, `make logs` | state and recent logs of the application |
| `make down` | deletes the cluster and everything in it |

All `kubectl` calls use the context `kind-doctorholiday`, so another cluster on the same machine is never touched. Running `make up` twice changes nothing the second time.

## What is in this directory

| File | Content | Issue |
| :--- | :--- | :--- |
| `namespace.yaml` | namespace with Pod Security Admission `restricted` (enforce, audit, warn) | #37 |
| `serviceaccounts.yaml` | one ServiceAccount per workload, no token, no Role anywhere | #37 |
| `configmap.yaml` | non-secret backend configuration | #38 |
| `backend.yaml`, `frontend.yaml` | Deployments and Services (ClusterIP 8080) | #38 |
| `postgres.yaml` | StatefulSet with a persistent volume and its Service (ClusterIP 5432) | #39 |
| `db-migrate.yaml` | Job that applies the migrations as the schema owner | #39 |
| `guest-cleanup.yaml` | CronJob that erases guest contact data once a day (BR-24) | #99 |
| `networkpolicies.yaml` | default deny plus the allowed flows | #41 |
| `ingress.yaml` | host `doctorholiday.localhost`, TLS, `/api` to the backend, `/` to the frontend | #40 |
| `kustomization.yaml` | entry point; sets the namespace and the image tags | #37 |

Not in this directory, on purpose: the Secrets (`db-credentials`, `backend-secrets`, `doctorholiday-tls`; created by `make secrets`, never committed) and the three ConfigMaps for the database (`postgres-init`, `db-migrate-script`, `db-migrations`), which `make db-config` builds from `infrastructure/postgres/` and `backend/migrations/` so those files stay the only copy.

## How the brief's requirements are met

| Brief §4 | Where |
| :--- | :--- |
| a: own namespace | `namespace.yaml`, everything lives in `doctorholiday` |
| b: minimal service account | `serviceaccounts.yaml`: five accounts, `automountServiceAccountToken: false` also in every pod, no Role or binding |
| c: `runAsNonRoot: true` | pod level in every workload (numeric UIDs: backend, frontend and the guest-cleanup job 10001, database 70, the UID of the postgres user in its image) |
| c: `readOnlyRootFilesystem: true` | every container; writable paths are `emptyDir`s with a size limit (`/tmp`, the database socket) and the database volume |
| c: `allowPrivilegeEscalation: false` | every container (also `privileged: false`) |
| c: `capabilities.drop` | `drop: ["ALL"]` in every container |
| d: NetworkPolicy, restrictive for inbound traffic | `networkpolicies.yaml`: default deny for ingress **and** egress, then only the flows below |

Pod Security Admission `restricted` enforces the settings of c on every pod of the namespace, so a manifest that weakens them is rejected by the cluster. Every pod also has `seccompProfile: RuntimeDefault`, resource requests and limits, and probes.

### Allowed network flows

```
 browser ──443──▶ Traefik ──8080──▶ frontend
                       │
                       └─────────8080──▶ backend ──5432──▶ postgres ◀──5432── db-migrate
                                                               ▲
                                                               └──5432── guest-cleanup (daily)
 every pod ──53──▶ kube-dns                          (nothing else leaves the namespace)
```

| From | To | Port | Policy |
| :--- | :--- | :--- | :--- |
| Traefik | frontend | 8080 | `frontend-allow-ingress-controller` |
| Traefik | backend | 8080 | `backend-allow-ingress-controller` |
| backend | postgres | 5432 | `backend-allow-egress-postgres` and `postgres-allow-backend-and-migrate` |
| db-migrate | postgres | 5432 | `db-migrate-allow-egress-postgres` and `postgres-allow-backend-and-migrate` |
| guest-cleanup | postgres | 5432 | `guest-cleanup-allow-egress-postgres` and `postgres-allow-guest-cleanup` |
| every pod | kube-dns | 53 UDP/TCP | `allow-dns-egress` |
| everything else | | | denied by `default-deny-all` |

Consequences: the frontend cannot reach the database, the backend cannot reach the internet, and an unknown pod in the namespace can neither reach nor be reached by anything. kind's default network plugin does not enforce policies, therefore `make cni` installs Calico; `scripts/test-netpol.sh` (`make verify`) checks five blocked and five working connections (two blocked and one working from a pod with the guest-cleanup label), runs the guest-cleanup CronJob once, and fails if any of them behaves differently.

## Secrets

Generated by `scripts/k8s-secrets.sh` (`make secrets`) with `openssl rand`, written to a private temporary directory, handed to `kubectl create secret`, and deleted. No value appears in the output, in the process list or in git.

| Secret | Keys | Used by |
| :--- | :--- | :--- |
| `db-credentials` | `db_superuser_password`, `db_owner_password`, `db_app_password` | the database pod (all three, as files); the migration job gets only the owner password |
| `backend-secrets` | `DATABASE_URL`, `MFA_ENCRYPTION_KEY` | the backend container, through `secretKeyRef`; the guest-cleanup CronJob gets only `DATABASE_URL` |
| `doctorholiday-tls` | `tls.crt`, `tls.key` | the ingress; self-signed for `doctorholiday.localhost`, valid 365 days |

An existing secret is never overwritten. To rotate one, delete it and run `make secrets`; for the database passwords that also means `make down`, because the passwords live in the database volume.

## Guest data cleanup (BR-24)

`guest-cleanup.yaml` runs `python -m doctorholiday.jobs.guest_cleanup` (#17) once a day, so guest name and phone are erased 30 days after the appointment ended or was cancelled (BR-24, GDPR Art. 5(1)(e)). It is a CronJob with the backend image (same `images:` entry in `kustomization.yaml`, so the pipeline pins it by the same digest) and the backend's security context.

| Setting | Value | Why |
| :--- | :--- | :--- |
| `schedule`, `timeZone` | `0 3 * * *`, `Europe/Berlin` | once a day, at night |
| `startingDeadlineSeconds` | `82800` (23 h) | a local cluster is often off at 03:00; the missed run then starts when it is back the same day. The job is idempotent and catches up every missed day, so a late or skipped run loses nothing |
| `concurrencyPolicy` | `Forbid` | never two runs at once |
| `backoffLimit`, `activeDeadlineSeconds` | `3`, `300` | a failed run is retried three times; a hanging run ends after five minutes |
| `successfulJobsHistoryLimit`, `failedJobsHistoryLimit` | `3`, `3` | the last runs and their logs stay visible |
| Environment | `DATABASE_URL` (`secretKeyRef` on `backend-secrets`), `LOG_LEVEL` (`configMapKeyRef` on `backend-config`) | the job loads only `DatabaseSettings`; it never sees the MFA key (AGENTS.md rule 6) |
| ServiceAccount | `guest-cleanup`, no token | as every workload (#37) |
| Network | `guest-cleanup-allow-egress-postgres`, `postgres-allow-guest-cleanup` | PostgreSQL and DNS only |

Run it once and check it (the acceptance criteria of #99):

```sh
K="kubectl --context kind-doctorholiday --namespace doctorholiday"
$K create job --from=cronjob/guest-cleanup guest-cleanup-manual
$K wait --for=condition=complete job/guest-cleanup-manual --timeout=120s
$K logs job/guest-cleanup-manual        # one JSON line: "erasedAppointments": <n>, no guest data
$K get cronjob guest-cleanup -o yaml    # security context, concurrencyPolicy: Forbid
$K delete job guest-cleanup-manual
```

Between runs the CronJob has no pod. So `make verify` (`scripts/test-netpol.sh`, also in the pipeline's `deploy` job) runs it once as the Job `guest-cleanup-verify` and fails unless it completes and logs its result line; that covers the `command`, the Secret and ConfigMap keys and both NetworkPolicies. The finished Job and its pod are kept, so the pipeline's pod check (`scripts/check_pod_security.py`) runs right after on its pod, too. Pod Security Admission `restricted` rejects any run whose pod weakens the security context, and the admission check of #45 covers its image like every other pod.

**Registry mode needs a token that outlives the cluster.** With `make up IMAGE_SOURCE=registry` and `GHCR_TOKEN` set, every daily run is a new pod: Kyverno reads its signature from GHCR with the secret `ghcr-pull` in the namespace `kyverno` (`failurePolicy: Fail`), and the kubelet may pull with `ghcr-pull` in `doctorholiday`. Both hold the token given to `make up`. Once it expires, the run is refused at admission (or ends in `ImagePullBackOff`) and guest data is no longer erased. The pipeline's cluster lives only for its run, so its `GITHUB_TOKEN` is enough there; a registry-mode cluster that is kept running needs a read-only token (`read:packages`) that lives as long as the cluster, or public packages and no token. To renew the token, recreate both secrets:

```sh
export GHCR_USER=<user>
read -rs GHCR_TOKEN && export GHCR_TOKEN   # paste the new token: not echoed, not in the history
scripts/k8s-pull-secret.sh kind-doctorholiday kyverno
scripts/k8s-pull-secret.sh kind-doctorholiday doctorholiday
kubectl --context kind-doctorholiday --namespace doctorholiday get jobs   # a failed run shows here
```

## Ingress

`/api` goes to the backend, `/` to the frontend. The backend's health probes `/healthz` and `/readyz` are **not** under `/api` and therefore not reachable from outside, on purpose; the frontend's own `/healthz` (only the word `ok`) is. HTTP is redirected to HTTPS at Traefik's entry point, and three middlewares (`middlewares.yaml`) add HSTS to every HTTPS response, a request limit per client IP and a body limit as defence in depth. Traefik runs in its own namespace `traefik` under Pod Security `restricted` (non-root, read-only filesystem, no hostPort: the kind node maps host ports 80 and 443 to its NodePorts) and watches only the namespace `doctorholiday` through a namespaced Role, so it cannot read other namespaces' secrets ([ADR-005](../../docs/architecture/adr/ADR-005-ingress-controller.md)).

### Client IP behind Traefik (#75)

The backend takes the client IP from `X-Forwarded-For` only if the peer is in `TRUSTED_PROXIES` (the pod network, ConfigMap `backend-config`), and then uses the right-most address that is not a trusted proxy. So the ingress must not pass on a header the client sent, and only the ingress may reach the backend (`backend-allow-ingress-controller`). `infrastructure/kind/traefik.yaml` sets no `forwardedHeaders` option on the entry points (no `insecure`, no `trustedIPs`); Traefik v3.7.17 then replaces `X-Forwarded-For` and `X-Real-Ip` with the address it saw. Checked with the pinned image against a test upstream: a request with `X-Forwarded-For: 1.2.3.4` and `X-Real-Ip: 5.6.7.8` reached the upstream with both set to the address of the caller only. With `--entrypoints.web.forwardedHeaders.insecure=true` the upstream got `1.2.3.4, <caller>`, which the backend would still read correctly (right-most), but the option stays off, and `forwardedHeaders.trustedIPs` must not list client networks. **Checked end to end in a kind cluster** (review of #163, `make up` from the branch): with the default `externalTrafficPolicy: Cluster` of a NodePort Service, kube-proxy rewrites the source address of the traffic to the node's tunnel address (`tunl0`). That address lies inside `TRUSTED_PROXIES`, so the backend skipped it as a trusted proxy and fell back to the peer, the Traefik pod: every client had the same IP in `audit_events.ip` and in the `LOGIN_IP` and `REGISTRATION_IP` counters. The Service `traefik` therefore sets `externalTrafficPolicy: Local` (one node, so no traffic is dropped). With it, two clients on the `kind` network (`172.26.0.3`, `172.26.0.4`) have separate counters, a request from the host is recorded as the Docker gateway (`172.26.0.1`), a forged `X-Forwarded-For` or `X-Real-Ip` is still ignored, and `make verify` and `make smoke` still pass. **`externalTrafficPolicy: Local` is a requirement**: with `Cluster` the backend only ever sees the ingress.

## Images

`make images` builds both images from this checkout (tag `dev`, build arguments from `VERSION.txt` and `git rev-parse HEAD`) and loads them into the cluster with `kind load image-archive`; the manifests refer to them by name and the tag in `kustomization.yaml`. The signed images of the submission package are used with `make up IMAGE_SOURCE=archive ARCHIVE_DIR=<package>/Image` (#186): `scripts/k8s-load-package-images.sh` checks the archives against `SHA256SUMS`, `image-ref.txt` and `digest.txt`, loads them and tags them like the local images, `kind load` brings them into the cluster, and `scripts/k8s-check-loaded-images.sh` compares the layers in the node with those in Docker (the pod's `imageID` cannot be used: containerd records its own digest on import). The signature is not checked there, and the admission check of #45 is not installed (`make down` first if an earlier registry cluster has it). The signed images of the pipeline are used from GHCR with `make up IMAGE_SOURCE=registry` (#43): `make registry-images` verifies both with cosign (`scripts/verify-image.sh`), `scripts/k8s-registry-overlay.sh` writes an overlay in `.cache/k8s-registry/` that replaces the images by the digests of `reports/images/<component>/image-ref.txt`, and the cluster pulls them from GHCR itself (nothing is loaded). With `GHCR_USER` and `GHCR_TOKEN` set a pull secret `ghcr-pull` is created and added to the Deployments, which is needed once the packages are private. The same variables also give Kyverno access to private packages (#196): `scripts/k8s-admission.sh` creates the secret `ghcr-pull` in the namespace `kyverno` and the `ImageValidatingPolicy` references it (`spec.credentials.secrets`); without them the policy reads GHCR anonymously. `make verify-admission` uses them for its registry request, too.

## Checks

- `make verify` (`scripts/test-netpol.sh`): two controls (the tool works), five connections that must be blocked, five that must work, and one run of the guest-cleanup CronJob that must complete; the output goes to `reports/netpol/` (git-ignored, copied to the evidence by #44).
- Pod Security Admission: a privileged pod in the namespace is rejected by the API server (`violates PodSecurity "restricted:latest"`).
- `trivy config infrastructure/k8s` (Trivy 0.76.2): no HIGH and no CRITICAL finding. The remaining LOW and MEDIUM findings are explained: *no image tag* and *default namespace* (Kustomize adds tag and namespace when it renders), *untrusted registry* (GHCR is our registry), *ConfigMap with sensitive content* (a false positive on the keys `LOG_LEVEL` and `PORT`), and *UID/GID below 10000* for the database and its migration job (the `postgres` user of the image has UID 70).
- Unknown paths on the host answer with the SPA's `index.html` (a single-page app), so `https://doctorholiday.localhost/readyz` shows the HTML page, not the backend's readiness; the backend's probes stay inside the cluster.

## Known gaps

- **Images by tag, locally:** the local build is tagged `dev` (a build of this checkout, not a registry reference). The pipeline replaces the tag by the digest of the signed image (#43). The database image is pinned by digest.
- **Calico images by tag:** the upstream manifest references its images by tag, not by digest. The manifest itself is pinned by URL tag and SHA-256. Kyverno's manifest does the same, but `scripts/pin-kyverno-images.sh` replaces its tags by the digests pinned in `versions.env` before it is applied (#214); the same could be done for Calico.
- **No signature check for the local build:** `make up` builds and loads unsigned images tagged `dev`, so the admission check (#45) is only installed with `IMAGE_SOURCE=registry`. A cluster that has it refuses a later local deployment; run `make down` first.
- **Traefik is ours to update:** its Deployment is a manifest in this repository (not an upstream bundle), so a new release means a new image digest in `infrastructure/kind/traefik.yaml` and, if the CRDs changed, a new URL and checksum in `versions.env`.
- **No TLS inside the cluster:** traffic from the ingress to the pods and from the backend to the database is plain, protected by the NetworkPolicies (TH-71, TH-74 in the threat model).
- **Self-signed certificate:** browsers warn once; there is no public CA for a local name.

## Troubleshooting

- `bind: address already in use` while creating the cluster: ports 80 or 443 are taken by another program on this machine. Stop it, or change `hostPort` in `infrastructure/kind/kind-config.yaml`.
- `make up` hangs at `wait`: `make status` and `make logs` show which pod is not Ready; a pod rejected by Pod Security shows the reason in `kubectl --context kind-doctorholiday -n doctorholiday get events`.
- Start over completely: `make down && make up`.
