#!/usr/bin/env bash
# Proves that the NetworkPolicies are enforced (issue #41, brief §4d). Run by `make verify` against
# a running cluster; every line says PASS or FAIL, the exit code is 1 if any check failed. The
# output is also written to reports/netpol/ (git-ignored), the evidence job copies it later (#44).
#
#   scripts/test-netpol.sh [kube-context] [namespace]
#
# Negative checks (must be BLOCKED):
#   1. a throwaway pod in the namespace cannot reach postgres:5432
#   2. the frontend cannot reach postgres:5432
#   3. the backend cannot reach the internet (example.com:443)
#   4. a pod with the guest-cleanup label cannot reach the backend (backend:8080) or the internet
# Controls: `nc` exists and can connect to a listening port, so "blocked" is not a missing tool.
# Positive checks (must WORK, otherwise a blocked connection above proves nothing):
#   5. the backend reaches postgres:5432
#   6. the backend resolves names (DNS egress is allowed)
#   7. the frontend and the backend answer through the ingress
#   8. a pod with the guest-cleanup label reaches postgres:5432
#   9. one run of the guest-cleanup CronJob (#99) completes and logs its result. The CronJob has no
#      pod between its daily runs, so without this run a wrong label, a broken `command` or a
#      missing Secret or ConfigMap key would only show as a failed Job at 03:00. The finished Job
#      and its pod are kept, so the pod security check of the deploy job sees them as well.
#
# The throwaway pods use the frontend image that is already on the node (it contains busybox
# `nc`), so no image is pulled, and they comply with Pod Security `restricted`.
set -uo pipefail

context="${1:-kind-doctorholiday}"
namespace="${2:-doctorholiday}"
kubectl=(kubectl --context "$context" --namespace "$namespace")
probe=netpol-probe
cleanup_probe=netpol-probe-guest-cleanup
cleanup_job=guest-cleanup-verify
failures=0

reports_dir="reports/netpol"
mkdir -p "$reports_dir"
report="$reports_dir/test-netpol-$(date -u +%Y%m%dT%H%M%SZ).txt"
exec > >(tee "$report") 2>&1

pass() { echo "PASS  $1"; }
fail() {
  echo "FAIL  $1"
  failures=$((failures + 1))
}

cleanup() { "${kubectl[@]}" delete pod "$probe" "$cleanup_probe" --ignore-not-found --wait=false > /dev/null 2>&1; }
trap cleanup EXIT

echo "NetworkPolicy check, context $context, namespace $namespace, $(date -u +%Y-%m-%dT%H:%M:%SZ)"
"${kubectl[@]}" get networkpolicy --no-headers -o custom-columns=NAME:.metadata.name | sed 's/^/policy /'

frontend_image="$("${kubectl[@]}" get deployment frontend -o 'jsonpath={.spec.template.spec.containers[0].image}')"

start_probe() { # <pod name> <label>: a pod that only sleeps, labelled app.kubernetes.io/name=<label>
  "${kubectl[@]}" apply -f - > /dev/null << EOF
apiVersion: v1
kind: Pod
metadata:
  name: $1
  labels:
    app.kubernetes.io/name: $2
spec:
  automountServiceAccountToken: false
  restartPolicy: Never
  # `sleep` as PID 1 ignores SIGTERM; without this the pod lingers 30 s in Terminating.
  terminationGracePeriodSeconds: 1
  securityContext:
    runAsNonRoot: true
    runAsUser: 10001
    runAsGroup: 10001
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: probe
      image: $frontend_image
      imagePullPolicy: IfNotPresent
      command: ["sleep", "300"]
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop: ["ALL"]
EOF
}

# A probe of an earlier run may still be terminating; `apply` would reuse it, and checks from a pod
# that is being torn down are worthless. So wait until it is gone.
cleanup
"${kubectl[@]}" wait --for=delete "pod/$probe" "pod/$cleanup_probe" --timeout=90s > /dev/null 2>&1
start_probe "$probe" "$probe"
# Carries the label of the guest-cleanup CronJob's pods, so the same policies apply to it.
start_probe "$cleanup_probe" guest-cleanup
for pod in "$probe" "$cleanup_probe"; do
  "${kubectl[@]}" wait --for=condition=Ready "pod/$pod" --timeout=120s > /dev/null || {
    fail "the throwaway pod $pod did not become ready"
    exit 1
  }
done

