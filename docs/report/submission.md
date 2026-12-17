# Submission package

Brief §7b, issue #51. `make package TEAM=<nr>` builds `dist/team-<nr>.zip` from the latest signed release run, `make package-check TEAM=<nr>` checks it. Both are driven by [`scripts/package.py`](../../scripts/package.py).

## What is in the ZIP

```
team-<nr>.zip
├── Image/
│   ├── backend/   backend.tar  image-ref.txt  digest.txt  cosign.pub  image.bundle  attestation.bundle  README.txt
│   │              reports/{run,sast,sbom,sca,secrets,signing}/<run>-<sha>-<file>
│   └── frontend/  the same
├── Dokumentation/ documentation.pdf  documentation.md  docs/ (the whole documentation tree, links keep working)
├── Threat Modelling/  system model with the DFD and trust boundaries, STRIDE analysis, attack tree (md and diagrams)
├── repository.zip     the repository as committed (git archive of HEAD) with /evidence/
└── SHA256SUMS         checksum of every file above
```

| Brief §7b | Where |
| :--- | :--- |
| final image as .tar | `Image/<image>/<image>.tar`, tagged `<VERSION>-<short sha>` like the pipeline's tag |
| `image-ref.txt`, `digest.txt` | the full reference by digest and its SHA-256 digest, from the evidence of the run |
| all final reports of the images | `Image/<image>/reports/`: the run log files, SAST, SBOM, SCA, secrets and signing reports of that run |
| public key | `Image/<image>/cosign.pub` (the key of `infrastructure/signing/cosign.pub`) |
| `image.bundle` | the signature bundle of the image; the SBOM attestation is `attestation.bundle` |
| documentation | `Dokumentation/` |
| repository as ZIP | `repository.zip` |
| threat modelling | `Threat Modelling/` |

The images are the ones the **pipeline** built and signed, not a local build: the digests come from the evidence of the newest run that has both images (or the one given with `--run <number>`), the signature is verified with cosign **before** anything is written, then each image is pulled by digest and saved.

## Building it

Before the submission, once (D-09, [deviations.md](deviations.md)):

1. The last pipeline run on `main` is green and has finished its `evidence` job.
2. `make evidence-sync`, commit the result on a branch and merge that pull request, so `evidence/` in `main` holds the runs and `repository.zip` is complete.
3. `make report` and commit `docs/report/documentation.pdf` if `documentation.md` changed (the package refuses a PDF older than the Markdown).
4. The repository and the GHCR packages stay public (D-14), so no login is needed to pull the images. If the instructor should be a maintainer (brief §7a), invite him as a collaborator with the role **Maintain** (GitHub user name needed); that works for a public repository. If the team switches to private after all: make the packages private as well and `docker login ghcr.io` first.
5. `git pull`, a clean working tree on `main`.

Then:

```sh
make package TEAM=<nr>
make package-check TEAM=<nr>
```

Needs git, docker, cosign (`COSIGN=<path>` if it is not on the PATH) and python3; on Windows use Git Bash. Options through `PACKAGE_ARGS`: `--run <number>` (a specific run), `--allow-unsynced-evidence` (take `/evidence/` from the `evidence` branch and add it to `repository.zip` while the sync pull request is not merged; the package then says so), `--allow-stale-pdf`, `--allow-dirty`. The package is always built from the **committed** state (`HEAD`), never from the working tree.

## What the check verifies

`make package-check` (about 7 minutes, most of it the secret scan):

- the structure is exactly the one above: nothing missing, nothing extra, every report kind present for every image, the required files in `repository.zip` (frontend, backend, `infrastructure/k8s`, the pipeline, `VERSION.txt`, README, Makefile, a report in every `evidence/<image>/<type>/`) and no `.git/`;
- `SHA256SUMS` lists every file and every hash matches;
- `image-ref.txt` is a reference by digest and matches `digest.txt`; `cosign.pub` is the committed public key;
- no private key, `.env` or `.secrets/` file anywhere, also not inside `repository.zip` (`.env.example` files are allowed);
- `--images`: each `.tar` loads with `docker load` and `cosign verify` with the key **from the package** accepts the reference in `image-ref.txt`;
- `--secrets`: Gitleaks (the repository's `.gitleaks.toml`) finds nothing in the extracted package, the repository ZIP included; the image archives are skipped, their layers are scanned by Trivy in the pipeline.

`make test-package` tests the structure check itself without Docker (eleven cases: a missing file, a changed file, an extra entry, a key, a `.env`, a mismatch of reference and digest, a missing report, a different public key and more).

## Deploying the images of the package

```sh
unzip team-<nr>.zip -d abgabe && unzip abgabe/repository.zip -d abgabe/repo && cd abgabe/repo/doctorholiday
make up IMAGE_SOURCE=archive ARCHIVE_DIR=../../Image
```

`make up` then uses the two `.tar` files instead of building (#186). `scripts/k8s-load-package-images.sh` checks each archive against `SHA256SUMS`, checks that `image-ref.txt` names this project's image by the digest in `digest.txt`, loads it, requires that the loaded image id equals `digest.txt`, and tags it like the local images so the committed manifests stay unchanged. After `kind load`, `scripts/k8s-check-loaded-images.sh` compares the layers of each image in the kind node with those in Docker. A missing or changed file stops it with a message that names the file. It needs no registry, no build, no git and no Python.

The Kyverno admission check of #45 is not installed on this path either (it needs registry digests; a cluster that has it from an earlier `IMAGE_SOURCE=registry` run refuses these images, so run `make down` first). The signature is **not** checked on this path: it is made over the registry digest, which a loaded image does not have. Verify it with the key and the bundle of the package while GHCR is reachable (`make package-check` does), or deploy with `IMAGE_SOURCE=registry`, which verifies it first. The base images, the kind node image and the Calico and Traefik manifests are still downloaded, so the path is registry-free, not network-free.

## Limits

- **Verification of a loaded image needs the registry.** A loaded image has no registry digest, and the signature is over that digest. `cosign verify` therefore checks the reference in `image-ref.txt` against GHCR with the key of the package; `image.bundle` and `attestation.bundle` hold the signature and the SBOM attestation as evidence next to it (no transparency log, D-10).
- **Size.** The package built from run 161 is about 104 MiB (images 44 and 31 MiB, the repository 26 MiB with the evidence). The upload limit of Moodle is not known to us.
- The package takes the documentation PDF as committed; it does not build it.

## Test of the script (2026-12-11)

Built for `--team 99` from run 161 (commit `a8eb1b8`) with `--allow-unsynced-evidence`: both signatures verified, both images pulled and saved, 143 files; `package-check --images --secrets`: both archives load, both signatures verify with the key from the package, Gitleaks found nothing. The dry run on a clean machine with the real team number is #52.
