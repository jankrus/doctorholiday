#!/usr/bin/env python3
"""Tests of the structure check of scripts/package.py (issue #51).

    python3 scripts/test_package.py

Builds a minimal, valid package in memory and checks that `check_zip` accepts it and rejects each
kind of damage: a missing file, a changed file, an extra top-level entry, a key or .env file (also
inside repository.zip), a reference that does not match its digest, a repository without evidence.
Also tests `split_zip`: the parts are ZIP files that together hold every file of the package byte for
byte, an image folder stays in one part, the fewest parts are used, a small package stays whole, old
parts are removed, and more than the allowed parts or a folder larger than a part are refused. Does not need Docker, cosign or
the network. Standard library only.
"""

import hashlib
import io
import random
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import package  # noqa: E402

DIGEST = "sha256:" + "a" * 64


def repository_zip(extra=(), without=(), script_system=3, script_mode=0o755):
    names = {
        "frontend/package.json": b"{}", "backend/pyproject.toml": b"", "infrastructure/k8s/backend.yaml": b"",
        ".github/workflows/ci-cd.yml": b"", "VERSION.txt": b"0.1.0\n", "README.md": b"", "Makefile": b"",
        "infrastructure/signing/cosign.pub": b"PUBLIC KEY\n",
    }
    for image in package.IMAGES:
        for kind in package.REPORT_TYPES:
            names[f"evidence/{image}/{kind}/00001-abc-report.json"] = b"{}"
    for n in extra:
        names[n] = b"x"
    for n in without:
        names.pop(n, None)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n, data in names.items():
            zf.writestr(f"doctorholiday/{n}", data)
        # A script with Unix metadata as `git archive` has it, or as zipfile writes it on Windows.
        script = zipfile.ZipInfo("doctorholiday/scripts/smoke-test.sh")
        script.create_system = script_system
        script.external_attr = (0o100000 | script_mode) << 16
        zf.writestr(script, b"#!/usr/bin/env bash\n")
    return buf.getvalue()


def members(repo=None, drop=(), add=None, ref_digest=DIGEST):
    files = {"repository.zip": repo or repository_zip()}
    for image in package.IMAGES:
        base = f"Image/{image}/"
        files[base + f"{image}.tar"] = b"tar"
        files[base + "image-ref.txt"] = f"ghcr.io/jankrus/doctorholiday-{image}@{ref_digest}\n".encode()
        files[base + "digest.txt"] = (DIGEST + "\n").encode()
        files[base + "cosign.pub"] = b"PUBLIC KEY\n"
        files[base + "image.bundle"] = b"{}"
        files[base + "attestation.bundle"] = b"{}"
        files[base + "README.txt"] = b"readme"
        for kind in package.REPORT_TYPES:
            files[base + f"reports/{kind}/00001-abc-report.json"] = b"{}"
    files["Dokumentation/documentation.pdf"] = b"%PDF"
    files["Dokumentation/documentation.md"] = b"# doc"
    for f in package.THREAT_MODEL_REQUIRED:
        files[f"Threat Modelling/{f}"] = b"x"
    for n in drop:
        files.pop(n, None)
    for n, data in (add or {}).items():
        files[n] = data
    return files


def write_zip(path, files, checksums=True, tamper=None):
    sums = [f"{hashlib.sha256(d).hexdigest()}  {n}" for n, d in sorted(files.items())]
    with zipfile.ZipFile(path, "w") as zf:
        for n, d in files.items():
            zf.writestr(n, d if n != tamper else d + b"changed")
        if checksums:
            zf.writestr("SHA256SUMS", "\n".join(sums) + "\n")


class PackageCheckTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def problems(self, files, **kw):
        path = self.dir / "team-1.zip"
        write_zip(path, files, **kw)
        return package.check_zip(path, self.dir, images=False, secrets=False)

    def test_a_complete_package_passes(self):
        self.assertEqual(self.problems(members()), [])

    def test_a_missing_image_file_is_found(self):
        found = self.problems(members(drop=["Image/backend/image.bundle"]))
        self.assertTrue(any("missing Image/backend/image.bundle" in p for p in found), found)

    def test_a_missing_report_kind_is_found(self):
        found = self.problems(members(drop=["Image/frontend/reports/sast/00001-abc-report.json"]))
        self.assertTrue(any("sast" in p and "frontend" in p for p in found), found)

    def test_an_extra_top_level_entry_is_found(self):
        found = self.problems(members(add={"notes.txt": b"x"}))
        self.assertTrue(any("top level" in p for p in found), found)

    def test_a_changed_file_breaks_the_checksum(self):
        found = self.problems(members(), tamper="Dokumentation/documentation.md")
        self.assertTrue(any("checksum differs" in p for p in found), found)

    def test_missing_checksums_are_found(self):
        found = self.problems(members(), checksums=False)
        self.assertTrue(any("SHA256SUMS" in p for p in found), found)

    def test_a_private_key_is_found(self):
        found = self.problems(members(add={"Image/backend/cosign.key": b"secret"}))
        self.assertTrue(any("forbidden" in p for p in found), found)

    def test_an_env_file_inside_the_repository_is_found(self):
        found = self.problems(members(repo=repository_zip(extra=["backend/.env"])))
        self.assertTrue(any("repository.zip: forbidden file" in p for p in found), found)

    def test_a_reference_that_does_not_match_its_digest_is_found(self):
        found = self.problems(members(ref_digest="sha256:" + "b" * 64))
        self.assertTrue(any("do not match" in p for p in found), found)

    def test_a_script_that_loses_its_executable_bit_on_unzip_is_found(self):
        # Built on Windows, zipfile writes create_system 0 and unzip drops the mode (#52).
        found = self.problems(members(repo=repository_zip(script_system=0)))
        self.assertTrue(any("would not be executable" in p for p in found), found)
        found = self.problems(members(repo=repository_zip(script_mode=0o644)))
        self.assertTrue(any("would not be executable" in p for p in found), found)

    def test_a_repository_without_evidence_is_found(self):
        repo = repository_zip(without=["evidence/backend/sca/00001-abc-report.json"])
        found = self.problems(members(repo=repo))
        self.assertTrue(any("evidence/backend/sca/" in p for p in found), found)

    def test_a_different_public_key_is_found(self):
        found = self.problems(members(add={"Image/backend/cosign.pub": b"OTHER KEY\n"}))
        self.assertTrue(any("differs from infrastructure/signing/cosign.pub" in p for p in found), found)


class PackageSplitTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.zip = self.dir / "team-1.zip"

    def make_package(self, backend=4000, frontend=3000, repo=4500):
        """A valid package whose large files are incompressible, so the sizes are known."""
        rnd = random.Random(1)
        files = members(add={
            "Image/backend/backend.tar": rnd.randbytes(backend),
            "Image/frontend/frontend.tar": rnd.randbytes(frontend),
            "repository.zip": rnd.randbytes(repo),
        })
        write_zip(self.zip, files)
        with zipfile.ZipFile(self.zip) as zf:
            return {i.filename: zf.read(i) for i in zf.infolist()}

    def split(self, limit=9000 + package.README_RESERVE, max_parts=3):
        return package.split_zip(self.zip, limit=limit, max_parts=max_parts)

    def test_the_parts_hold_every_file_of_the_package(self):
        original = self.make_package()
        parts = self.split()
        self.assertEqual([p.name for p in parts], ["team-1-teil1.zip", "team-1-teil2.zip", "team-1-teil3.zip"])
        joined = {}
        for part in parts:
            self.assertLessEqual(part.stat().st_size, 9000 + package.README_RESERVE)
            with zipfile.ZipFile(part) as zf:
                readme = zf.read("LIESMICH.txt").decode("utf-8")
                self.assertIn("team-1-teil1.zip", readme)
                self.assertIn("shasum -a 256 -c SHA256SUMS", readme)
                for info in zf.infolist():
                    if info.filename != "LIESMICH.txt":
                        self.assertNotIn(info.filename, joined)
                        joined[info.filename] = zf.read(info)
        self.assertEqual(joined, original)

    def test_an_image_folder_stays_in_one_part(self):
        self.make_package()
        for part in self.split():
            with zipfile.ZipFile(part) as zf:
                images = {n.split("/")[1] for n in zf.namelist() if n.startswith("Image/")}
                for image in images:
                    self.assertIn(f"Image/{image}/{image}.tar", zf.namelist())
                    self.assertIn(f"Image/{image}/README.txt", zf.namelist())

    def test_the_fewest_parts_are_used(self):
        self.make_package(backend=2000, frontend=1000, repo=2500)
        self.assertEqual(len(self.split()), 2)

    def test_a_small_package_is_not_split(self):
        self.make_package(backend=100, frontend=100, repo=100)
        self.assertEqual(self.split(limit=10 ** 6), [])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["team-1.zip"])

    def test_parts_of_an_earlier_split_are_removed(self):
        self.make_package()
        self.split()
        for old in ("team-1.zip.001", "team-1-LIESMICH.txt"):  # left over from the byte split
            (self.dir / old).write_bytes(b"old")
        self.make_package(backend=2000, frontend=1000, repo=2500)
        self.split()
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["team-1-teil1.zip", "team-1-teil2.zip", "team-1.zip"])

    def test_too_many_parts_are_refused(self):
        self.make_package()
        with self.assertRaises(package.PackageError):
            self.split(max_parts=2)

    def test_a_folder_larger_than_a_part_is_refused(self):
        self.make_package(backend=8000)
        with self.assertRaisesRegex(package.PackageError, "Image/backend alone"):
            self.split()


if __name__ == "__main__":
    unittest.main(verbosity=2)
