#!/usr/bin/env bash
# Demo accounts for a fresh cluster, made through the public API only (#180): no seed data, no
# database access, no back door. Run it right after `make up` (as `make demo`):
#
#   scripts/demo-setup.sh [base-url]        default: https://doctorholiday.localhost
#
# What it does, the same way a browser would:
#   1. registers an account and logs in: on a fresh system the first login becomes ADMIN (#15); the
#      admin enrols MFA (TOTP), as it must before anything else (#21)
#   2. the admin invites a doctor, the invitation is accepted with the returned token, the doctor
#      logs in, enrols MFA and sets working hours: Monday to Friday, 08:00 to 17:00 (#55, BR-08)
#   3. registers a patient and checks that the patient sees free times of the doctor
#   4. prints the three accounts: e-mail, password, and for admin and doctor the TOTP secret
#
# The passwords are random per run and only printed, never written anywhere; note them. The practice
# settings keep their defaults (15-minute appointments), so the admin still sees the setup page at
# the first login in the browser.
#
# Refuses to run
#   - against another host than doctorholiday.localhost, unless DEMO_ALLOW_OTHER_HOST=1 is set
#     (the accounts are demo accounts with known passwords, they do not belong on a real system);
#   - on a cluster that already has an admin: then the first login is somebody else's, and this
#     script cannot invite a doctor. `make down && make up` gives a fresh cluster.
# CURL_OPTS adds curl options. The self-signed certificate of the cluster is accepted (-k) on purpose.
set -uo pipefail

demo_host="doctorholiday.localhost"
base="${1:-https://$demo_host}"
target="${base#*://}"
target="${target%%/*}"
if [[ "${target%%:*}" != "$demo_host" && "${DEMO_ALLOW_OTHER_HOST:-0}" != "1" ]]; then
  echo "Refusing to create demo accounts on '$target': only $demo_host is allowed." >&2
  echo "Set DEMO_ALLOW_OTHER_HOST=1 to run it against another host anyway." >&2
  exit 2
fi

# shellcheck source=scripts/lib/api.sh
source "$(dirname "$0")/lib/api.sh"
# *.localhost is the kind cluster on this machine; any other host is resolved as usual.
if [[ "$target" == "$demo_host" ]]; then api_init "$base" 127.0.0.1; else api_init "$base"; fi

step() { echo "  ok  $1"; }
# Once the first login has become the admin, a new run refuses this cluster: from then on a stop must
# still print the accounts made so far, or nobody could ever log in as the admin.
admin_ready=0
admin_totp=""
doctor_totp=""
die() {
  echo >&2
  echo "Demo setup stopped: $1" >&2
  if [[ "$admin_ready" == 1 ]]; then
    cat >&2 << EOF

The admin exists already, so a new make demo refuses this cluster. Shown once, note it now:

  Admin    $admin_email
           password     $admin_password
           TOTP secret  ${admin_totp:-(MFA not confirmed: the next login enrols it again)}
EOF
    [[ -n "$admin_totp" ]] && echo "           otpauth URI  $admin_uri" >&2
    if [[ -n "$doctor_totp" ]]; then
      cat >&2 << EOF

  Doctor   $doctor_email   ($doctor_name)
           password     $doctor_password
           TOTP secret  $doctor_totp
           otpauth URI  $doctor_uri
EOF
    fi
    cat >&2 << EOF

Either log in as the admin and finish by hand (invite a doctor on the admin page), or start over
with: make down && make up && make demo
EOF
  fi
  exit 1
}
check() { # check <description> <expected> <actual>: stops at the first unexpected answer
  if [[ "$3" == "$2" ]]; then step "$1"; else die "$1: expected $2, got $3 $(json_field error.code)"; fi
}

# A password that can be typed in front of an audience: 16 random hex digits in four groups.
new_password() {
  local h
  h="$(openssl rand -hex 8)"
  echo "${h:0:4}-${h:4:4}-${h:8:4}-${h:12:4}"
}

