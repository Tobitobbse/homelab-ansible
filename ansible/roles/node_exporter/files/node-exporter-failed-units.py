#!/usr/bin/env python3
# roles/node_exporter: node_exporter with textfile collectors for installed packages and failed units. See the role's README.md.
import os
import subprocess
import sys

OUT = os.environ.get("FAILED_UNITS_OUTPUT", "/var/lib/node_exporter/textfile_collector/failed_units.prom")
BIN = os.environ.get("SYSTEMCTL_BIN", "/usr/bin/systemctl")
TIMEOUT = int(os.environ.get("SYSTEMCTL_TIMEOUT", "20"))

# systemctl --failed lists units in the failed state. A non-zero exit or a missing binary returns None, which is reported as success 0.
def units():
    try:
        p = subprocess.run([BIN, "--failed", "--plain", "--no-legend", "--no-pager"],
                           capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    names = []
    for line in p.stdout.splitlines():
        f = line.split()
        if f and f[0] in ("\u25cf", "*", "x"):
            f = f[1:]
        if f:
            names.append(f[0])
    return sorted(set(names))

def esc(s):
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

# Metrics are written to a temporary file and renamed, so a scrape never sees a partial file.
def main():
    names = units()
    lines = [
        "# HELP node_systemd_failed_units_collector_success 1 if systemctl --failed was read, 0 if not (then no unit series).",
        "# TYPE node_systemd_failed_units_collector_success gauge",
        "node_systemd_failed_units_collector_success %d" % (names is not None),
        "# HELP node_systemd_failed_unit 1 for each systemd unit in state failed.",
        "# TYPE node_systemd_failed_unit gauge",
    ]
    lines += ['node_systemd_failed_unit{unit="%s"} 1' % esc(n) for n in names or []]
    tmp = OUT + ".tmp"
    with open(tmp, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, OUT)
    return 0

if __name__ == "__main__":
    sys.exit(main())
