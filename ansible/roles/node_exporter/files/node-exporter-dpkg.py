#!/usr/bin/env python3
# roles/node_exporter: node_exporter with textfile collectors for installed packages and failed units. See the role's README.md.
import os
import re
import subprocess
import sys
import time

# Kernel packages are left out of the source list: their versions follow the running kernel, which is reported on its own.
KERNEL_BIN = re.compile(r"^(linux-(image|modules|modules-extra|headers|tools|buildinfo|cloud-tools|unsigned)|linux-(generic|virtual|signed)|"
                        r"proxmox-(kernel|headers)|pve-(kernel|headers))")
OWNER = ("linux-image-{r}", "linux-image-unsigned-{r}", "proxmox-kernel-{r}", "proxmox-kernel-{r}-signed", "pve-kernel-{r}")
FMT = "${db:Status-Abbrev}\t${binary:Package}\t${Version}\t${source:Package}\t${source:Version}\n"

def esc(v):
    return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

# One dpkg-query call lists every package with its source package and version. Only installed packages (status ii) count.
def collect(query, release):
    p = subprocess.run([query, "-W", "-f", FMT], capture_output=True, text=True, timeout=60, check=True)
    sources, bins = set(), {}
    for line in p.stdout.splitlines():
        f = line.split("\t")
        if len(f) != 5:
            raise ValueError(f"unexpected dpkg-query line: {line[:80]!r}")
        status, binary, ver, src, sver = f
        if not status.startswith("ii"):
            continue
        bins[binary.split(":")[0]] = ver
        src = src or binary.split(":")[0]
        if not KERNEL_BIN.match(binary) and src != "linux":
            sources.add((src, sver or ver))
    if not bins:
        raise ValueError("dpkg-query listed no installed package")
    kernel = next(((n, bins[n]) for n in (t.format(r=release) for t in OWNER) if n in bins), None)
    return sources, kernel

def render(sources, kernel, release, now):
    out = ["# HELP node_dpkg_source_info Installed source package and version (kernel packages excluded).",
           "# TYPE node_dpkg_source_info gauge"]
    out += [f'node_dpkg_source_info{{source="{esc(s)}",version="{esc(v)}"}} 1' for s, v in sorted(sources)]
    if kernel:
        out += ["# TYPE node_dpkg_kernel_info gauge",
                f'node_dpkg_kernel_info{{package="{esc(kernel[0])}",version="{esc(kernel[1])}",release="{esc(release)}"}} 1']
    out += ["# TYPE node_dpkg_sources gauge", f"node_dpkg_sources {len(sources)}"]
    return out + footer(1, now)

def footer(ok, now):
    return ["# TYPE node_dpkg_collector_success gauge", f"node_dpkg_collector_success {ok}",
            "# TYPE node_dpkg_collector_last_run_timestamp_seconds gauge", f"node_dpkg_collector_last_run_timestamp_seconds {int(now)}"]

# On failure the file still gets written, with success 0, so an alert can fire on the collector instead of on a missing file. The file is replaced atomically.
def main(env=os.environ):
    path = env["DPKG_OUTPUT"]
    release = env.get("DPKG_RELEASE") or os.uname().release
    now, rc = time.time(), 0
    try:
        lines = render(*collect(env.get("DPKG_QUERY", "/usr/bin/dpkg-query"), release)[:2], release, now)
    except Exception as exc:
        print(f"FAIL node-exporter-dpkg: {type(exc).__name__}: {exc}", file=sys.stderr)
        lines, rc = footer(0, now), 1
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
    return rc

if __name__ == "__main__":
    sys.exit(main())
