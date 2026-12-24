#!/usr/bin/env python3
# roles/node_exporter: node_exporter with textfile collectors for installed packages, failed units and certificate expiry. See the role's README.md.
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
    sources, bins, held = set(), {}, []
    for line in p.stdout.splitlines():
        f = line.split("\t")
        if len(f) != 5:
            raise ValueError(f"unexpected dpkg-query line: {line[:80]!r}")
        status, binary, ver, src, sver = f
        if status.startswith("hi"):
            held.append(binary.split(":")[0])
        elif not status.startswith("ii"):
            continue
        bins[binary.split(":")[0]] = ver
        src = src or binary.split(":")[0]
        if not KERNEL_BIN.match(binary) and src != "linux":
            sources.add((src, sver or ver))
    if not bins:
        raise ValueError("dpkg-query listed no installed package")
    kernel = next(((n, bins[n]) for n in (t.format(r=release) for t in OWNER) if n in bins), None)
    nokmod = None
    if any(b.startswith("nvidia-utils-") for b in bins):
        rels = [b[len("linux-image-"):] for b in bins if re.match(r"linux-image-\d", b)]
        nokmod = sum(1 for r in rels if not any(re.match(r"linux-modules-nvidia-.*-" + re.escape(r) + "$", b) for b in bins))
    return sources, kernel, held, nokmod

def upgradable(apt_cache, held):
    if not held:
        return 0
    try:
        p = subprocess.run([apt_cache, "policy", *held], capture_output=True, text=True, timeout=60, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    inst = cand = None
    n = seen = 0
    for line in p.stdout.splitlines():
        m = re.match(r"\s+(Installed|Candidate): (\S+)", line)
        if m and m.group(1) == "Installed":
            inst = m.group(2)
        elif m:
            seen += 1
            n += cand_differs(inst, m.group(2))
    return n if seen == len(held) else None

def cand_differs(inst, cand):
    return int(cand not in ("(none)", inst))

def render(sources, kernel, release, now, held=(), up=None, nokmod=None):
    out = ["# HELP node_dpkg_source_info Installed source package and version (kernel packages excluded).",
           "# TYPE node_dpkg_source_info gauge"]
    out += [f'node_dpkg_source_info{{source="{esc(s)}",version="{esc(v)}"}} 1' for s, v in sorted(sources)]
    if kernel:
        out += ["# TYPE node_dpkg_kernel_info gauge",
                f'node_dpkg_kernel_info{{package="{esc(kernel[0])}",version="{esc(kernel[1])}",release="{esc(release)}"}} 1']
    out += ["# TYPE node_dpkg_sources gauge", f"node_dpkg_sources {len(sources)}",
            "# TYPE node_dpkg_held_packages gauge", f"node_dpkg_held_packages {len(held)}"]
    if up is not None:
        out += ["# TYPE node_dpkg_held_upgradable gauge", f"node_dpkg_held_upgradable {up}"]
    if nokmod is not None:
        out += ["# TYPE node_dpkg_kernel_without_nvidia_module gauge", f"node_dpkg_kernel_without_nvidia_module {nokmod}"]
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
        sources, kernel, held, nokmod = collect(env.get("DPKG_QUERY", "/usr/bin/dpkg-query"), release)
        lines = render(sources, kernel, release, now, held, upgradable(env.get("APT_CACHE", "/usr/bin/apt-cache"), held), nokmod)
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
