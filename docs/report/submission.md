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
4. The repository and the GHCR packages stay public (D-14), so no login is needed to pull the images. The instructor is already a collaborator with the role Write; the brief names "Maintainer", which GitHub does not offer for a repository of a personal account (D-14). If the team switches to private after all: make the packages private as well and `docker login ghcr.io` first.
5. `git pull`, a clean working tree on `main`.

Then:

```sh
make package TEAM=<nr>
make package-check TEAM=<nr>
make package-split TEAM=<nr>
```

Needs git, docker, cosign (`COSIGN=<path>` if it is not on the PATH) and python3; on Windows use Git Bash. Options through `PACKAGE_ARGS`: `--run <number>` (a specific run), `--allow-unsynced-evidence` (take `/evidence/` from the `evidence` branch and add it to `repository.zip` while the sync pull request is not merged; the package then says so), `--allow-stale-pdf`, `--allow-dirty`. The package is always built from the **committed** state (`HEAD`), never from the working tree.

## Uploading it to Moodle (D-15)

Moodle takes at most **three files of 100 MB** each. The package built from run 327 has 155 MB: the image archives 48 and 33 MB (their layers are already compressed), `repository.zip` 70 MB, of which 65 MB are the reports of all 110 runs in `/evidence/` that the brief asks for (§7a-v, "aller Runs"; identical reports of different runs are stored once by git, but once per file by ZIP). Leaving reports out is therefore not an option, so the package is split instead:

```sh
make package-split TEAM=<nr>
```

`scripts/package.py split` cuts `dist/team-<nr>.zip` byte for byte into the fewest equal parts of at most 95 MB (`team-<nr>.zip.001`, `.002`, at most three; 155 MB gives two parts of 78 MB), checks that the joined parts have the SHA-256 of the package and writes `dist/team-<nr>-LIESMICH.txt`: how to join the parts (`cat team-<nr>.zip.0* > team-<nr>.zip`, `copy /b` on Windows, or open `.001` in 7-Zip, Keka or WinRAR) and the checksums of the package and of each part. Upload the parts and, with two parts, `team-<nr>-LIESMICH.txt` as the third file (or paste its text into the submission). Joined, the parts are exactly the checked `team-<nr>.zip`; nothing in it changes. A package of at most 95 MB is not split.

## What the check verifies

`make package-check` (about 7 minutes, most of it the secret scan):

- the structure is exactly the one above: nothing missing, nothing extra, every report kind present for every image, the required files in `repository.zip` (frontend, backend, `infrastructure/k8s`, the pipeline, `VERSION.txt`, README, Makefile, a report in every `evidence/<image>/<type>/`) and no `.git/`;
- `SHA256SUMS` lists every file and every hash matches;
- `image-ref.txt` is a reference by digest and matches `digest.txt`; `cosign.pub` is the committed public key;
- no private key, `.env` or `.secrets/` file anywhere, also not inside `repository.zip` (`.env.example` files are allowed);
- `--images`: each `.tar` loads with `docker load` and `cosign verify` with the key **from the package** accepts the reference in `image-ref.txt`;
- `--secrets`: Gitleaks (the repository's `.gitleaks.toml`) finds nothing in the extracted package, the repository ZIP included; the image archives are skipped, their layers are scanned by Trivy in the pipeline.

`make test-package` tests the structure check itself without Docker (eleven cases: a missing file, a changed file, an extra entry, a key, a `.env`, a mismatch of reference and digest, a missing report, a different public key and more) and the split (five cases: the parts join to the same file, the fewest parts are used, a small package stays whole, old parts are removed, more than three parts are refused).

## Deploying the images of the package

```sh
unzip team-<nr>.zip -d abgabe && unzip abgabe/repository.zip -d abgabe/repo && cd abgabe/repo/doctorholiday
make up IMAGE_SOURCE=archive ARCHIVE_DIR=../../Image
```

`make up` then uses the two `.tar` files instead of building (#186). `scripts/k8s-load-package-images.sh` checks each archive against `SHA256SUMS`, checks that `image-ref.txt` names this project's image by the digest in `digest.txt`, loads it, requires that the loaded image id equals `digest.txt`, and tags it like the local images so the committed manifests stay unchanged. After `kind load`, `scripts/k8s-check-loaded-images.sh` compares the layers of each image in the kind node with those in Docker. A missing or changed file stops it with a message that names the file. It needs no registry, no build, no git and no Python.

The Kyverno admission check of #45 is not installed on this path either (it needs registry digests; a cluster that has it from an earlier `IMAGE_SOURCE=registry` run refuses these images, so run `make down` first). The signature is **not** checked on this path: it is made over the registry digest, which a loaded image does not have. Verify it with the key and the bundle of the package while GHCR is reachable (`make package-check` does), or deploy with `IMAGE_SOURCE=registry`, which verifies it first. The base images, the kind node image and the Calico and Traefik manifests are still downloaded, so the path is registry-free, not network-free.

## Limits

- **Verification of a loaded image needs the registry.** A loaded image has no registry digest, and the signature is over that digest. `cosign verify` therefore checks the reference in `image-ref.txt` against GHCR with the key of the package; `image.bundle` and `attestation.bundle` hold the signature and the SBOM attestation as evidence next to it (no transparency log, D-10).
- The package takes the documentation PDF as committed; it does not build it.

## Test of the script (2026-12-11)

Built for `--team 99` from run 161 (commit `a8eb1b8`) with `--allow-unsynced-evidence`: both signatures verified, both images pulled and saved, 143 files; `package-check --images --secrets`: both archives load, both signatures verify with the key from the package, Gitleaks found nothing. The dry run on a clean machine with the real team number is #52.
