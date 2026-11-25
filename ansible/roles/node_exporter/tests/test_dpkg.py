#!/usr/bin/env python3
# roles/node_exporter: node_exporter with textfile collectors for installed packages and failed units. See the role's README.md.
import os
import re
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COLLECTOR = os.path.normpath(os.path.join(HERE, "..", "files", "node-exporter-dpkg.py"))
LINES = [
    "ii \topenssh-server\t1:9.9p1-0ubuntu0.1\topenssh\t1:9.9p1-0ubuntu0.1",
    "ii \tsudo\t9.9.99p1-0ubuntu0.1\tsudo\t9.9.99p1-0ubuntu0.1",
    "ii \tlibc6:amd64\t2.99-0ubuntu1.1\tglibc\t2.99-0ubuntu1.1",
    "ii \tlibssl3t64:amd64\t9.9.9-0ubuntu1.1+b1\topenssl\t9.9.9-0ubuntu1.1",
    "ii \tlinux-image-9.9.0-7-generic\t9.9.0-7.1\tlinux-signed\t9.9.0-7.1",
    "ii \tlinux-image-9.9.0-8-generic\t9.9.0-8.2\tlinux-signed\t9.9.0-8.2",
    "ii \tlinux-libc-dev:amd64\t9.9.0-8.2\tlinux\t9.9.0-8.2",
    "rc \toldpkg\t1.0\toldpkg\t1.0",
    "ii \tweird\t1.0\tweird\t1.0\"quote",
]
FAKE = "#!/bin/sh\n[ -n \"$FAKE_FAIL\" ] && { echo boom >&2; exit 2; }\ncat \"$FAKE_LINES\"\n"

def run(lines, release="9.9.0-8-generic", fail=False, bad_query=False):
    with tempfile.TemporaryDirectory() as d:
        q, out, ln = os.path.join(d, "dpkg-query"), os.path.join(d, "out.prom"), os.path.join(d, "lines")
        open(q, "w").write(FAKE)
        os.chmod(q, os.stat(q).st_mode | stat.S_IXUSR)
        open(ln, "w").write("\n".join(lines) + "\n")
        env = {"PATH": "/usr/bin:/bin", "DPKG_OUTPUT": out, "DPKG_QUERY": os.path.join(d, "missing") if bad_query else q, "DPKG_RELEASE": release, "FAKE_LINES": ln}
        if fail:
            env["FAKE_FAIL"] = "1"
        p = subprocess.run([sys.executable, "-I", COLLECTOR], env=env, capture_output=True, text=True, timeout=60)
        return p.returncode, open(out).read() if os.path.exists(out) else None, os.listdir(d)

def cases():
    rc, out, files = run(LINES)
    yield "reads installed packages by source, once, with the source version", (
        rc == 0 and 'node_dpkg_source_info{source="openssh",version="1:9.9p1-0ubuntu0.1"} 1' in out
        and 'node_dpkg_source_info{source="openssl",version="9.9.9-0ubuntu1.1"} 1' in out and "+b1" not in out
        and 'source="glibc",version="2.99-0ubuntu1.1"' in out and "oldpkg" not in out), out
    yield "kernel images and the source linux are not in the list; the running kernel is one row of its own", (
        "linux-signed" not in out and 'source="linux"' not in out and "9.9.0-7" not in out
        and 'node_dpkg_kernel_info{package="linux-image-9.9.0-8-generic",version="9.9.0-8.2",release="9.9.0-8-generic"} 1' in out), out
    yield "success 1, a timestamp, the count, and no temp file left behind", (
        "node_dpkg_collector_success 1" in out and re.search(r"node_dpkg_collector_last_run_timestamp_seconds \d{10}", out) and "node_dpkg_sources 5" in out and sorted(files) == ["dpkg-query", "lines", "out.prom"]), (out[-200:], files)
    yield "a quote in a version is escaped", ('version="1.0\\"quote"' in out), out
    rc, out, _ = run(LINES, release="9.9.0-9-generic")
    yield "a running kernel with no package row: no kernel series, the rest still there (success 1)", ("node_dpkg_kernel_info" not in out and "node_dpkg_collector_success 1" in out), out
    rc, out, _ = run(LINES, fail=True)
    yield "dpkg-query fails: exit 1, success 0, NO list", (rc == 1 and "node_dpkg_collector_success 0" in out and "node_dpkg_source_info" not in out and "kernel_info" not in out), out
    rc, out, _ = run(LINES, bad_query=True)
    yield "dpkg-query missing: exit 1, success 0, NO list", (rc == 1 and "node_dpkg_collector_success 0" in out and "node_dpkg_source_info" not in out), out
    rc, out, _ = run(["garbage without tabs"])
    yield "a line in a format we do not know: success 0, not a guess", (rc == 1 and "node_dpkg_collector_success 0" in out and "node_dpkg_source_info" not in out), out
    rc, out, _ = run(["rc \toldpkg\t1.0\toldpkg\t1.0"])
    yield "no installed package at all is a failure, not an empty list", (rc == 1 and "node_dpkg_collector_success 0" in out), out

def mutants():
    src = open(COLLECTOR, encoding="utf-8").read()
    bad = []
    for what, old, new in (("kernel images stay in the list", "if not KERNEL_BIN.match(binary) and src != \"linux\":", "if True:"),
                           ("removed packages count", "if not status.startswith(\"ii\"):", "if False:"),
                           ("an empty list is a success", "if not bins:\n        raise ValueError(\"dpkg-query listed no installed package\")", "pass"),
                           ("binNMU suffix kept", "sources.add((src, sver or ver))", "sources.add((src, ver))")):
        if src.count(old) != 1:
            bad.append(f"mutation target for {what!r} found {src.count(old)} times")
            continue
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.py")
            open(p, "w").write(src.replace(old, new))
            globals()["COLLECTOR"] = p
            try:
                if all(ok for _, ok, _ in cases()):
                    bad.append(f"not caught: {what}")
            finally:
                globals()["COLLECTOR"] = os.path.normpath(os.path.join(HERE, "..", "files", "node-exporter-dpkg.py"))
    return bad

def main():
    failed = 0
    for name, ok, detail in cases():
        print(("OK   " if ok else "FAIL ") + name)
        if not ok:
            failed += 1
            print("     " + str(detail)[:600].replace("\n", "\n     "))
    if "--no-mutants" not in sys.argv:
        m = mutants()
        print("OK   mutants of the collector are caught" if not m else "FAIL " + "; ".join(m))
        failed += bool(m)
    print(f"FAIL {failed} cases" if failed else "OK   all cases pass")
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
