#!/usr/bin/env python3
"""Builds and checks the submission package team-<nr>.zip (issue #51, exam brief §7b).

    python3 scripts/package.py build --team <nr> [--run <number>] [options]
    python3 scripts/package.py check dist/team-<nr>.zip [--images] [--secrets]
    python3 scripts/package.py split dist/team-<nr>.zip [--limit-mb 95] [--max-parts 3]

`build` makes dist/team-<nr>.zip from the latest signed release run:

    Image/<image>/<image>.tar, image-ref.txt, digest.txt, cosign.pub, image.bundle,
                  attestation.bundle, README.txt, reports/<run|sast|sbom|sca|secrets|signing>/...
    Dokumentation/documentation.pdf, documentation.md and the docs/ tree
    Threat Modelling/ the system model with the DFD, the STRIDE analysis and the attack tree
    repository.zip   the repository as committed (git archive of HEAD), with the evidence
    SHA256SUMS       checksums of everything above

The images are the ones the pipeline pushed: their digests come from the evidence of the run
(`evidence/<image>/run/<run>-<sha>-image-ref.txt`), the signature is verified with cosign before
anything is written, then each image is pulled by digest and saved as a .tar. Needs git, docker and
cosign (COSIGN overrides the command). The evidence of the run comes from HEAD if `make
evidence-sync` has brought it into `main`, otherwise (with --allow-unsynced-evidence) from the
`evidence` branch, which is then also added to repository.zip.

`check` verifies the structure of a package exactly (nothing missing, nothing extra), the checksums,
that no key or .env file is inside (also inside repository.zip) and, optionally, that every image
loads (--images: docker load, same image ID, cosign verify of the digest) and that Gitleaks finds no
secret in the extracted content (--secrets, needs docker). Exit code 1 and one line per problem.

`split` distributes the content of the package over at most three normal ZIP files <stem>-teil1.zip,
-teil2.zip, ... of at most 95 MB each, for the upload limit of Moodle (100 MB per file, three files,
only some file types: .zip yes, .txt or .001 no); each part carries LIESMICH.txt.

Standard library only.
"""

import argparse
import hashlib
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

IMAGES = ("backend", "frontend")
REPO_URL = "ghcr.io/jankrus/doctorholiday-{image}"
REF_PATTERN = re.compile(r"^ghcr\.io/jankrus/doctorholiday-(backend|frontend)@(sha256:[0-9a-f]{64})$")
REPORT_TYPES = ("run", "sast", "sbom", "sca", "secrets", "signing")
IMAGE_FILES = ("{image}.tar", "image-ref.txt", "digest.txt", "cosign.pub", "image.bundle", "attestation.bundle", "README.txt")
TOP_LEVEL = {"Image", "Dokumentation", "Threat Modelling", "repository.zip", "SHA256SUMS"}
FORBIDDEN = re.compile(
    r"(^|/)(\.env|cosign\.key|id_rsa|id_ed25519|\.secrets)(/|$)|\.(key|pem|p12|pfx)$|(^|/)\.env\.(?!(example|sample|template)$)"
)
REQUIRED_IN_REPOSITORY = (
    "frontend/", "backend/", "infrastructure/k8s/", ".github/workflows/ci-cd.yml", "VERSION.txt", "README.md", "Makefile",
    "infrastructure/signing/cosign.pub",
)
THREAT_MODEL_REQUIRED = ("system-model.md", "dfd.png", "stride.md", "attack-tree.md", "attack-tree.png")
DOC_EXCLUDED = ("docs/presentation/", "docs/sbd_pruefungsleistung_3er.pdf")


class PackageError(Exception):
    pass


def run(cmd, **kwargs):
    try:
        return subprocess.run(cmd, capture_output=True, **kwargs)
    except FileNotFoundError as exc:
        raise PackageError(f"command not found: {cmd[0]} (install it, or set COSIGN for cosign)") from exc


