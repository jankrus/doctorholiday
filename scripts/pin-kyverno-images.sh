#!/usr/bin/env bash
# Pins the images of the Kyverno release manifest by digest (issue #214): reads the manifest on
# stdin, writes it to stdout with every `reg.kyverno.io/kyverno/<name>:<tag>` replaced by
# `reg.kyverno.io/kyverno/<name>:<tag>@sha256:<digest>`.
#
#   scripts/pin-kyverno-images.sh < install.yaml > pinned.yaml
#
# The digests come from infrastructure/kind/versions.env, one variable per image:
# KYVERNO_DIGEST_<NAME> with the name in upper case and `-` as `_` (kyverno, kyvernopre,
# background-controller, cleanup-controller, reports-controller). Each is the digest of the
# multi-arch image index of that release tag.
#
# Fails (exit 1, nothing written) if an image of the manifest has no pinned digest or the tag is not
# KYVERNO_VERSION, so a new release cannot slip an image through by tag. Used by
# scripts/k8s-admission.sh as the filter of scripts/k8s-apply-pinned.sh, after the checksum of the
# downloaded manifest was verified. Runs with bash 3.2 (macOS /bin/bash), like the other cluster
# scripts.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
# shellcheck source=/dev/null
. infrastructure/kind/versions.env

input="$(cat)"
missing=0
expressions=()
# Every `image:` line with a value; the CRDs also have `image:` keys without one (schemas).
# A read loop, not `mapfile`: that needs bash 4, and macOS ships bash 3.2 as /bin/bash.
images=()
while IFS= read -r line; do
  images+=("$line")
done < <(sed -n 's/^ *image: *"\{0,1\}\([^" ]\{1,\}\)"\{0,1\} *$/\1/p' <<< "$input" | sort -u)
if [[ "${#images[@]}" -eq 0 ]]; then
  echo "no images found in the Kyverno manifest" >&2
  exit 1
fi

for image in "${images[@]}"; do
  # Already by digest (if a future release pins its images itself): nothing to do.
  [[ "$image" == *@sha256:* ]] && continue
  if [[ "$image" != reg.kyverno.io/kyverno/*:"$KYVERNO_VERSION" ]]; then
    echo "unexpected image in the Kyverno manifest: $image (expected reg.kyverno.io/kyverno/<name>:$KYVERNO_VERSION)" >&2
    missing=1
    continue
  fi
  name="${image#reg.kyverno.io/kyverno/}"
  name="${name%%:*}"
  variable="KYVERNO_DIGEST_$(tr '[:lower:]-' '[:upper:]_' <<< "$name")"
  digest="${!variable:-}"
  if [[ ! "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo "no digest pinned for $image: set $variable in infrastructure/kind/versions.env" >&2
    missing=1
    continue
  fi
  # The image as a whole value (quoted or not), so a second run does not pin twice.
  pattern="${image//./\\.}"
  expressions+=(-e "s|\\(image: *\"\\{0,1\\}\\)$pattern\\(\"\\{0,1\\} *\\)\$|\\1$image@$digest\\2|")
done

if [[ "$missing" -ne 0 ]]; then
  exit 1
fi
if [[ "${#expressions[@]}" -eq 0 ]]; then
  printf '%s\n' "$input"
else
  sed "${expressions[@]}" <<< "$input"
fi
