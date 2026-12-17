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

Moodle takes at most **three files of 100 MB** each, and only some file types: `.zip` is accepted, `.txt` and byte pieces such as `.001` are not. The package built from run 336 has 158 MB: the image archives 48 and 33 MB (their layers are already compressed), `repository.zip` 73 MB, of which 68 MB are the reports of all runs in `/evidence/` that the brief asks for (§7a-v, "aller Runs"; identical reports of different runs are stored once by git, but once per file by ZIP). Leaving reports out is therefore not an option, so the package is split instead:

```sh
make package-split TEAM=<nr>
```

`scripts/package.py split` distributes the content of `dist/team-<nr>.zip` over the fewest normal ZIP files of at most 95 MB, `dist/team-<nr>-teil1.zip`, `-teil2.zip` (at most three). A folder of `Image/` and every other top-level entry stay whole in one part (first fit, largest first); the package of run 336 gives `teil1` with `repository.zip`, `Dokumentation/`, `Threat Modelling/` and `SHA256SUMS` (77 MB) and `teil2` with `Image/backend/` and `Image/frontend/` (81 MB). Every part carries `LIESMICH.txt` (German): what is in which part, how to extract all parts into one folder and how to check it with `shasum -a 256 -c SHA256SUMS`. The script reads every file back from the parts and compares it with the package: each file is in exactly one part, byte for byte. Upload only the parts. Each opens on its own, nothing has to be joined; extracted into one folder they give exactly the files of the checked `team-<nr>.zip` plus `LIESMICH.txt`. A package of at most 95 MB is not split.

## What the check verifies

`make package-check` (about 7 minutes, most of it the secret scan):

- the structure is exactly the one above: nothing missing, nothing extra, every report kind present for every image, the required files in `repository.zip` (frontend, backend, `infrastructure/k8s`, the pipeline, `VERSION.txt`, README, Makefile, a report in every `evidence/<image>/<type>/`) and no `.git/`;
- `SHA256SUMS` lists every file and every hash matches;
- `image-ref.txt` is a reference by digest and matches `digest.txt`; `cosign.pub` is the committed public key;
- no private key, `.env` or `.secrets/` file anywhere, also not inside `repository.zip` (`.env.example` files are allowed);
- `--images`: each `.tar` loads with `docker load` and `cosign verify` with the key **from the package** accepts the reference in `image-ref.txt`;
- `--secrets`: Gitleaks (the repository's `.gitleaks.toml`) finds nothing in the extracted package, the repository ZIP included; the image archives are skipped, their layers are scanned by Trivy in the pipeline.

`make test-package` tests the structure check itself without Docker (eleven cases: a missing file, a changed file, an extra entry, a key, a `.env`, a mismatch of reference and digest, a missing report, a different public key and more) and the split (seven cases: the parts are ZIP files that together hold every file of the package byte for byte, an image folder stays in one part, the fewest parts are used, a small package stays whole, old parts are removed, more than three parts and a folder larger than a part are refused).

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