def git(root: Path, *args: str) -> bytes:
    result = run(["git", "-C", str(root), *args])
    if result.returncode != 0:
        raise PackageError(f"git {' '.join(args)} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def git_ok(root: Path, *args: str) -> bool:
    return run(["git", "-C", str(root), *args]).returncode == 0


def ls_tree(root: Path, ref: str, prefix: str) -> list[str]:
    out = git(root, "ls-tree", "-r", "--name-only", ref, "--", prefix).decode("utf-8")
    return [line for line in out.splitlines() if line]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------------------------ build

def pick_evidence_source(root: Path, allow_unsynced: bool) -> str:
    """`HEAD` if the evidence is in main, else the evidence branch (only with the flag)."""
    if any(not n.endswith("README.md") for n in ls_tree(root, "HEAD", "evidence/backend/run/")):
        return "HEAD"
    if not allow_unsynced:
        raise PackageError(
            "evidence/ in main holds no run yet. Run `make evidence-sync`, merge that pull request and build "
            "again (D-09), or pass --allow-unsynced-evidence to take it from the evidence branch."
        )
    for ref in ("origin/evidence", "evidence"):
        if git_ok(root, "rev-parse", "--verify", "--quiet", ref):
            print(f"WARNING: evidence/ in main is not synced; taking the evidence from {ref} and adding it to repository.zip")
            return ref
    raise PackageError("no evidence branch found (git fetch origin evidence)")


def pick_run(root: Path, source: str, wanted: int | None) -> tuple[str, str]:
    """(prefix, short sha) of the run: the newest one with an image reference for both images."""
    runs: dict[str, set[str]] = {}
    for image in IMAGES:
        for name in ls_tree(root, source, f"evidence/{image}/run/"):
            m = re.match(r"^evidence/%s/run/(\d{5})-([0-9a-f]+)-image-ref\.txt$" % image, name)
            if m:
                runs.setdefault(f"{m.group(1)}-{m.group(2)}", set()).add(image)
    complete = sorted(p for p, imgs in runs.items() if imgs == set(IMAGES))
    if wanted is not None:
        complete = [p for p in complete if int(p.split("-")[0]) == wanted]
    if not complete:
        raise PackageError(f"no run with an image reference for both images{f' (run {wanted})' if wanted else ''}")
    prefix = complete[-1]
    return prefix, prefix.split("-")[1]


def read_evidence(root: Path, source: str, image: str, kind: str, name: str) -> bytes:
    return git(root, "show", f"{source}:evidence/{image}/{kind}/{name}")


def evidence_names(root: Path, source: str, image: str, kind: str, prefix: str) -> list[str]:
    names = ls_tree(root, source, f"evidence/{image}/{kind}/")
    return sorted(Path(n).name for n in names if Path(n).name.startswith(prefix + "-"))


def cosign_cmd() -> list[str]:
    return [os.environ.get("COSIGN", "cosign")]


def verify_signature(root: Path, ref: str) -> None:
    key = root / "infrastructure/signing/cosign.pub"
    result = run([*cosign_cmd(), "verify", "--key", str(key), "--insecure-ignore-tlog=true", ref])
    if result.returncode != 0:
        raise PackageError(f"cosign verify failed for {ref}:\n{result.stderr.decode('utf-8', 'replace')[-600:]}")


def build_image(root: Path, source: str, image: str, prefix: str, short_sha: str, version: str, out: Path) -> dict:
    ref = read_evidence(root, source, image, "run", f"{prefix}-image-ref.txt").decode("utf-8").strip()
    digest = read_evidence(root, source, image, "run", f"{prefix}-digest.txt").decode("utf-8").strip()
    m = REF_PATTERN.match(ref)
    if not m or m.group(1) != image or m.group(2) != digest:
        raise PackageError(f"{image}: image-ref.txt ('{ref}') and digest.txt ('{digest}') do not match")
    print(f"{image}: {ref}")
    verify_signature(root, ref)
    print(f"{image}: signature verified")

    folder = out / "Image" / image
    folder.mkdir(parents=True, exist_ok=True)
    tag = f"{REPO_URL.format(image=image)}:{version}-{short_sha}"
    for cmd in (["docker", "pull", "--quiet", ref], ["docker", "tag", ref, tag]):
        result = run(cmd)
        if result.returncode != 0:
            raise PackageError(f"{' '.join(cmd[:2])} failed for {image}: {result.stderr.decode('utf-8', 'replace').strip()}")
    inspect = run(["docker", "image", "inspect", "--format", "{{.Id}} {{json .RepoDigests}}", tag])
    image_id, _, digests = inspect.stdout.decode("utf-8").strip().partition(" ")
    if digest not in digests:
        raise PackageError(f"{image}: the pulled image does not carry the digest {digest}")
    tar = folder / f"{image}.tar"
    result = run(["docker", "save", "--output", str(tar), tag])
    if result.returncode != 0:
        raise PackageError(f"docker save failed for {image}: {result.stderr.decode('utf-8', 'replace').strip()}")
    print(f"{image}: saved {tar.name} ({tar.stat().st_size // 1024 // 1024} MiB), image id {image_id}")

    (folder / "image-ref.txt").write_text(ref + "\n", encoding="utf-8", newline="\n")
    (folder / "digest.txt").write_text(digest + "\n", encoding="utf-8", newline="\n")
    shutil.copyfile(root / "infrastructure/signing/cosign.pub", folder / "cosign.pub")
    (folder / "image.bundle").write_bytes(read_evidence(root, source, image, "signing", f"{prefix}-signature-{image}.bundle"))
    (folder / "attestation.bundle").write_bytes(read_evidence(root, source, image, "signing", f"{prefix}-attestation-{image}.bundle"))
    (folder / "README.txt").write_text(
        f"Image {image} of Doctor Holiday, built and signed by pipeline run {int(prefix.split('-')[0])} (commit {short_sha}).\n\n"
        f"image-ref.txt     full reference by digest, in the registry (GHCR)\n"
        f"digest.txt        the SHA-256 digest of the image manifest\n"
        f"{image}.tar          the image, tagged {tag}\n"
        f"cosign.pub        public key that signed the image\n"
        f"image.bundle      signature bundle (cosign 3, no transparency log, see D-10 in the documentation)\n"
        f"attestation.bundle  signed CycloneDX SBOM of the image\n"
        f"reports/          reports of the run: run, sast, sbom, sca, secrets, signing\n\n"
        f"Load and check:\n"
        f"  docker load -i {image}.tar\n"
        f"  cosign verify --key cosign.pub --insecure-ignore-tlog=true $(cat image-ref.txt)\n"
        f"  cosign verify-attestation --key cosign.pub --type cyclonedx --insecure-ignore-tlog=true $(cat image-ref.txt)\n"
        f"The loaded image has the image id {image_id}.\n",
        encoding="utf-8", newline="\n",
    )
    reports = 0
    for kind in REPORT_TYPES:
        names = evidence_names(root, source, image, kind, prefix)
        if kind in ("run", "sast", "sbom", "sca", "secrets", "signing") and not names:
            raise PackageError(f"{image}: no {kind} report of run {prefix} in the evidence")
        for name in names:
            target = folder / "reports" / kind / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(read_evidence(root, source, image, kind, name))
            reports += 1
    print(f"{image}: {reports} report files of run {prefix}")
    return {"image": image, "id": image_id}


def stale_pdf(root: Path) -> bool:
    md = int(git(root, "log", "-1", "--format=%ct", "--", "docs/report/documentation.md").decode().strip() or 0)
    pdf = int(git(root, "log", "-1", "--format=%ct", "--", "docs/report/documentation.pdf").decode().strip() or 0)
    return md > pdf + 60


def copy_documents(root: Path, out: Path, allow_stale_pdf: bool) -> None:
    for required in ("docs/report/documentation.pdf", "docs/report/documentation.md"):
        if not git_ok(root, "cat-file", "-e", f"HEAD:{required}"):
            raise PackageError(f"{required} is not committed")
    if stale_pdf(root) and not allow_stale_pdf:
        raise PackageError("docs/report/documentation.md is newer than documentation.pdf: run `make report` and commit it (or --allow-stale-pdf)")
    doc = out / "Dokumentation"
    doc.mkdir(parents=True)
    for name in ("documentation.pdf", "documentation.md"):
        (doc / name).write_bytes(git(root, "show", f"HEAD:docs/report/{name}"))
    count = 0
    for path in ls_tree(root, "HEAD", "docs/"):
        if path.startswith(DOC_EXCLUDED[0]) or path == DOC_EXCLUDED[1]:
            continue
        target = doc / path  # docs/... so that the relative links between the documents keep working
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(git(root, "show", f"HEAD:{path}"))
        count += 1
    threat = out / "Threat Modelling"
    threat.mkdir()
    n = 0
    for path in ls_tree(root, "HEAD", "docs/threat-model/"):
        target = threat / Path(path).name
        target.write_bytes(git(root, "show", f"HEAD:{path}"))
        n += 1
    missing = [f for f in THREAT_MODEL_REQUIRED if not (threat / f).exists()]
    if missing:
        raise PackageError(f"Threat Modelling: missing {missing}")
    print(f"Dokumentation: documentation.pdf, documentation.md and {count} files of docs/; Threat Modelling: {n} files")


def zip_entry(name: str, mode: int) -> zipfile.ZipInfo:
    """A ZIP entry that unzip on Linux and macOS restores with `mode`.

    `zipfile` writes create_system 0 (MS-DOS) on Windows, and unzip then ignores the Unix mode: every
    script came out without its executable bit and `make up` stopped with "Permission denied" (found
    in the dry run of #52). So the system is set to Unix explicitly, and the type bits are part of it.
    """
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | (mode & 0o777)) << 16
    return info


