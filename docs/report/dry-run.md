# Reproducibility dry run (#52)

The examiner follows the README on their own machine. This page records what happens when someone does that with
nothing but the README, and what it found. The complete log is in
[`docs/presentation/dry-run-repo-2026-12-13.log`](../presentation/dry-run-repo-2026-12-13.log).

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

## What this run did not cover

- **Path 2, the submission ZIP with the offline image load.** It needs the package script of #51, which was not on `main`
  yet. The acceptance criterion "both paths succeed" is therefore still open.
- **The app flows in a browser** (first admin login, MFA, working hours and absences, patient booking). The smoke test
  covers registration, the first login, the patient session, the doctor list, the appointment list, the refusal of the
  audit log and the logout through the API. A booking in the cluster needs a doctor, and doctors in a cluster exist only
  through invitations (#55), which are not built yet.
- **A repeat of `make smoke` after the fix on a fresh cluster.** The fix only adds the early stop; the check that the first
  account becomes `ADMIN` ran on GitHub in the deploy job of the pipeline (run 95 and later), not in this run.
- **A real clean machine.** A container is not a virtual machine, and the Docker cache was warm.