# A short suffix per run: registration always answers 202 (BR-02), so an address left over from a run
# that stopped early could not be told apart and its unknown password would block every new run.
suffix="$(openssl rand -hex 2)"
admin_email="demo-admin-$suffix@example.com"
doctor_email="demo-doctor-$suffix@example.com"
patient_email="demo-patient-$suffix@example.com"
doctor_name="Dr. Erika Mustermann"
admin_password="$(new_password)"
doctor_password="$(new_password)"
patient_password="$(new_password)"

echo "Demo setup against $base"
wait_for_api || die "the API at $base does not answer (is the cluster up? make up)"

# 1. the first login becomes the admin
status="$(api admin POST /api/v1/auth/register "{\"email\":\"$admin_email\",\"password\":\"$admin_password\",\"displayName\":\"Praxisverwaltung\"}")"
# Always 202, whether or not the address is taken (BR-02).
check "admin account registers" 202 "$status"
status="$(api admin POST /api/v1/auth/login "{\"email\":\"$admin_email\",\"password\":\"$admin_password\"}")"
check "admin logs in" 200 "$status"
status="$(api admin GET /api/v1/auth/me)"
check "session is valid" 200 "$status"
if [[ "$(json_field state)" != "MFA_ENROLLMENT_REQUIRED" ]]; then
  die "the first login did not become the admin (role $(json_field user.role)): somebody logged in first, so this cluster is not fresh. $admin_email stays a patient account. Start over with: make down && make up && make demo"
fi
admin_ready=1
enrol_mfa admin "$admin_password"
admin_totp="$totp_secret"
admin_uri="$otpauth_uri"
status="$(api admin GET /api/v1/auth/me)"
check "the first login became ADMIN" "200 ADMIN" "$status $(json_field user.role)"

# 2. a doctor, only through an invitation
create_doctor admin doctor "$doctor_email" "$doctor_password" "$doctor_name"
[[ -n "$doctor_id" ]] || die "the doctor's ID is missing in GET /auth/me"
doctor_totp="$totp_secret"
doctor_uri="$otpauth_uri"
set_working_hours doctor "$doctor_id" 1 5 08:00 17:00

# 3. a patient who can book
status="$(api patient POST /api/v1/auth/register "{\"email\":\"$patient_email\",\"password\":\"$patient_password\",\"displayName\":\"Max Mustermann\"}")"
check "patient account registers" 202 "$status"
status="$(api patient POST /api/v1/auth/login "{\"email\":\"$patient_email\",\"password\":\"$patient_password\"}")"
check "patient logs in" 200 "$status"
status="$(api patient GET "/api/v1/availability?from=$(utc_in 60)&to=$(utc_in $((14 * 86400)))&limit=1&doctorId=$doctor_id")"
check "patient sees free times of the doctor" "200 $doctor_id" "$status $(json_field items.0.doctor.id)"
first_slot="$(json_field items.0.startsAt)"

# End the sessions of the script; the browser logs in on its own.
for jar in admin doctor patient; do
  status="$(api "$jar" POST /api/v1/auth/logout)"
  check "$jar logs out" 204 "$status"
done

cat << EOF

Demo ready: $base
Shown once and stored nowhere: note the passwords now. The TOTP secrets go into an authenticator
app (enter the secret by hand, or make a QR code of the otpauth URI on this machine).

  Patient  $patient_email
           password     $patient_password
           books in the browser: log in, book an appointment with $doctor_name
           (first free time: $first_slot)

  Doctor   $doctor_email   ($doctor_name)
           password     $doctor_password
           TOTP secret  $doctor_totp
           otpauth URI  $doctor_uri
           working hours Monday to Friday 08:00-17:00 (Europe/Berlin), 15-minute appointments

  Admin    $admin_email
           password     $admin_password
           TOTP secret  $admin_totp
           otpauth URI  $admin_uri
           the practice setup page opens at the first login (settings are still the defaults)
EOF
