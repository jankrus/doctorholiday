#!/usr/bin/env bash
# SBOM and security scans of the source trees (issues #32 and #33; SR-06, SR-03, SR-05).
#
#   scripts/scan.sh sbom      CycloneDX SBOM per component (Syft), validated
#   scripts/scan.sh sast      static analysis (Semgrep), JSON + SARIF per component
#   scripts/scan.sh sca       known vulnerabilities in the lockfiles (Trivy fs), JSON + SARIF
#   scripts/scan.sh secrets   secrets in the git history of every ref except the `evidence` branch
#                             (Gitleaks), JSON + SARIF
#   scripts/scan.sh evidence <dir>
#                             secrets in the files of an evidence directory (Gitleaks `dir`); the
#                             evidence job runs it before it publishes, exit code 1 on any finding
#   scripts/scan.sh image <frontend|backend>
#                             known vulnerabilities in a pushed image (Trivy image, by digest from
#                             reports/images/<c>/image-ref.txt), JSON + SARIF in reports/gate/ (#36);
#                             a private registry login comes from TRIVY_USERNAME / TRIVY_PASSWORD
#
# The pipeline calls exactly this script, so every report can be reproduced on a laptop with
# Docker. All tools run as pinned container images (AGENTS.md rule 7). The scans report findings
# and exit 0: the quality gate (#36) decides what blocks. Reports go to `reports/<kind>/` (git-
# ignored); the evidence job (#44) copies them to `evidence/<image>/`.
#
# Environment: VERSION and SHORT_SHA name the SBOM files (default: VERSION.txt, HEAD);
# REPORTS_DIR overrides `reports`. In GitHub Actions the script also writes `findings=<n>` (or
# `components=<n>`) to $GITHUB_OUTPUT and a table to $GITHUB_STEP_SUMMARY.
#
# The SBOM of the built images is made by the `sbom` job; `trivy image` runs in the quality gate (#36).
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
export MSYS_NO_PATHCONV=1 # Git Bash on Windows must not rewrite the container paths

# ---- Pinned tool images (tag for humans, digest for Docker); Dependabot updates them (#46) ----
SYFT_IMAGE="anchore/syft:v1.57.1@sha256:03215d0e98b661d0ecbc8575dbc14d65be1743b5de5df6410aecb7e80f95b060"
CYCLONEDX_IMAGE="cyclonedx/cyclonedx-cli:0.33.1@sha256:252c2e26f468c25fea1e63ecde1bc3198ad6e9dbb57f5ed3236bddcb2281b3a7"
SEMGREP_IMAGE="semgrep/semgrep:1.185.0@sha256:67518c174185a2043fdbed16c70631b79209499b3671178e7194379b48295a0d"
TRIVY_IMAGE="aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb"
GITLEAKS_IMAGE="ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"

COMPONENTS=(frontend backend)
VERSION="${VERSION:-$(tr -d '[:space:]' < VERSION.txt)}"
SHORT_SHA="${SHORT_SHA:-$(git rev-parse --short=7 HEAD)}"
REPORTS="${REPORTS_DIR:-reports}"

if command -v python3 > /dev/null 2>&1 && python3 -c 'pass' > /dev/null 2>&1; then
  PYTHON=python3
else
  PYTHON=python
fi

if command -v cygpath > /dev/null 2>&1; then
  MOUNT="$(cygpath -m "$PWD")" # Git Bash: C:/path
else
  MOUNT="$PWD"
fi

# On Linux the tools run as the calling user, so the reports are not owned by root.
# Used as ${user_args[@]+"${user_args[@]}"}: under set -u, bash 3.2 (macOS) fails on an empty array.
user_args=()
if [[ "$(uname -s)" == "Linux" ]]; then
  user_args=(--user "$(id -u):$(id -g)")
fi

# docker_run <image> <args...>: repository mounted at /src, nothing else; HOME on a tmpfs.
docker_run() {
  local image="$1"
  shift
  docker run --rm ${user_args[@]+"${user_args[@]}"} -e HOME=/tmp --tmpfs /tmp:exec \
    -v "$MOUNT:/src" -w /src "$image" "$@"
}

stats() { "$PYTHON" scripts/report_stats.py "$@"; }

output() { # key value: step output and summary line
  echo "$1=$2"
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then echo "$1=$2" >> "$GITHUB_OUTPUT"; fi
}

summary() {
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then echo "$1" >> "$GITHUB_STEP_SUMMARY"; fi
}