def build_repository_zip(root: Path, source: str, target: Path) -> None:
    tar_bytes = git(root, "archive", "--format=tar", "--prefix=doctorholiday/", "HEAD")
    names = set()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf, tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tf:
        for member in tf:
            if member.isdir():
                continue
            data = tf.extractfile(member).read() if member.isfile() else b""
            zf.writestr(zip_entry(member.name, member.mode), data)
            names.add(member.name)
        if source != "HEAD":
            added = 0
            overlay = git(root, "archive", "--format=tar", "--prefix=doctorholiday/", source, "evidence/")
            with tarfile.open(fileobj=io.BytesIO(overlay)) as ev:
                for member in ev:
                    if not member.isfile() or member.name in names:
                        continue
                    zf.writestr(zip_entry(member.name, 0o644), ev.extractfile(member).read())
                    added += 1
            print(f"repository.zip: {added} evidence files added from {source}")
    print(f"repository.zip: {target.stat().st_size // 1024 // 1024} MiB")


def write_checksums(out: Path) -> None:
    lines = []
    for path in sorted(p for p in out.rglob("*") if p.is_file() and p.name != "SHA256SUMS"):
        lines.append(f"{sha256(path.read_bytes())}  {path.relative_to(out).as_posix()}")
    (out / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def make_zip(out: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
        for path in sorted(out.rglob("*")):
            if path.is_file():
                # repository.zip is already compressed
                comp = zipfile.ZIP_STORED if path.suffix == ".zip" else zipfile.ZIP_DEFLATED
                zf.write(path, path.relative_to(out).as_posix(), compress_type=comp)


def build(args) -> int:
    root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True).stdout.strip())
    if not re.match(r"^[A-Za-z0-9._-]+$", args.team):
        raise PackageError(f"invalid team number: {args.team}")
    if git(root, "status", "--porcelain").strip() and not args.allow_dirty:
        raise PackageError("the working tree has changes; the package is built from the committed state (HEAD). Commit or stash them.")
    head = git(root, "rev-parse", "--short=7", "HEAD").decode().strip()
    source = pick_evidence_source(root, args.allow_unsynced_evidence)
    prefix, short_sha = pick_run(root, source, args.run)
    version = git(root, "show", f"{short_sha}:VERSION.txt").decode().strip() if git_ok(root, "cat-file", "-e", f"{short_sha}:VERSION.txt") else (root / "VERSION.txt").read_text().strip()
    print(f"package for team {args.team} from commit {head}, pipeline run {prefix}, version {version}")

    stage = root / "dist" / f"team-{args.team}"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    try:
        for image in IMAGES:
            build_image(root, source, image, prefix, short_sha, version, stage)
        copy_documents(root, stage, args.allow_stale_pdf)
        build_repository_zip(root, source, stage / "repository.zip")
        write_checksums(stage)
        target = root / "dist" / f"team-{args.team}.zip"
        make_zip(stage, target)
    finally:
        if not args.keep_stage:
            shutil.rmtree(stage, ignore_errors=True)
    print(f"wrote {target.relative_to(root)} ({target.stat().st_size // 1024 // 1024} MiB)")
    problems = check_zip(target, root, images=False, secrets=False)
    for problem in problems:
        print(f"FAIL  {problem}")
    if not problems and target.stat().st_size > PART_LIMIT:
        print(f"note: larger than one Moodle upload ({PART_LIMIT // 1000 // 1000} MB); split it with `make package-split TEAM={args.team}`")
    return 1 if problems else 0


