#!/usr/bin/env bash
# Loads the signed images of the submission package into Docker (issue #186), checked against the
# files next to them, and tags them like the images of `make images`, so the committed manifests
# and the rest of `make up` work unchanged. Used by `make up IMAGE_SOURCE=archive ARCHIVE_DIR=...`.
#
#   scripts/k8s-load-package-images.sh <unzipped package>/Image <backend ref> <frontend ref>
#
# For each of backend and frontend, <dir>/<component>/ must hold
#   <component>.tar   the image archive           digest.txt     the image id of the pipeline's image
#   image-ref.txt     ghcr.io/jankrus/doctorholiday-<component>@sha256:...
# and, when SHA256SUMS lies next to the Image folder (as in the package), the archive must match it.
#
# What is checked: the archive against SHA256SUMS, the image reference (this project's image, by
# digest) against digest.txt, and the id of the loaded image against digest.txt. What is NOT checked:
# the signature. A loaded image has no registry digest, and `cosign verify` needs GHCR (see
# docs/report/submission.md, "Limits"): verify the signature with the key and bundle of the package
# while you are online, or use IMAGE_SOURCE=registry, which verifies it before it deploys.
#
# Needs only bash, docker and sha256sum or shasum; no git, no Python, no network.
set -euo pipefail

dir="${1:-}"
backend_ref="${2:-}"
frontend_ref="${3:-}"
if [[ -z "$dir" || -z "$backend_ref" || -z "$frontend_ref" ]]; then
  echo "usage: $0 <unzipped package>/Image <backend ref> <frontend ref>" >&2
  exit 2
fi
if [[ ! -d "$dir" ]]; then
  echo "ARCHIVE_DIR is not a directory: $dir (it must be the Image folder of the unzipped package)" >&2
  exit 1
fi

sha256_of() {
  if command -v sha256sum > /dev/null 2>&1; then
    sha256sum "$1" | cut -d' ' -f1
  else
    shasum -a 256 "$1" | cut -d' ' -f1
  fi
}

sums="$dir/../SHA256SUMS"
if [[ ! -f "$sums" ]]; then
  echo "note: $sums not found, the archives are not checked against it" >&2
fi

for component in backend frontend; do
  tar="$dir/$component/$component.tar"
  digest_file="$dir/$component/digest.txt"
  ref_file="$dir/$component/image-ref.txt"
  for f in "$tar" "$digest_file" "$ref_file"; do
    [[ -s "$f" ]] || {
      echo "missing or empty: $f" >&2
      exit 1
    }
  done

  # The archive is the one the package lists.
  if [[ -f "$sums" ]]; then
    listed="$(grep -E "  Image/$component/$component\.tar\$" "$sums" | cut -d' ' -f1 || true)"
    [[ -n "$listed" ]] || {
      echo "SHA256SUMS does not list Image/$component/$component.tar" >&2
      exit 1
    }
    [[ "$(sha256_of "$tar")" == "$listed" ]] || {
      echo "checksum differs: $tar (it is not the file of the package)" >&2
      exit 1
    }
  fi

  # The reference names this project's image by digest, and that digest is the one in digest.txt.
  digest="$(tr -d '[:space:]' < "$digest_file")"
  ref="$(tr -d '[:space:]' < "$ref_file")"
  expected="ghcr.io/jankrus/doctorholiday-$component"
  if [[ ! "$digest" =~ ^sha256:[0-9a-f]{64}$ || "$ref" != "$expected@$digest" ]]; then
    echo "image-ref.txt and digest.txt of $component do not match: $ref / $digest" >&2
    exit 1
  fi

  # Load it; the archive must carry this project's image under a tag, nothing else.
  loaded="$(docker load --input "$tar" | sed -n 's/^Loaded image: //p')"
  if [[ "$(printf '%s\n' "$loaded" | grep -c .)" != "1" || "$loaded" != "$expected":* ]]; then
    echo "$tar must hold exactly one image of $expected, it loaded: ${loaded:-nothing}" >&2
    exit 1
  fi
  id="$(docker image inspect --format '{{.Id}}' "$loaded")"
  [[ "$id" == "$digest" ]] || {
    echo "the loaded image $loaded has the id $id, digest.txt says $digest" >&2
    exit 1
  }
  echo "$component: $loaded has the id of digest.txt ($digest)"

  if [[ "$component" == "backend" ]]; then target="$backend_ref"; else target="$frontend_ref"; fi
  docker tag "$loaded" "$target"
  echo "$component: tagged $target"
done