sbom() {
  mkdir -p "$REPORTS/sbom"
  local total=0 component file count
  summary "| Component | SBOM | Components |"
  summary "| --- | --- | --- |"
  for component in "${COMPONENTS[@]}"; do
    file="$REPORTS/sbom/sbom-$component-$VERSION-$SHORT_SHA.cdx.json"
    docker_run "$SYFT_IMAGE" scan "dir:/src/$component" \
      --source-name "doctorholiday-$component" --source-version "$VERSION" \
      --exclude "**/node_modules/**" --exclude "**/.venv/**" \
      -o "cyclonedx-json=/src/$file" -q
    # Schema validation by the CycloneDX CLI, then a plausibility check of our own.
    docker_run "$CYCLONEDX_IMAGE" validate --input-file "/src/$file" --input-format json \
      --fail-on-errors > /dev/null
    count="$(stats sbom "$file")"
    total=$((total + count))
    echo "$file: $count components"
    summary "| $component | \`$(basename "$file")\` | $count |"
  done
  output components "$total"
}

sast() {
  mkdir -p "$REPORTS/sast"
  local component total=0 errors=0 count error_count
  summary "| Component | Findings (all) | Severity ERROR |"
  summary "| --- | --- | --- |"
  for component in "${COMPONENTS[@]}"; do
    local packs=(--config p/default --config p/owasp-top-ten --config p/secrets)
    case "$component" in
      # The Python 3.7 compatibility rule flags `importlib.resources`; the backend runs on 3.12 only.
      # Listed in docs/report/deviations.md.
      backend)
        packs+=(--config p/python --config .semgrep/
          --exclude-rule python.lang.compatibility.python37.python37-compatibility-importlib2)
        ;;
      frontend) packs+=(--config p/typescript --config p/react) ;;
    esac
    # No --error: findings are reported, the gate (#36) decides. Rule packs come from the Semgrep
    # registry (public packs, no account); metrics and the version check are off.
    docker_run "$SEMGREP_IMAGE" semgrep scan --metrics off --disable-version-check --quiet \
      "${packs[@]}" \
      --json-output "$REPORTS/sast/semgrep-$component.json" \
      --sarif-output "$REPORTS/sast/semgrep-$component.sarif" \
      "$component"
    count="$(stats semgrep "$REPORTS/sast/semgrep-$component.json")"
    error_count="$(stats semgrep-error "$REPORTS/sast/semgrep-$component.json")"
    total=$((total + count))
    errors=$((errors + error_count))
    echo "semgrep $component: $count findings, $error_count of severity ERROR"
    summary "| $component | $count | $error_count |"
  done
  # `findings` is what the quality gate counts: Semgrep has no CVSS score, so severity ERROR
  # stands for HIGH or CRITICAL (#36). The total is kept for the report.
  output findings "$errors"
  output findings_all "$total"
}

sca() {
  mkdir -p "$REPORTS/sca"
  local component total=0 count all
  summary "| Component | Vulnerabilities (all) | HIGH or CRITICAL |"
  summary "| --- | --- | --- |"
  for component in "${COMPONENTS[@]}"; do
    # Full report with every severity; the gate counts HIGH and CRITICAL only (brief §3e).
    # --include-dev-deps: Trivy skips the dev dependencies of package-lock.json and the dev group
    # of uv.lock by default. They run in the pipeline and in the frontend build stage (vite, the
    # test tools) and can change what is built, so they are scanned and gated too (#161).
    docker_run "$TRIVY_IMAGE" fs --scanners vuln --no-progress --skip-version-check \
      --include-dev-deps --ignorefile .trivyignore --exit-code 0 \
      --format json --output "$REPORTS/sca/trivy-fs-$component.json" "$component"
    docker_run "$TRIVY_IMAGE" convert --format sarif \
      --output "$REPORTS/sca/trivy-fs-$component.sarif" "$REPORTS/sca/trivy-fs-$component.json"
    all="$(stats trivy-all "$REPORTS/sca/trivy-fs-$component.json")"
    count="$(stats trivy "$REPORTS/sca/trivy-fs-$component.json")"
    total=$((total + count))
    echo "trivy fs $component: $all vulnerabilities, $count HIGH or CRITICAL"
    summary "| $component | $all | $count |"
  done
  output findings "$total"
}

