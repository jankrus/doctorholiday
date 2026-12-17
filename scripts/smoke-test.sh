#!/usr/bin/env bash
# Smoke test of the deployed application through the ingress (issue #43). Every line says PASS or
# FAIL; the exit code is 1 if any check failed. The output is also written to
# reports/smoke/ (git-ignored), the `deploy` job uploads it as evidence.
#
#   scripts/smoke-test.sh [base-url]        default: https://doctorholiday.localhost
#
# What is checked (only HTTP, the same way a browser reaches the app):
#   1. the frontend answers on /, its Content-Security-Policy carries a new nonce per request that is also in
#      the entry document, and an API call without a session is refused (401)
#   2. a cross-site write is refused by the CSRF check (403) and the API answers over HTTPS with HSTS
#   3. a first account registers and logs in; on a fresh cluster (EXPECT_FIRST_ADMIN=1, set by the
#      pipeline) it must have become ADMIN (#15). An admin must enrol MFA first (#21): the test
#      checks that it is refused anything else before, enrols with a TOTP code and then reads the role
#   4. a doctor to book with (#180): if the first account is the admin, it invites a doctor, the
#      invitation is accepted, the doctor enrols MFA and sets working hours (Monday to Friday,
#      08:00 to 17:00). Otherwise someone else is the admin (for example `make demo` ran first) and
#      the test books with any doctor who has a free time in the next 14 days; without one it fails
#   5. a second account registers and logs in as PATIENT and can read doctors and its own appointments
#   6. the patient books the first free time (201), finds it among its appointments, and booking the
#      same time again is refused (409 TIME_ALREADY_BOOKED); a doctor created in step 4 sees it
#   7. the patient cannot reach admin data, and logout ends the session
#
# The booking stays in the calendar of the doctor. Environment: EXPECT_FIRST_ADMIN=1 asserts the
# ADMIN role of the first account; CURL_OPTS adds curl options. The self-signed certificate of the
# cluster is accepted (-k) on purpose.
set -uo pipefail

# shellcheck source=scripts/lib/api.sh
source "$(dirname "$0")/lib/api.sh"

reports_dir="reports/smoke"
mkdir -p "$reports_dir"
report="$reports_dir/smoke-test-$(date -u +%Y%m%dT%H%M%SZ).txt"
exec > >(tee "$report") 2>&1

# Every request goes to this machine (the ingress of the kind cluster), whatever the host name.
api_init "${1:-https://doctorholiday.localhost}" 127.0.0.1

failures=0
pass() { echo "PASS  $1"; }
fail() {
  echo "FAIL  $1"
  failures=$((failures + 1))
}
check() { # check <description> <expected status> <actual status>
  if [[ "$3" == "$2" ]]; then pass "$1 ($3)"; else fail "$1: expected $2, got $3"; fi
}

# A throwaway password per run, never printed. Long and random, so the common-password check passes.
secret="Smoke-$(openssl rand -hex 12)-Pw"
suffix="$(openssl rand -hex 4)"
admin_email="smoke-admin-$suffix@example.com"
doctor_email="smoke-doctor-$suffix@example.com"
patient_email="smoke-patient-$suffix@example.com"

echo "Smoke test against $base"

wait_for_api || echo "INFO  the API did not answer with 401 within a minute"