# ------------------------------------------------------------------------------------ split

PART_LIMIT = 95 * 1000 * 1000  # Moodle takes at most 100 MB per file; keep a margin
MAX_PARTS = 3  # and at most three files
README_RESERVE = 4096  # room in every part for LIESMICH.txt (about 1.5 KB) and the end of the ZIP directory

SPLIT_README = """\
{name} - Abgabe in {count} Teilen
{line}

Moodle nimmt höchstens 100 MB pro Datei und nur bestimmte Dateitypen an, das Paket
hat {size_mb} MB. Sein Inhalt ist deshalb ordnerweise auf {count} normale ZIP-Dateien
verteilt; jede lässt sich für sich öffnen, nichts muss zusammengefügt werden:

{contents}

Alle Teile in denselben Ordner entpacken ergibt genau die Struktur von {name}:

  macOS / Linux:   mkdir {stem} && for f in {glob}; do unzip -o "$f" -d {stem}; done
  Windows:         jeden Teil mit "Alle extrahieren" in denselben Ordner {stem} entpacken

Prüfen: im Ordner {stem}

  shasum -a 256 -c SHA256SUMS     (macOS / Linux, sha256sum -c geht auch)

prüft jede Datei des Pakets gegen die Prüfsummen, die `make package` beim Bauen
geschrieben hat. Diese Datei (LIESMICH.txt) liegt in jedem Teil und gehört nicht
zum Paket.
Begründung der Aufteilung: Abweichung D-15 in Dokumentation/docs/report/deviations.md.
"""


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def split_group(name: str) -> str:
    """The unit that stays together in one part: Image/<image>, otherwise the top-level entry."""
    parts = name.split("/")
    return "/".join(parts[:2]) if parts[0] == "Image" and len(parts) > 2 else parts[0]


