#!/bin/sh
# roles/auto_patch: unattended security updates, proven through apt-config, plus a patch-age metric. See the role's README.md.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
script="$here/../files/patch-age.sh"
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
fail() { echo "FAIL: $1"; exit 1; }
val() { sed -n "s/^$1 //p" "$d/out.prom"; }

touch -d @1700000000 "$d/stamp"
touch -d @1700500000 "$d/reboot"
PATCH_AGE_OUTPUT="$d/out.prom" PATCH_AGE_STAMP="$d/stamp" PATCH_AGE_REBOOT_FILE="$d/reboot" "$script"
[ "$(val patch_age_last_success_timestamp_seconds)" = 1700000000 ] || fail "stamp mtime not read"
[ "$(val patch_age_reboot_required_timestamp_seconds)" = 1700500000 ] || fail "reboot-required mtime not read"
now=$(date +%s)
run=$(val patch_age_collector_last_run_timestamp_seconds)
[ "$run" -le "$now" ] && [ "$run" -ge $((now - 60)) ] || fail "collector_last_run is not now"
[ ! -e "$d/out.prom.tmp" ] || fail "temporary file left behind"

PATCH_AGE_OUTPUT="$d/out.prom" PATCH_AGE_STAMP="$d/none" PATCH_AGE_REBOOT_FILE="$d/none" "$script"
[ "$(val patch_age_last_success_timestamp_seconds)" = 0 ] || fail "missing stamp must be 0 (never)"
[ "$(val patch_age_reboot_required_timestamp_seconds)" = 0 ] || fail "missing reboot-required must be 0"

cp "$d/out.prom" "$d/before"
if PATCH_AGE_OUTPUT="$d/no/such/dir/out.prom" "$script" 2>/dev/null; then fail "unwritable output ended with exit 0"; fi
cmp -s "$d/out.prom" "$d/before" || fail "old file changed by a failed run"

if command -v promtool >/dev/null 2>&1; then
  promtool check metrics < "$d/out.prom" >/dev/null || fail "promtool rejects the output"
fi
echo "OK patch-age"