# 1. frontend and unauthenticated API
status="$(api anon GET /)"
check "frontend answers on /" 200 "$status"
if grep -q -i '<div id="root"' "$tmp/body"; then pass "frontend serves the single-page app"; else fail "frontend body has no app root"; fi
# The entry document names the nonce that the style-src of its own response allows (#27, frontend/
# security-headers.conf): Radix's scroll lock adds a <style> element that the browser blocks without it.
# Every request must get a new nonce, and there must be nothing to revalidate with: a 304 would pair the
# new nonce of the header with the old document.
nonce_in_header() { grep -i '^content-security-policy:' "$tmp/headers" | grep -o "'nonce-[0-9a-f]*'" | head -1 | tr -d "'" | sed 's/^nonce-//'; }
nonce_in_body() { grep -o '<meta name="csp-nonce" content="[0-9a-f]*"' "$tmp/body" | head -1 | sed 's/.*content="//; s/"$//'; }
first_nonce="$(nonce_in_header)"
if [[ ${#first_nonce} -ge 32 && "$first_nonce" == "$(nonce_in_body)" ]]; then pass "the nonce of the style-src is the one in the entry document"; else fail "style-src nonce '${first_nonce}' is not the nonce of the entry document '$(nonce_in_body)'"; fi
if grep -q -i -E "^(etag|last-modified):" "$tmp/headers"; then fail "the entry document can be revalidated (ETag or Last-Modified), so a 304 could pair an old nonce with a new one"; else pass "the entry document has no ETag or Last-Modified"; fi
status="$(api anon GET /)"
second_nonce="$(nonce_in_header)"
if [[ "$status" == 200 && -n "$second_nonce" && "$second_nonce" != "$first_nonce" ]]; then pass "every request gets a new nonce"; else fail "the second request got the nonce '$second_nonce' after '$first_nonce' (status $status)"; fi
status="$(api anon GET /api/v1/auth/me)"
check "API refuses a request without a session" 401 "$status"
if grep -q -i '^strict-transport-security:' "$tmp/headers"; then pass "HSTS header on the API response"; else fail "no Strict-Transport-Security header"; fi

# 2. CSRF check of the backend (#19)
status="$(CURL_OPTS="--header Origin:https://evil.example.org" api anon POST /api/v1/auth/logout)"
check "cross-site write is refused" 403 "$status"

# 3. first account
status="$(api admin POST /api/v1/auth/register "{\"email\":\"$admin_email\",\"password\":\"$secret\",\"displayName\":\"Smoke Admin\"}")"
if [[ "$status" == 2?? ]]; then pass "first account registers ($status)"; else fail "registration: got $status"; fi
status="$(api admin POST /api/v1/auth/login "{\"email\":\"$admin_email\",\"password\":\"$secret\"}")"
check "first account logs in" 200 "$status"
status="$(api admin GET /api/v1/auth/me)"
check "session is valid" 200 "$status"
state="$(json_field state)"
if [[ "${EXPECT_FIRST_ADMIN:-0}" == "1" && "$state" != "MFA_ENROLLMENT_REQUIRED" ]]; then
  fail "first account is in state '$state', expected MFA_ENROLLMENT_REQUIRED (an admin must enrol MFA)"
fi
if [[ "$state" == "MFA_ENROLLMENT_REQUIRED" ]]; then
  status="$(api admin GET /api/v1/audit-events)"
  check "admin without MFA is refused everything but the enrolment" "403 MFA_REQUIRED" "$status $(json_field error.code)"
  enrol_mfa admin "$secret"
  status="$(api admin GET /api/v1/auth/me)"
  check "admin session is active after the enrolment" 200 "$status"
fi
role="$(json_field user.role)"
if [[ "${EXPECT_FIRST_ADMIN:-0}" == "1" ]]; then
  if [[ "$role" == "ADMIN" ]]; then pass "first login on a fresh system became ADMIN"; else fail "first account has role '$role', expected ADMIN"; fi
else
  echo "INFO  first account has role '$role' (EXPECT_FIRST_ADMIN is not set)"
fi

# 4. a doctor with working hours (#180): only an admin can invite one
doctor_id=""
if [[ "$role" == "ADMIN" ]]; then
  create_doctor admin doctor "$doctor_email" "$secret" "Dr. Smoke Test"
  if [[ -n "$doctor_id" ]]; then set_working_hours doctor "$doctor_id" 1 5 08:00 17:00; fi
else
  echo "INFO  the first account is no admin, so no doctor is created: booking with any doctor who has free times"
fi

# 5. patient
status="$(api patient POST /api/v1/auth/register "{\"email\":\"$patient_email\",\"password\":\"$secret\"}")"
if [[ "$status" == 2?? ]]; then pass "second account registers ($status)"; else fail "registration: got $status"; fi
status="$(api patient POST /api/v1/auth/login "{\"email\":\"$patient_email\",\"password\":\"$secret\"}")"
check "second account logs in" 200 "$status"
status="$(api patient GET /api/v1/auth/me)"
check "patient session is valid" 200 "$status"
role="$(json_field user.role)"
if [[ "$role" == "PATIENT" ]]; then pass "second account is PATIENT"; else fail "second account has role '$role'"; fi
status="$(api patient GET /api/v1/doctors)"
check "patient lists doctors" 200 "$status"
status="$(api patient GET /api/v1/appointments/me)"
check "patient lists its own appointments" 200 "$status"

# 6. booking (#180): the first free time in the next 14 days, of the doctor of step 4 if there is one
query="from=$(utc_in 60)&to=$(utc_in $((14 * 86400)))&limit=1${doctor_id:+&doctorId=$doctor_id}"
status="$(api patient GET "/api/v1/availability?$query")"
check "patient lists the free times" 200 "$status"
slot="$(json_field items.0.startsAt)"
slot_doctor="$(json_field items.0.doctor.id)"
if [[ -z "$slot" || -z "$slot_doctor" ]]; then
  fail "no doctor has a free time in the next 14 days (on a cluster where someone else is the admin, run make demo first)"
else
  booking="{\"doctorId\":\"$slot_doctor\",\"startsAt\":\"$slot\",\"reason\":\"CHECKUP\"}"
  status="$(api patient POST /api/v1/appointments "$booking")"
  check "patient books the free time $slot" 201 "$status"
  appointment_id="$(json_field id)"
  status="$(api patient GET /api/v1/appointments/me)"
  check "patient lists its appointments" 200 "$status"
  if [[ -n "$appointment_id" ]] && json_has_item id "$appointment_id"; then pass "the booking is among the patient's appointments"; else fail "the booking '$appointment_id' is not among the patient's appointments"; fi
  status="$(api patient POST /api/v1/appointments "$booking")"
  check "patient cannot book a taken time" "409 TIME_ALREADY_BOOKED" "$status $(json_field error.code)"
  if [[ -n "$doctor_id" ]]; then
    status="$(api doctor GET "/api/v1/appointments?doctorId=$doctor_id")"
    check "doctor lists the appointments" 200 "$status"
    if [[ -n "$appointment_id" ]] && json_has_item id "$appointment_id"; then pass "the doctor sees the booking"; else fail "the doctor does not see the booking '$appointment_id'"; fi
  fi
fi

# 7. authorisation and logout
status="$(api patient GET /api/v1/audit-events)"
if [[ "$status" == 403 || "$status" == 404 ]]; then pass "patient cannot read the audit log ($status)"; else fail "audit log answered $status to a patient"; fi
status="$(api patient POST /api/v1/auth/logout)"
check "logout" 204 "$status"
status="$(api patient GET /api/v1/auth/me)"
check "session is gone after logout" 401 "$status"

echo
if [[ $failures -eq 0 ]]; then
  echo "Smoke test passed."
else
  echo "Smoke test: $failures check(s) failed."
  exit 1
fi