def describe_group(group: str, members: list[zipfile.ZipInfo]) -> str:
    return f"{group}/" if len(members) > 1 or members[0].filename != group else group


def split_zip(path: Path, limit: int = PART_LIMIT, max_parts: int = MAX_PARTS) -> list[Path]:
    """Distributes the content of `path` over the fewest ZIP files <stem>-teil1.zip, -teil2.zip, ...

    Moodle accepts .zip but not .txt or byte pieces like .001, so every part is a normal ZIP that opens
    on its own. A folder of Image/ and every other top-level entry stay whole in one part; extracting
    all parts into one folder gives the structure of the package. Each part carries LIESMICH.txt.
    Every file is read back from the part and compared with the package. Returns the parts.
    """
    if not path.is_file():
        raise PackageError(f"{path} does not exist; run `make package` first")
    stem = path.stem
    for old in [*path.parent.glob(f"{stem}-teil[0-9].zip"), *path.parent.glob(f"{path.name}.[0-9][0-9][0-9]"), path.with_name(f"{stem}-LIESMICH.txt")]:
        old.unlink(missing_ok=True)  # parts of an earlier split, also of the byte split
    size = path.stat().st_size
    if size <= limit:
        print(f"{path.name} has {size / 1e6:.1f} MB, at most {limit / 1e6:.0f} MB: upload it as it is, no split needed")
        return []
    with zipfile.ZipFile(path) as src:
        infos = [i for i in src.infolist() if not i.is_dir()]
        groups: dict[str, list[zipfile.ZipInfo]] = {}
        for info in infos:
            groups.setdefault(split_group(info.filename), []).append(info)

        def weight(members):  # bytes in the part: data plus local header and directory entry
            return sum(i.compress_size + 2 * len(i.filename.encode()) + 100 for i in members)

        room = limit - README_RESERVE
        bins: list[list[str]] = []
        for group in sorted(groups, key=lambda g: (-weight(groups[g]), g)):  # first fit, largest first
            w = weight(groups[group])
            if w > room:
                raise PackageError(f"{group} alone has {w / 1e6:.1f} MB, more than one part of {limit / 1e6:.0f} MB")
            for b in bins:
                if sum(weight(groups[g]) for g in b) + w <= room:
                    b.append(group)
                    break
            else:
                bins.append([group])
        if len(bins) > max_parts:
            raise PackageError(f"{path.name} has {size / 1e6:.1f} MB: more than {max_parts} parts of {limit / 1e6:.0f} MB")

        parts = [path.with_name(f"{stem}-teil{i}.zip") for i in range(1, len(bins) + 1)]
        contents = "\n".join(
            f"  {p.name}: " + ", ".join(describe_group(g, groups[g]) for g in sorted(b)) for p, b in zip(parts, bins)
        )
        title = f"{path.name} - Abgabe in {len(bins)} Teilen"
        readme = SPLIT_README.format(
            name=path.name, stem=stem, count=len(bins), size_mb=f"{size / 1e6:.0f}", line="=" * len(title),
            contents=contents, glob=f"{stem}-teil*.zip",
        ).encode("utf-8")

        expected: dict[str, str] = {}
        for part, b in zip(parts, bins):
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as dst:
                dst.writestr(zip_entry("LIESMICH.txt", 0o644), readme)
                for info in sorted((i for g in b for i in groups[g]), key=lambda i: i.filename):
                    target = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                    target.compress_type = info.compress_type
                    target.create_system = info.create_system
                    target.external_attr = info.external_attr
                    target.file_size = info.file_size
                    h = hashlib.sha256()
                    with src.open(info) as fin, dst.open(target, "w", force_zip64=info.file_size > 0x7FFFFFFF) as fout:
                        for block in iter(lambda: fin.read(1 << 20), b""):
                            h.update(block)
                            fout.write(block)
                    expected[info.filename] = h.hexdigest()

    # Read everything back: every file of the package is in exactly one part, with the same bytes.
    found: dict[str, str] = {}
    for part in parts:
        if part.stat().st_size > limit:
            raise PackageError(f"{part.name} has {part.stat().st_size / 1e6:.1f} MB, more than {limit / 1e6:.0f} MB")
        with zipfile.ZipFile(part) as zf:
            if zf.testzip() is not None:
                raise PackageError(f"{part.name} is damaged")
            for info in zf.infolist():
                if info.filename == "LIESMICH.txt":
                    continue
                if info.filename in found:
                    raise PackageError(f"{info.filename} is in more than one part")
                found[info.filename] = hashlib.sha256(zf.read(info)).hexdigest()
    if found != expected or set(found) != {i.filename for i in infos}:
        raise PackageError("the parts do not hold exactly the files of the package")
    for part, b in zip(parts, bins):
        print(f"wrote {part.name} ({part.stat().st_size / 1e6:.1f} MB): {', '.join(sorted(b))}")
    print(f"the parts hold all {len(found)} files of {path.name}, each byte for byte; upload {' and '.join(p.name for p in parts)}")
    return parts


