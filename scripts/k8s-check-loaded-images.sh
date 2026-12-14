#!/usr/bin/env bash
# Checks that the kind node holds the same images as Docker (issue #186): after `kind load` the
# layers of each image in the node (containerd) must be the layers of the image in Docker, so the
# cluster runs the signed image that was loaded and nothing else.
#
#   scripts/k8s-check-loaded-images.sh <cluster name> <image ref>...
#
# The pod's `imageID` cannot be used for this: containerd records its own digest when it imports an
# archive, which differs from the digest of the registry image (and from digest.txt). The layer ids
# (diff ids) do not change on import, and they identify the content.
#
# Needs only bash and docker (and the node container of kind); no git, no Python, no network.
set -euo pipefail

cluster="${1:-}"
shift || true
if [[ -z "$cluster" || $# -eq 0 ]]; then
  echo "usage: $0 <cluster name> <image ref>..." >&2
  exit 2
fi
node="$cluster-control-plane"
if ! docker inspect "$node" > /dev/null 2>&1; then
  echo "the kind node $node does not exist" >&2
  exit 1
fi

for ref in "$@"; do
  want="$(docker image inspect --format '{{json .RootFS.Layers}}' "$ref" | tr -d '[:space:]')"
  have="$(docker exec "$node" crictl inspecti --output go-template --template '{{json .info.imageSpec.rootfs.diff_ids}}' "$ref" 2> /dev/null | tr -d '[:space:]')" || have=""
  if [[ -z "$have" || "$have" == "null" ]]; then
    echo "$ref is not in the kind node $node" >&2
    exit 1
  fi
  if [[ "$have" != "$want" ]]; then
    echo "$ref in the kind node has other layers than the image in Docker" >&2
    exit 1
  fi
  echo "$ref: the node holds the same layers ($(printf '%s' "$want" | grep -o 'sha256' | wc -l | tr -d ' '))"
done