# Every ref of the full history (the pipeline checks out with fetch-depth 0) except the `evidence`
# branch. That branch holds only the reports of our own scanners and grows with every run (204 MB
# after two weeks); scanning it again in every run took 6 to 7 minutes per pass and ran into the
# time limit of the job. Its files are scanned once, before they are published (`evidence` below),
# and again when `make evidence-sync` brings them into `main` (`gitleaks dir` over `evidence/`).
# The same files are in the history of `main` (and of the branch of the sync pull request) once they
# are copied there, so the path `evidence` is left out of the history scan as well (`-- . :(exclude)evidence`):
# without it every run read about 556 MiB of reports again, twice (JSON and SARIF), and the job ran into its
# time limit (main run 320, #240, #241). `--exclude` must come before `--all`, the pathspec after `--`.
GITLEAKS_HISTORY="--exclude=refs/remotes/*/evidence --exclude=refs/heads/evidence --all -- . :(exclude)evidence"

secrets() {
  mkdir -p "$REPORTS/secrets"
  # Secret values are redacted in the report, so the evidence never contains them.
  docker_run "$GITLEAKS_IMAGE" git --no-banner --redact --exit-code 0 \
    --config /src/.gitleaks.toml --log-opts="$GITLEAKS_HISTORY" \
    --report-format json --report-path "/src/$REPORTS/secrets/gitleaks.json" /src
  docker_run "$GITLEAKS_IMAGE" git --no-banner --redact --exit-code 0 \
    --config /src/.gitleaks.toml --log-opts="$GITLEAKS_HISTORY" \
    --report-format sarif --report-path "/src/$REPORTS/secrets/gitleaks.sarif" /src
  local count
  count="$(stats gitleaks "$REPORTS/secrets/gitleaks.json")"
  echo "gitleaks: $count findings"
  summary "| Gitleaks findings | $count |"
  summary "| --- | --- |"
  output findings "$count"
}

# evidence <dir>: the files about to be published to the evidence branch (the directory must be
# inside the repository checkout). Exit code 1 if Gitleaks reports anything, so nothing is
# published that holds a secret.
evidence() {
  local dir="${1:-}" count
  [[ -n "$dir" && -d "$dir" ]] || { echo "usage: $0 evidence <directory>" >&2; exit 2; }
  mkdir -p "$REPORTS/evidence-secrets"
  docker_run "$GITLEAKS_IMAGE" dir --no-banner --redact --exit-code 0 \
    --config /src/.gitleaks.toml \
    --report-format json --report-path "/src/$REPORTS/evidence-secrets/gitleaks.json" "/src/$dir"
  count="$(stats gitleaks "$REPORTS/evidence-secrets/gitleaks.json")"
  echo "gitleaks (evidence files of $dir): $count findings"
  summary "| Gitleaks findings in the evidence files | $count |"
  summary "| --- | --- |"
  if [[ "$count" != "0" ]]; then
    echo "secret-like content in the evidence files, nothing is published; see $REPORTS/evidence-secrets/gitleaks.json" >&2
    exit 1
  fi
}

image() {
  local component="${1:-}" ref_file ref count all
  case "$component" in
    frontend | backend) ;;
    *)
      echo "usage: $0 image frontend|backend" >&2
      exit 2
      ;;
  esac
  ref_file="$REPORTS/images/$component/image-ref.txt"
  [[ -s "$ref_file" ]] || { echo "missing $ref_file" >&2; exit 1; }
  ref="$(tr -d '[:space:]' < "$ref_file")"
  [[ "$ref" =~ @sha256:[0-9a-f]{64}$ ]] || { echo "not a reference by digest: $ref" >&2; exit 1; }
  mkdir -p "$REPORTS/gate"
  # The registry login (if any) is passed by name only, never on a command line.
  docker run --rm ${user_args[@]+"${user_args[@]}"} -e HOME=/tmp --tmpfs /tmp:exec -e TRIVY_USERNAME -e TRIVY_PASSWORD     -v "$MOUNT:/src" -w /src "$TRIVY_IMAGE" image --image-src remote --scanners vuln     --no-progress --skip-version-check --ignorefile .trivyignore --exit-code 0     --format json --output "$REPORTS/gate/trivy-image-$component.json" "$ref"
  docker_run "$TRIVY_IMAGE" convert --format sarif     --output "$REPORTS/gate/trivy-image-$component.sarif" "$REPORTS/gate/trivy-image-$component.json"
  all="$(stats trivy-all "$REPORTS/gate/trivy-image-$component.json")"
  count="$(stats trivy "$REPORTS/gate/trivy-image-$component.json")"
  echo "trivy image $component: $all vulnerabilities, $count HIGH or CRITICAL"
  summary "| $component (image) | $all | $count |"
}

case "${1:-}" in
  sbom | sast | sca | secrets) "$1" ;;
  evidence) evidence "${2:-}" ;;
  image) image "${2:-}" ;;
  *)
    echo "usage: $0 sbom|sast|sca|secrets|evidence <dir>|image <frontend|backend>" >&2
    exit 2
    ;;
esac