# ------------------------------------------------------------------------------------ check

def check_zip(path: Path, root: Path, images: bool, secrets: bool) -> list[str]:
    problems: list[str] = []
    if not path.is_file():
        return [f"{path} does not exist"]
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        top = {n.split("/")[0] for n in names}
        if top != TOP_LEVEL:
            problems.append(f"top level is {sorted(top)}, expected {sorted(TOP_LEVEL)}")
        # structure of the images
        image_dirs = {n.split("/")[1] for n in names if n.startswith("Image/") and n.count("/") >= 2}
        if image_dirs != set(IMAGES):
            problems.append(f"Image/ holds {sorted(image_dirs)}, expected {list(IMAGES)}")
        for image in IMAGES:
            for tpl in IMAGE_FILES:
                member = f"Image/{image}/{tpl.format(image=image)}"
                if member not in names:
                    problems.append(f"missing {member}")
            for kind in REPORT_TYPES:
                if not any(n.startswith(f"Image/{image}/reports/{kind}/") for n in names):
                    problems.append(f"missing reports of the kind {kind} for {image}")
            ref_member, digest_member = f"Image/{image}/image-ref.txt", f"Image/{image}/digest.txt"
            if ref_member in names and digest_member in names:
                ref = zf.read(ref_member).decode("utf-8").strip()
                digest = zf.read(digest_member).decode("utf-8").strip()
                m = REF_PATTERN.match(ref)
                if not m or m.group(1) != image or m.group(2) != digest:
                    problems.append(f"{image}: image-ref.txt and digest.txt do not match or are not a reference by digest")
        for required in ("Dokumentation/documentation.pdf", "Dokumentation/documentation.md"):
            if required not in names:
                problems.append(f"missing {required}")
        for f in THREAT_MODEL_REQUIRED:
            if f"Threat Modelling/{f}" not in names:
                problems.append(f"missing Threat Modelling/{f}")
        # forbidden files
        for n in names:
            if FORBIDDEN.search(n):
                problems.append(f"forbidden file in the package: {n}")
        # checksums
        if "SHA256SUMS" in names:
            listed = {}
            for line in zf.read("SHA256SUMS").decode("utf-8").splitlines():
                digest, _, name = line.partition("  ")
                listed[name] = digest
            for n in names:
                if n == "SHA256SUMS":
                    continue
                if n not in listed:
                    problems.append(f"SHA256SUMS does not list {n}")
                elif sha256(zf.read(n)) != listed[n]:
                    problems.append(f"checksum differs: {n}")
            for n in listed:
                if n not in names:
                    problems.append(f"SHA256SUMS lists a file that is not in the package: {n}")
        # the repository
        if "repository.zip" in names:
            with zipfile.ZipFile(io.BytesIO(zf.read("repository.zip"))) as rz:
                rnames = [n.split("/", 1)[1] for n in rz.namelist() if "/" in n]
                for required in REQUIRED_IN_REPOSITORY:
                    if not any(n == required or n.startswith(required) for n in rnames):
                        problems.append(f"repository.zip: missing {required}")
                if any(n.startswith(".git/") for n in rnames):
                    problems.append("repository.zip contains .git/")
                for image in IMAGES:
                    for kind in REPORT_TYPES:
                        if not any(n.startswith(f"evidence/{image}/{kind}/") and not n.endswith("README.md") for n in rnames):
                            problems.append(f"repository.zip: evidence/{image}/{kind}/ holds no report")
                for n in rnames:
                    if FORBIDDEN.search(n):
                        problems.append(f"repository.zip: forbidden file {n}")
                # Scripts must come out of unzip executable on Linux and macOS (the make targets run them).
                for info in rz.infolist():
                    if re.search(r"^doctorholiday/(scripts|infrastructure)/.*\.sh$", info.filename):
                        mode = (info.external_attr >> 16) & 0o777
                        if info.create_system != 3 or not mode & 0o100:
                            problems.append(
                                f"repository.zip: {info.filename} would not be executable after unzip "
                                f"(create_system {info.create_system}, mode {oct(mode)})"
                            )
                pub = rz.read("doctorholiday/infrastructure/signing/cosign.pub") if "doctorholiday/infrastructure/signing/cosign.pub" in rz.namelist() else b""
                for image in IMAGES:
                    member = f"Image/{image}/cosign.pub"
                    if member in names and pub and zf.read(member) != pub:
                        problems.append(f"{member} differs from infrastructure/signing/cosign.pub in the repository")
    if images and not problems:
        problems += check_images(path)
    if secrets and not problems:
        problems += check_secrets(path, root)
    return problems


