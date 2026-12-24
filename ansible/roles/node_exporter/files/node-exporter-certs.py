#!/usr/bin/env python3
# roles/node_exporter: node_exporter with textfile collectors for installed packages, failed units and certificate expiry. See the role's README.md.
import calendar
import os
import socket
import ssl
import subprocess
import sys
import time

OUT = os.environ.get("CERT_OUTPUT", "/var/lib/node_exporter/textfile_collector/certs.prom")
BIN = os.environ.get("OPENSSL_BIN", "/usr/bin/openssl")
FILES = [f for f in os.environ.get("CERT_FILES", "").split(":") if f]
ENDPOINTS = ["tls://" + e for e in os.environ.get("CERT_ENDPOINTS", "").split(",") if e]
MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

def esc(v):
    return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

def not_after(path):
    try:
        if path.startswith("tls://"):
            host, port = path[6:].rsplit(":", 1)
            host = host.strip("[]")
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
            with ctx.wrap_socket(socket.create_connection((host, int(port)), timeout=5), server_hostname=host) as s:
                pem = ssl.DER_cert_to_PEM_cert(s.getpeercert(binary_form=True))
            cmd, stdin = [BIN, "x509", "-noout", "-enddate"], pem
        else:
            cmd, stdin = [BIN, "x509", "-noout", "-enddate", "-in", path], None
        p = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=30)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if p.returncode != 0:
        return None
    line = p.stdout.strip()
    if not line.startswith("notAfter="):
        return None
    try:
        mon, day, hms, year, zone = line[len("notAfter="):].split()
        h, m, s = (int(x) for x in hms.split(":"))
        if zone != "GMT" or mon not in MONTHS:
            return None
        return calendar.timegm((int(year), MONTHS[mon], int(day), h, m, s))
    except ValueError:
        return None

def render(results, now):
    out = ["# HELP node_cert_not_after_timestamp_seconds End of the first certificate in the file.",
           "# TYPE node_cert_not_after_timestamp_seconds gauge"]
    out += [f'node_cert_not_after_timestamp_seconds{{file="{esc(f)}"}} {t}' for f, t in results if t is not None]
    out += ["# TYPE node_cert_read_ok gauge"]
    out += [f'node_cert_read_ok{{file="{esc(f)}"}} {1 if t is not None else 0}' for f, t in results]
    ok = 1 if results and all(t is not None for _, t in results) else 0
    out += ["# TYPE node_cert_collector_success gauge", f"node_cert_collector_success {ok}",
            "# TYPE node_cert_collector_last_run_timestamp_seconds gauge", f"node_cert_collector_last_run_timestamp_seconds {now}"]
    return "\n".join(out) + "\n"

def main():
    if not FILES and not ENDPOINTS:
        print("node-exporter-certs: CERT_FILES and CERT_ENDPOINTS are empty - nothing to read", file=sys.stderr)
        return 2
    text = render([(f, not_after(f)) for f in FILES + ENDPOINTS], int(time.time()))
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, OUT)
    return 0

if __name__ == "__main__":
    sys.exit(main())
