#!/bin/sh
# roles/auto_patch: unattended security updates, proven through apt-config, plus a patch-age metric. See the role's README.md.
# Environment variables make the script testable without root: output file, stamp file and reboot-required file can all be pointed elsewhere.
set -eu

out=${PATCH_AGE_OUTPUT:?PATCH_AGE_OUTPUT is not set}
stamp=${PATCH_AGE_STAMP:-/var/lib/apt/periodic/unattended-upgrades-stamp}
reboot=${PATCH_AGE_REBOOT_FILE:-/var/run/reboot-required}

# A missing file is 0: "never" is a value an alert can compare with, not an error.
mtime() { if [ -e "$1" ]; then stat -c %Y "$1"; else echo 0; fi; }

last=$(mtime "$stamp")
rr=$(mtime "$reboot")
now=$(date +%s)

# Written to a temporary file and renamed: the textfile collector never reads a half-written file.
cat > "$out.tmp" <<METRICS
# HELP patch_age_last_success_timestamp_seconds Unix time unattended-upgrades last exited 0 (stamp mtime); 0 = never.
# TYPE patch_age_last_success_timestamp_seconds gauge
patch_age_last_success_timestamp_seconds $last
# HELP patch_age_reboot_required_timestamp_seconds Unix time /var/run/reboot-required appeared; 0 = no reboot pending.
# TYPE patch_age_reboot_required_timestamp_seconds gauge
patch_age_reboot_required_timestamp_seconds $rr
# HELP patch_age_collector_last_run_timestamp_seconds Unix time this file was written.
# TYPE patch_age_collector_last_run_timestamp_seconds gauge
patch_age_collector_last_run_timestamp_seconds $now
METRICS
mv "$out.tmp" "$out"
