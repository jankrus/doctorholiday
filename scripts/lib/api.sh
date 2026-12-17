# shellcheck shell=bash
# Helpers for scripts that talk to the API the way a browser does, only through HTTP (#43, #180).
# Sourced by scripts/smoke-test.sh and scripts/demo-setup.sh; not meant to be run on its own.
#
#   api_init <base-url> [resolve-to]
#
# sets base, host and port, a private temporary directory $tmp (deleted on exit) and $PYTHON. With
# resolve-to set, every request goes to that address (curl --resolve), so *.localhost works without
# a hosts entry. The self-signed certificate of the cluster is accepted (-k) on purpose.
# CURL_OPTS adds curl options to every request.

api_init() {
  base="${1%/}"
  resolve_to="${2:-}"
  host="${base#*://}"
  host="${host%%/*}"
  port=443
  [[ "$base" == http://* ]] && port=80
  # The JSON answers of the API are read with Python. Without it every field would come back empty
  # and a script would fail with a misleading message (found in the dry run of #52), so stop here.
  if command -v python3 > /dev/null 2>&1 && python3 -c 'pass' > /dev/null 2>&1; then
    PYTHON=python3
  elif command -v python > /dev/null 2>&1 && python -c 'pass' > /dev/null 2>&1; then
    PYTHON=python
  else
    echo "python3 is required to read the answers of the API (install it with the package manager of your system)." >&2
    exit 2
  fi
  tmp="$(mktemp -d)"
  # The directory holds session cookies and TOTP secrets: only the current user may read it.
  chmod 700 "$tmp"
  trap 'rm -rf "$tmp"' EXIT
}

# api <jar> <method> <path> [json body]: prints the status code, the body goes to $tmp/body and the
# headers to $tmp/headers. Each jar is one browser: its session cookie is kept in $tmp/<jar>.
api() {
  local jar="$1" method="$2" path="$3" data="${4:-}"
  local args=(--silent --insecure --max-time 20
    --cookie "$tmp/$jar" --cookie-jar "$tmp/$jar" --output "$tmp/body" --dump-header "$tmp/headers"
    --write-out '%{http_code}' --request "$method")
  if [[ -n "$resolve_to" ]]; then args+=(--resolve "$host:$port:$resolve_to"); fi
  if [[ -n "$data" ]]; then args+=(--header 'Content-Type: application/json' --data "$data"); fi
  # shellcheck disable=SC2086
  curl "${args[@]}" ${CURL_OPTS:-} "$base$path"
}

# json_field <dotted path>: one field of $tmp/body (list items by index, e.g. items.0.startsAt);
# empty if the body is no JSON or the field is missing.
json_field() {
  "$PYTHON" -c '
import json, sys
value = json.load(open(sys.argv[1], encoding="utf-8"))
for part in sys.argv[2].split("."):
    value = value[int(part)] if isinstance(value, list) else value[part]
print(value)' "$tmp/body" "$1" 2> /dev/null
}

# json_has_item <field> <value>: true if a member of the list `items` of $tmp/body has that value.
json_has_item() {
  "$PYTHON" -c '
import json, sys
items = json.load(open(sys.argv[1], encoding="utf-8"))["items"]
sys.exit(0 if any(str(item.get(sys.argv[2])) == sys.argv[3] for item in items) else 1)' "$tmp/body" "$1" "$2" 2> /dev/null
}

# utc_in <seconds>: the time that many seconds from now, UTC, as the API expects it (RFC 3339).
utc_in() {
  "$PYTHON" -c '
import datetime, sys
moment = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=int(sys.argv[1]))
print(moment.strftime("%Y-%m-%dT%H:%M:%SZ"))' "$1"
}

# totp_now <base32 secret>: the current RFC 6238 code (SHA-1, 6 digits, 30 s steps).
totp_now() {
  "$PYTHON" -c '
import base64, hashlib, hmac, struct, sys, time
mac = hmac.new(base64.b32decode(sys.argv[1]), struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
offset = mac[-1] & 0x0F
print("%06d" % ((struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000))' "$1"
}

# wait_for_api: the ingress may need a moment to route to a pod that just became Ready, so wait
# (up to a minute) until the API answers at all: 401 without a session.
wait_for_api() {
  for _ in $(seq 1 30); do
    if [[ "$(api anon GET /api/v1/auth/me)" == 401 ]]; then return 0; fi
    sleep 2
  done
  return 1
}

# The steps below report every result through `check <description> <expected> <actual>`, which the
# sourcing script defines: the smoke test counts a failure and goes on, the demo setup stops.

# enrol_mfa <jar> <password>: TOTP enrolment of a session in MFA_ENROLLMENT_REQUIRED (or ACTIVE),
# confirmed with the current code. Sets totp_secret and otpauth_uri; the recovery codes of the answer
# are not kept.
enrol_mfa() {
  local jar="$1" password="$2" status
  status="$(api "$jar" POST /api/v1/auth/mfa/enroll "{\"password\":\"$password\"}")"
  check "$jar starts the MFA enrolment" 200 "$status"
  totp_secret="$(json_field secret)"
  # shellcheck disable=SC2034 # output for the sourcing script
  otpauth_uri="$(json_field otpauthUri)"
  status="$(api "$jar" POST /api/v1/auth/mfa/verify "{\"code\":\"$(totp_now "$totp_secret")\"}")"
  check "$jar confirms MFA with a TOTP code" 200 "$status"
}

# create_doctor <admin jar> <doctor jar> <e-mail> <password> <display name>: the only way to a doctor
# account (#55): the admin invites, the token is accepted without a session, the doctor logs in and
# must enrol MFA first. Sets doctor_id, and totp_secret / otpauth_uri of the doctor.
create_doctor() {
  local admin="$1" jar="$2" email="$3" password="$4" name="$5" status token
  doctor_id=""
  status="$(api "$admin" POST /api/v1/users/invitations "{\"email\":\"$email\",\"role\":\"DOCTOR\",\"displayName\":\"$name\"}")"
  check "admin invites a doctor" 201 "$status"
  # Never printed; $tmp is deleted on exit.
  token="$(json_field token)"
  status="$(api "$jar-invitation" POST /api/v1/auth/invitations/accept "{\"token\":\"$token\",\"password\":\"$password\"}")"
  check "the invitation is accepted with its token" 201 "$status"
  status="$(api "$jar" POST /api/v1/auth/login "{\"email\":\"$email\",\"password\":\"$password\"}")"
  check "doctor logs in" 200 "$status"
  status="$(api "$jar" GET /api/v1/auth/me)"
  check "doctor must enrol MFA before anything else" "200 MFA_ENROLLMENT_REQUIRED" "$status $(json_field state)"
  enrol_mfa "$jar" "$password"
  status="$(api "$jar" GET /api/v1/auth/me)"
  check "doctor session is active with role DOCTOR" "200 DOCTOR" "$status $(json_field user.role)"
  # shellcheck disable=SC2034 # output for the sourcing script
  doctor_id="$(json_field user.id)"
}

# set_working_hours <jar> <doctor id> <first weekday> <last weekday> <start> <end>: replaces the
# weekly hours (ISO weekdays, 1 = Monday; times HH:MM in the practice time zone, Europe/Berlin).
set_working_hours() {
  local jar="$1" id="$2" first="$3" last="$4" start="$5" end="$6" entries="" day status
  for ((day = first; day <= last; day++)); do
    entries+="${entries:+,}{\"weekday\":$day,\"startTime\":\"$start\",\"endTime\":\"$end\"}"
  done
  status="$(api "$jar" PUT "/api/v1/doctors/$id/working-hours" "{\"entries\":[$entries]}")"
  check "doctor sets the working hours" 200 "$status"
}
