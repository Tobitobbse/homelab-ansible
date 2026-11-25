#!/usr/bin/env python3
# roles/longhorn: sets the reserved space of every existing Longhorn disk to a percentage of its size.
# Usage: reserve-disk-space.py <kubectl> <percent>. Prints CHANGED or UNCHANGED as the last line.
import json
import subprocess
import sys

# The chart's reservation setting only applies to disks created afterwards.
kubectl, percent = sys.argv[1], int(sys.argv[2])

nodes = json.loads(subprocess.run(
    [kubectl, "-n", "longhorn-system", "get", "nodes.longhorn.io", "-o", "json"],
    capture_output=True, text=True, check=True).stdout)

changed = False
for node in nodes["items"]:
    name = node["metadata"]["name"]
    status = node.get("status", {}).get("diskStatus", {}) or {}
    for disk_id, spec in (node["spec"].get("disks") or {}).items():
        maximum = (status.get(disk_id) or {}).get("storageMaximum")
        # A disk that has not reported its size yet is skipped, not guessed.
        if not maximum:
            print(f"skip {name}/{disk_id}: no storageMaximum reported yet")
            continue
        wanted = int(maximum * percent / 100)
        current = spec.get("storageReserved", 0)
        # Idempotent: a difference below a tenth of a GiB is rounding, not a change.
        if abs(current - wanted) < 1024 ** 3 // 10:
            continue
        # A merge patch that repeats the whole disk spec, so no other field of the disk is touched.
        patch = {"spec": {"disks": {disk_id: dict(spec, storageReserved=wanted)}}}
        subprocess.run(
            [kubectl, "-n", "longhorn-system", "patch", "nodes.longhorn.io", name,
             "--type=merge", "-p", json.dumps(patch)],
            capture_output=True, text=True, check=True)
        print(f"{name}/{disk_id}: reserved {current / 1024**3:.1f}Gi -> "
              f"{wanted / 1024**3:.1f}Gi ({percent}% of {maximum / 1024**3:.0f}Gi)")
        changed = True

print("CHANGED" if changed else "UNCHANGED")