# `nc -z -w 3 host port` exits 0 when the connection is made.
blocked_from_probe() { ! "${kubectl[@]}" exec "$probe" -- nc -z -w 3 "$1" "$2" > /dev/null 2>&1; }
blocked_from_frontend() { ! "${kubectl[@]}" exec deploy/frontend -- nc -z -w 3 "$1" "$2" > /dev/null 2>&1; }
blocked_from_cleanup_probe() { ! "${kubectl[@]}" exec "$cleanup_probe" -- nc -z -w 3 "$1" "$2" > /dev/null 2>&1; }
python_connect() { # host port: exit 0 if a TCP connection can be made from the backend pod
  "${kubectl[@]}" exec deploy/backend -- python -c \
    'import socket, sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 3).close()' "$1" "$2" > /dev/null 2>&1
}

echo
echo "--- controls (a blocked connection only proves something if the tool works)"
"${kubectl[@]}" exec "$probe" -- sh -c 'command -v nc' > /dev/null 2>&1 \
  && pass "nc exists in the throwaway pod" || fail "nc is missing in the throwaway pod"
"${kubectl[@]}" exec deploy/frontend -- nc -z -w 3 127.0.0.1 8080 > /dev/null 2>&1 \
  && pass "nc connects to a listening port (frontend -> 127.0.0.1:8080)" || fail "nc cannot connect to a listening port"

echo
echo "--- must be blocked"
blocked_from_probe postgres 5432 && pass "throwaway pod -> postgres:5432 is blocked" \
  || fail "throwaway pod reached postgres:5432"
blocked_from_frontend postgres 5432 && pass "frontend -> postgres:5432 is blocked" \
  || fail "frontend reached postgres:5432"
python_connect example.com 443 && fail "backend reached example.com:443 (internet)" \
  || pass "backend -> example.com:443 is blocked"
blocked_from_cleanup_probe backend 8080 && pass "guest-cleanup pod -> backend:8080 is blocked" \
  || fail "guest-cleanup pod reached backend:8080"
blocked_from_cleanup_probe example.com 443 && pass "guest-cleanup pod -> example.com:443 is blocked" \
  || fail "guest-cleanup pod reached example.com:443 (internet)"

echo
echo "--- must work"
python_connect postgres 5432 && pass "backend -> postgres:5432 works" \
  || fail "backend cannot reach postgres:5432"
"${kubectl[@]}" exec deploy/backend -- python -c \
  'import socket; socket.getaddrinfo("postgres", 5432)' > /dev/null 2>&1 \
  && pass "backend resolves names through kube-dns" || fail "backend cannot resolve names"
status="$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' --max-time 10 https://doctorholiday.localhost/ || true)"
[[ "$status" == "200" ]] && pass "https://doctorholiday.localhost/ answers 200 through the ingress" \
  || fail "https://doctorholiday.localhost/ answered '$status'"
# No session: the backend answers 401 UNAUTHENTICATED, so the request reached it through the ingress.
status="$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' --max-time 10 https://doctorholiday.localhost/api/v1/auth/me || true)"
[[ "$status" == "401" ]] && pass "https://doctorholiday.localhost/api/v1/auth/me reaches the backend (401 without a session)" \
  || fail "https://doctorholiday.localhost/api/v1/auth/me answered '$status' instead of 401"
blocked_from_cleanup_probe postgres 5432 && fail "guest-cleanup pod cannot reach postgres:5432" \
  || pass "guest-cleanup pod -> postgres:5432 works"

# One real run of the CronJob: its command, its environment (Secret and ConfigMap keys) and its
# connection to the database through the two guest-cleanup policies. A Job left by an earlier run of
# this script is replaced; the new one stays, so the pod security check of the deploy job sees it.
"${kubectl[@]}" delete job "$cleanup_job" --ignore-not-found --wait=true > /dev/null 2>&1
if "${kubectl[@]}" create job --from=cronjob/guest-cleanup "$cleanup_job" > /dev/null \
  && "${kubectl[@]}" wait --for=condition=complete "job/$cleanup_job" --timeout=180s > /dev/null; then
  # One JSON line with the number of erased appointments; the job never logs guest data.
  log="$("${kubectl[@]}" logs "job/$cleanup_job" 2>&1)"
  if grep -q 'guest data cleanup finished' <<< "$log" && grep -q '"erasedAppointments"' <<< "$log"; then
    pass "a run of cronjob/guest-cleanup completes and logs its result"
    echo "      $log"
  else
    fail "cronjob/guest-cleanup completed without its result line: $log"
  fi
else
  fail "a run of cronjob/guest-cleanup did not complete"
  "${kubectl[@]}" describe "job/$cleanup_job" 2>&1 | tail -n 15
  # The error is a single JSON line with the traceback; its end names the cause.
  echo "last log line (end): $("${kubectl[@]}" logs "job/$cleanup_job" --tail=1 2>&1 | tail -c 300)"
fi

echo
if ((failures > 0)); then
  echo "$failures check(s) failed. Report: $report"
  exit 1
fi
echo "All checks passed. Report: $report"