def check_images(path: Path) -> list[str]:
    problems = []
    with zipfile.ZipFile(path) as zf:
        for image in IMAGES:
            tmp = path.parent / f".load-{image}.tar"
            tmp.write_bytes(zf.read(f"Image/{image}/{image}.tar"))
            try:
                loaded = run(["docker", "load", "--input", str(tmp)])
                text = loaded.stdout.decode("utf-8", "replace")
                m = re.search(r"Loaded image: (\S+)", text)
                if loaded.returncode != 0 or not m:
                    problems.append(f"{image}: docker load failed: {text.strip()[-200:]}")
                    continue
                print(f"{image}: loaded {m.group(1)}")
                ref = zf.read(f"Image/{image}/image-ref.txt").decode("utf-8").strip()
                key = path.parent / f".key-{image}.pub"
                key.write_bytes(zf.read(f"Image/{image}/cosign.pub"))
                try:
                    result = run([*cosign_cmd(), "verify", "--key", str(key), "--insecure-ignore-tlog=true", ref])
                finally:
                    key.unlink(missing_ok=True)
                if result.returncode != 0:
                    problems.append(f"{image}: cosign verify with the package key failed: {result.stderr.decode('utf-8', 'replace')[-300:]}")
                else:
                    print(f"{image}: signature verified with the key of the package")
            finally:
                tmp.unlink(missing_ok=True)
    return problems


