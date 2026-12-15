#!/usr/bin/env bash
# Proves the admission check of the image signatures (issue #45): the cluster refuses images that
# are not signed with our key, and still admits the signed ones.
#
#   scripts/test-admission.sh <kube-context> <namespace>
#
# Every case is a server-side dry run of a pod that satisfies Pod Security `restricted`, so the
# only reason for a refusal is the admission check, and nothing is created or pulled:
#   1. signed:   the image the frontend Deployment runs (by digest)        -> admitted
#   2. unsigned: the same image by the digest of its linux/amd64 manifest  -> refused by Kyverno
#                (identical layers, but only the image index was signed)
#   3. foreign:  an nginx image that is not one of ours                     -> refused by the
#                ValidatingAdmissionPolicy (allowed-images.yaml)
# Output: reports/deploy/admission.txt (the refusal messages are the evidence). Exit code 1 if a
# case does not behave as expected. Needs python3 and network access to ghcr.io for case 2:
# with GHCR_USER and GHCR_TOKEN set (private packages, #196) the token request is authenticated,
# otherwise anonymous. The token is never printed.
set -euo pipefail

context="${1:?usage: $0 <kube-context> <namespace>}"
namespace="${2:?usage: $0 <kube-context> <namespace>}"
cd "$(git rev-parse --show-toplevel)"
kubectl=(kubectl --context "$context" --namespace "$namespace")
out="reports/deploy"
mkdir -p "$out"
report="$out/admission.txt"
: > "$report"

signed="$("${kubectl[@]}" get deployment frontend -o 'jsonpath={.spec.template.spec.containers[0].image}')"
if [[ "$signed" != ghcr.io/jankrus/doctorholiday-frontend@sha256:* ]]; then
  echo "the frontend does not run a signed image by digest ($signed); deploy with IMAGE_SOURCE=registry" >&2
  exit 1
fi

# The linux/amd64 manifest inside the signed image index, read from the registry: anonymously, or
# with GHCR_USER/GHCR_TOKEN for private packages (#196). The credentials go to curl as a config on
# stdin, so they show up neither in the process list nor in the output.
repository="${signed%@*}"
repository="${repository#ghcr.io/}"
token_url="https://ghcr.io/token?scope=repository:${repository}:pull"
if [[ -n "${GHCR_USER:-}" && -n "${GHCR_TOKEN:-}" ]]; then
  token_response="$(printf 'user = "%s:%s"\n' "$GHCR_USER" "$GHCR_TOKEN" \
    | curl --fail --silent --show-error --proto '=https' --config - "$token_url")"
else
  token_response="$(curl --fail --silent --show-error --proto '=https' "$token_url")"
fi
token="$(sed -n 's/.*"token":"\([^"]*\)".*/\1/p' <<< "$token_response")"
platform_digest="$(curl --fail --silent --show-error --proto '=https' \
  --header "Authorization: Bearer $token" \
  --header 'Accept: application/vnd.oci.image.index.v1+json' \
  "https://ghcr.io/v2/${repository}/manifests/${signed#*@}" \
  | python3 -c '
import json, sys
index = json.load(sys.stdin)
for manifest in index.get("manifests", []):
    platform = manifest.get("platform", {})
    if platform.get("os") == "linux" and platform.get("architecture") == "amd64":
        print(manifest["digest"])
        break
' || true)"
if [[ -z "$platform_digest" ]]; then
  echo "could not find the linux/amd64 manifest of $signed" >&2
  exit 1
fi
unsigned="ghcr.io/${repository}@${platform_digest}"
foreign="nginxinc/nginx-unprivileged:alpine"

dry_run() {
  "${kubectl[@]}" apply --dry-run=server --filename - 2>&1 << YAML
apiVersion: v1
kind: Pod
metadata:
  name: admission-test
spec:
  automountServiceAccountToken: false
  securityContext:
    runAsNonRoot: true
    runAsUser: 10001
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: test
      image: $1
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop: ["ALL"]
YAML
}

failed=0
check() {
  local name="$1" image="$2" expect="$3" pattern="$4" result outcome
  result="$(dry_run "$image" || true)"
  if grep -q "$pattern" <<< "$result"; then outcome="ok"; else outcome="UNEXPECTED"; failed=1; fi
  {
    echo "## $name: expected $expect ($outcome)"
    echo "image: $image"
    echo "$result"
    echo
  } | tee -a "$report"
}

check "signed image" "$signed" "admitted" "created (server dry run)"
check "same image, unsigned digest" "$unsigned" "refused" "is not signed with the Doctor Holiday cosign key"
check "foreign image" "$foreign" "refused" "image not allowed in namespace doctorholiday"

if [[ "$failed" -ne 0 ]]; then
  echo "admission check: at least one case did not behave as expected (see $report)" >&2
  exit 1
fi
echo "admission check: unsigned and foreign images are refused, the signed image is admitted"
