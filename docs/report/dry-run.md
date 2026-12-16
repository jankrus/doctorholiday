# Reproducibility dry run (#52)

The examiner follows the README on their own machine. This page records what happens when someone does that with
nothing but the README, and what it found. Both paths were run: from a fresh clone and from the submission ZIP only.
The logs are in [`docs/presentation/`](../presentation/): `dry-run-repo-2026-12-13.log` (path 1) and
`dry-run-zip-2026-12-13.log` (path 2, the successful run).

## Path 1: fresh clone, 13 December 2026

**Environment.** A fresh `alpine:3.22` container on Docker Desktop (Docker 29.9.3, Windows 11), talking to the host's
Docker daemon. Only what the README's prerequisites table says was installed: `git`, `make`, `bash`, `openssl`, `curl`,
the Docker CLI, `kind` v0.33.0 (README link) and `kubectl` v1.35.12. Then `git clone https://github.com/jankrus/doctorholiday.git`
at `main` (`4f37872`), and the steps of the README's quick start. The author's checkout and tools were not involved. The
author's old kind cluster was removed first, so ports 80 and 443 were free.

| Step | Result |
| :--- | :--- |
| `make check-tools` | ok |
| `make up`, first run | `Ready` after **925 s** (15.4 minutes: image downloads, the Docker builds of frontend and backend) |
| `make up`, second run | `Ready` after 35 s, nothing changed |
| `make status` | postgres, backend and frontend ready |
| `make verify` | 9 of 9 checks passed (2 controls, 3 connections blocked, 4 allowed) |
| `make smoke` | 16 checks passed, **1 failed**: the roles came back empty, see finding 1 |
| `https://doctorholiday.localhost` through the ingress | HTTP 200 |
| `make down` | ok, no cluster left |

## Findings

1. **`make smoke` needs Python and said so badly.** The test reads the JSON answers of the API with Python. On a machine
   without it every role was empty and the test failed with "second account has role ''". Python is not in the README's
   prerequisites, and `make up` does not need it, so the examiner would meet this only in `make smoke`. Fixed: the script
   stops at once with "python3 is required ...", `make check-tools` prints a note, and the prerequisites table lists
   `python3` (only for `make smoke` and the evaluation of the scanners).
2. **The first run takes 15 minutes, the README said "a few minutes".** Fixed in the README with the measured time. It
   was measured with a warm Docker cache (base images were there); an examiner who starts cold needs longer.