def find_bash() -> str:
    """Git Bash on Windows (the `bash` of the PATH may be the WSL launcher), `bash` elsewhere."""
    if sys.platform == "win32":
        for candidate in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"):
            if Path(candidate).exists():
                return candidate
    return "bash"


def check_secrets(path: Path, root: Path) -> list[str]:
    target = root / ".cache" / "package-check"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    try:
        with zipfile.ZipFile(path) as zf:
            for n in zf.namelist():
                if n.endswith("/") or n.endswith(".tar"):
                    continue  # the image archives are layers of binaries, scanned by Trivy in the pipeline
                dest = target / n
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(n))
            repo = target / "repository.zip"
            with zipfile.ZipFile(repo) as rz:
                rz.extractall(target / "repository")
            repo.unlink()
        report = root / "reports" / "evidence-secrets" / "gitleaks.json"
        report.unlink(missing_ok=True)
        result = subprocess.run([find_bash(), "scripts/scan.sh", "evidence", ".cache/package-check"], cwd=root, capture_output=True, text=True)
        out = (result.stdout + result.stderr).strip()
        print(out.splitlines()[-1] if out else "")
        if result.returncode == 0:
            return []
        if not report.exists():
            return [f"the Gitleaks scan could not be run: {out[-300:]}"]
        return ["Gitleaks found secret-like content in the package (reports/evidence-secrets/gitleaks.json)"]
    finally:
        shutil.rmtree(target, ignore_errors=True)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build")
    b.add_argument("--team", required=True)
    b.add_argument("--run", type=int, help="pipeline run number; default: the newest complete run")
    b.add_argument("--allow-unsynced-evidence", action="store_true")
    b.add_argument("--allow-stale-pdf", action="store_true")
    b.add_argument("--allow-dirty", action="store_true")
    b.add_argument("--keep-stage", action="store_true")
    c = sub.add_parser("check")
    c.add_argument("zip")
    c.add_argument("--images", action="store_true")
    c.add_argument("--secrets", action="store_true")
    s = sub.add_parser("split")
    s.add_argument("zip")
    s.add_argument("--limit-mb", type=int, default=PART_LIMIT // 1000 // 1000, help="largest part in MB (10^6 bytes)")
    s.add_argument("--max-parts", type=int, default=MAX_PARTS)
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            return build(args)
        if args.command == "split":
            split_zip(Path(args.zip), args.limit_mb * 1000 * 1000, args.max_parts)
            return 0
        root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True).stdout.strip())
        problems = check_zip(Path(args.zip), root, args.images, args.secrets)
        for problem in problems:
            print(f"FAIL  {problem}")
        print("Package OK." if not problems else f"\n{len(problems)} problem(s) in the package.")
        return 1 if problems else 0
    except PackageError as exc:
        print(f"package: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
