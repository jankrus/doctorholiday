#!/usr/bin/env bash
# Installs the admission check of the image signatures (issue #45): Kyverno from its pinned,
# checksum-verified release manifest, the NetworkPolicies of its namespace, and the two policies of
# infrastructure/admission/ for the namespace `doctorholiday`.
#
#   scripts/k8s-admission.sh <kube-context>
#
# Idempotent. Run by `make admission`, which `make up IMAGE_SOURCE=registry` (the deploy job) calls
# before the manifests are applied. The policies are filled in here, so each value has one source:
# the public key from infrastructure/signing/cosign.pub, the PostgreSQL image from
# infrastructure/k8s/postgres.yaml.
#
# Private GHCR packages (#196): with GHCR_USER and GHCR_TOKEN set, the secret `ghcr-pull` is created
# in the namespace `kyverno` (Kyverno reads image and signature itself) and the signature policy
# references it. Without them the policy reads anonymously, which works while the packages are public.
set -euo pipefail

context="${1:?usage: $0 <kube-context>}"
cd "$(git rev-parse --show-toplevel)"
# shellcheck source=/dev/null
. infrastructure/kind/versions.env
kubectl=(kubectl --context "$context")

# 1. Kyverno. The release manifest is large (CRDs), so it needs server-side apply. Its images are
# pinned by digest before it is applied (#214).
MANIFEST_FILTER=scripts/pin-kyverno-images.sh \
  scripts/k8s-apply-pinned.sh "$context" "$KYVERNO_URL" "$KYVERNO_SHA256" server-side
"${kubectl[@]}" apply --filename infrastructure/admission/kyverno-networkpolicies.yaml
for deployment in admission-controller background-controller cleanup-controller reports-controller; do
  "${kubectl[@]}" --namespace kyverno rollout status "deployment/kyverno-$deployment" --timeout=300s
done
"${kubectl[@]}" wait --for=condition=Established crd/imagevalidatingpolicies.policies.kyverno.io --timeout=120s

# 2. Credentials for private packages, only when a token is given. The secret lives only in the
# (ephemeral) cluster; the token never appears in a manifest or on the command line.
pull_secret_block=""
if [[ -n "${GHCR_USER:-}" && -n "${GHCR_TOKEN:-}" ]]; then
  scripts/k8s-pull-secret.sh "$context" kyverno
  pull_secret_block=$'  credentials:
    secrets:
      - ghcr-pull'
else
  echo "GHCR_USER/GHCR_TOKEN not set: Kyverno reads the signatures anonymously (public packages only)"
fi

# 3. The policies, with the values filled in.
#
# Kyverno validates every policy through its own webhook. Right after the deployments are rolled out the
# service can still refuse connections for a moment ("failed calling webhook ... connection refused"; the
# deploy of run 246 on main failed there). Applying is idempotent, so it is retried while, and only while,
# that is the answer; any other error (a wrong manifest) stops at once with its message.
# BEGIN apply_policy
apply_policy() { # apply_policy < manifest
  local manifest output attempt
  manifest="$(cat)"
  for attempt in $(seq 1 30); do
    if output="$("${kubectl[@]}" apply --filename - <<< "$manifest" 2>&1)"; then
      printf '%s\n' "$output"
      return 0
    fi
    if [[ "$output" != *"failed calling webhook"* ]]; then
      printf '%s\n' "$output" >&2
      return 1
    fi
    echo "Kyverno's webhook is not reachable yet (attempt $attempt of 30), trying again in 4 s" >&2
    sleep 4
  done
  printf '%s\n' "$output" >&2
  return 1
}
# END apply_policy
postgres_image="$(sed -n 's/^ *image: *\(postgres:[^ ]*@sha256:[0-9a-f]\{64\}\).*/\1/p' infrastructure/k8s/postgres.yaml | head -n 1)"
if [[ -z "$postgres_image" ]]; then
  echo "no PostgreSQL image pinned by digest in infrastructure/k8s/postgres.yaml" >&2
  exit 1
fi
if ! grep -q 'BEGIN PUBLIC KEY' infrastructure/signing/cosign.pub; then
  echo "infrastructure/signing/cosign.pub is not a public key" >&2
  exit 1
fi

sed "s|POSTGRES_IMAGE|$postgres_image|" infrastructure/admission/allowed-images.yaml \
  | apply_policy

# The key goes into a YAML block scalar, indented like the `data:` line expects.
key_block="$(sed 's/^/            /' infrastructure/signing/cosign.pub)"
# Passed through the environment, not `awk -v`: BSD awk (macOS) refuses a newline in a -v value.
KEY_BLOCK="$key_block" PULL_BLOCK="$pull_secret_block" awk '
  /data: PUBLIC_KEY/ { sub(/PUBLIC_KEY/, "|"); print; print ENVIRON["KEY_BLOCK"]; next }
  /# PULL_SECRET/ { if (ENVIRON["PULL_BLOCK"] != "") print ENVIRON["PULL_BLOCK"]; next }
  { print }
' infrastructure/admission/verify-images.yaml | apply_policy

# Kyverno compiles the policy and registers its webhook; until then it does not protect anything.
for _ in $(seq 1 60); do
  ready="$("${kubectl[@]}" get imagevalidatingpolicy doctorholiday-signed-images \
    --output 'jsonpath={.status.conditionStatus.ready}' 2> /dev/null || true)"
  if [[ "$ready" == "true" ]]; then
    echo "admission check active: signed images only in namespace doctorholiday"
    exit 0
  fi
  sleep 2
done
echo "the ImageValidatingPolicy did not become ready" >&2
"${kubectl[@]}" get imagevalidatingpolicy doctorholiday-signed-images --output yaml >&2 || true
exit 1