3. **Not a defect:** the build prints `pip` warnings about running as root and `npm` notes about deprecated packages
   (ESLint 8, glob 7). Both are known (ESLint migration: #172) and do not affect the result.

## Path 2: only the submission ZIP, 14 December 2026

**Environment.** The same fresh Alpine container, but it saw nothing except `team-99.zip` (mounted read-only): no
clone, no access to the author's checkout. The package was built on the author's Windows machine with
`make package TEAM=99` from pipeline run 173 (commit `3569fd7`, `--allow-unsynced-evidence`, because `evidence/` is not
in `main` yet) and checked with `make package-check` (`Package OK`: structure, checksums, both signatures with the key
from the package, Gitleaks over the extracted package).

| Step | Result |
| :--- | :--- |
| `unzip team-99.zip`, `sha256sum -c SHA256SUMS` | all checksums match |
| `docker load` of `backend.tar` and `frontend.tar` | the loaded image id equals `digest.txt`, for both |
| unzip `repository.zip` (folder `doctorholiday/`, no `.git`), `make check-tools` | ok |
| `make up`, first run, **with the first package** | stopped at once: `scripts/k8s-apply-pinned.sh: Permission denied` (finding 4) |
| `make up`, first run, with the rebuilt package | `Ready` after 420 s (warm Docker cache) |
| `make up`, second run | `Ready` after 28 s |
| `make verify` | 9 of 9 checks passed |
| `make smoke` (with `EXPECT_FIRST_ADMIN=1`) | 18 of 18 passed, the first login on a fresh system became `ADMIN` |
| `make down` | ok |

4. **A package built on Windows had no executable scripts.** `zipfile` writes the system "MS-DOS" into every entry on
   Windows, and `unzip` on Linux and macOS then ignores the Unix mode: all 19 shell scripts of `repository.zip` came out
   without the executable bit, and `make up` stopped at its second step. This would have hit the examiner at the very first
   command. Fixed in `scripts/package.py`: the entries carry the Unix system and the file type bits. `make package-check`
   now fails if a script of `scripts/` or `infrastructure/` would not be executable after unzip (tested on the old package:
   all 19 reported; on the rebuilt one: `Package OK`; unit test added).
5. **`make up` from the ZIP printed `fatal: not a git repository`** twice, because the image build asks git for the
   revision and `repository.zip` has no `.git` (as `git archive` makes it). Harmless, but alarming to read. The build now
   falls back to the revision label `no-git` without the message.
6. **The README promised a deployment from the `.tar` files that did not exist.** It said "kommt mit dem Paket aus #51".
   `make up` knew two image sources: it builds from the checkout (`IMAGE_SOURCE=local`, the default) or pulls the signed
   images from GHCR by digest (`registry`); it never used the `.tar` files. Resolved by #186: a third source `archive`,
   see path 2b.

### Path 2b: the signed images from the package, 14 December 2026

`make up IMAGE_SOURCE=archive ARCHIVE_DIR=<package>/Image` (#186), in the same kind of fresh container: the repository
from a `git archive` (no `.git`, like `repository.zip`), the `Image/` folder and `SHA256SUMS` of the package of path 2
mounted read-only. Log: [`dry-run-archive-2026-12-14.log`](../presentation/dry-run-archive-2026-12-14.log).

| Step | Result |
| :--- | :--- |
| `make archive-images` without `ARCHIVE_DIR` | stops: "IMAGE_SOURCE=archive needs ARCHIVE_DIR=..." |
| `make up IMAGE_SOURCE=archive ARCHIVE_DIR=...` | `Ready` after 218 s; both loaded image ids equal `digest.txt`; the node holds the same layers (7 and 13) |
| second `make up` | `Ready` after 43 s |
| `make verify`, `make smoke` | all checks passed, the first login became `ADMIN` |
| `make down` | ok |

Damaged packages were tried on the loading script alone: a missing archive, an archive that is not the one of
`SHA256SUMS`, a changed `digest.txt` and a reference to another project each stop it with a message that names the file;
without `SHA256SUMS` it notes that and still checks the rest. The layer check was tried against the running cluster: it
fails for an image with other layers, for an image that is not in the node and for a missing node.

7. **The pod's `imageID` is not `digest.txt`, and that is fine.** The first check compared the `imageID` of the pods with
   `digest.txt` and failed. containerd records its own digest when it imports an archive (`import-<date>@sha256:...`), so it
   never equals the digest of the registry image. The layer ids (diff ids) stay the same on import and identify the
   content, so `scripts/k8s-check-loaded-images.sh` compares those. The signature is still not checked on this path
   (`docs/report/submission.md`, "Deploying the images of the package").

## What this run did not cover

- **Offline.** All runs had internet: base images, the kind node image and the Calico and Traefik manifests were
  downloaded. Nothing in the README claims otherwise (section "Offline-Weg").
- **The package with the real team number and a synced `evidence/`.** The run used team 99 and `--allow-unsynced-evidence`
  (D-09). The steps in `submission.md` before the submission are still to be done once.
- **The app flows in a browser** (first admin login, MFA, working hours and absences, patient booking). The smoke test
  covers registration, the first login, the patient session, the doctor list, the appointment list, the refusal of the
  audit log and the logout through the API. A booking in the cluster needs a doctor, and doctors in a cluster exist only
  through invitations (#55), which the smoke test does not use yet (D-11).
- **The smoke test as changed by #21.** Since #21 the first admin logs in to `MFA_ENROLLMENT_REQUIRED`, so the smoke test enrols
  it with a TOTP code before it reads the role; the 18 checks above are from before that change.
- **A repeat of `make smoke` after the fix on a fresh cluster.** The fix only adds the early stop; the check that the first
  account becomes `ADMIN` ran on GitHub in the deploy job of the pipeline (run 95 and later), not in this run.
- **A real clean machine.** A container is not a virtual machine, and the Docker cache was warm.
