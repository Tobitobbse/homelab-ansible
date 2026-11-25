#!/usr/bin/env python3
# roles/node_exporter: node_exporter with textfile collectors for installed packages and failed units. See the role's README.md.
import os
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COLLECTOR = os.path.normpath(os.path.join(HERE, "..", "files", "node-exporter-failed-units.py"))

TWO = ("systemd-networkd-wait-online.service loaded failed failed Wait for Network to be Configured\n"
       "foo\\bar.service loaded failed failed A quoted one\n")
BULLET = "● ssh.service loaded failed failed OpenBSD Secure Shell server\n"
SUCCESS = "node_systemd_failed_units_collector_success"

def run(script, body, exe=True, timeout="2"):
    with tempfile.TemporaryDirectory() as d:
        fake = os.path.join(d, "systemctl")
        if exe:
            with open(fake, "w") as fh:
                fh.write("#!/bin/sh\n" + body)
            os.chmod(fake, stat.S_IRWXU)
        out = os.path.join(d, "out.prom")
        env = dict(os.environ, FAILED_UNITS_OUTPUT=out, SYSTEMCTL_BIN=fake, SYSTEMCTL_TIMEOUT=timeout)
        subprocess.run([sys.executable, "-I", script], env=env, check=True, timeout=30)
        with open(out) as fh:
            text = fh.read()
        return text, [f for f in os.listdir(d) if f.endswith(".tmp")]

def series(text):
    return sorted(ln for ln in text.splitlines() if ln.startswith("node_systemd_failed_unit{"))

def printer(text):
    return "cat <<'EOF_X'\n" + text + "EOF_X\n"

def cases(script):
    r = []
    t, tmp = run(script, printer(TWO))
    r.append(("two failed units: two series, backslash escaped, no temp file left", series(t) == [
        'node_systemd_failed_unit{unit="foo\\\\bar.service"} 1',
        'node_systemd_failed_unit{unit="systemd-networkd-wait-online.service"} 1']
        and SUCCESS + " 1" in t and not tmp))
    t, _ = run(script, "exit 0\n")
    r.append(("nothing failed: success 1, no series", series(t) == [] and SUCCESS + " 1" in t))
    t, _ = run(script, printer(BULLET))
    r.append(("a leading bullet is not the unit name", series(t) == ['node_systemd_failed_unit{unit="ssh.service"} 1']))
    t, _ = run(script, "echo a.service x\nexit 1\n")
    r.append(("systemctl exits 1: success 0, no series", series(t) == [] and SUCCESS + " 0" in t))
    t, _ = run(script, "", exe=False)
    r.append(("systemctl missing: success 0, no series", series(t) == [] and SUCCESS + " 0" in t))
    t, _ = run(script, "echo a.service x\nexec sleep 10\n", timeout="1")
    r.append(("systemctl hangs: success 0, no series", series(t) == [] and SUCCESS + " 0" in t))
    return r

MUTANTS = [
    ("non-zero exit is believed", "    if p.returncode != 0:\n        return None\n", ""),
    ("bullet kept as name", 'if f and f[0] in ("\\u25cf", "*", "x"):', "if False:"),
    ("label not escaped", 'return s.replace("\\\\", "\\\\\\\\").replace', "return s.replace"),
    ("failed call reads as clean", "    except (OSError, subprocess.SubprocessError):\n        return None",
     "    except (OSError, subprocess.SubprocessError):\n        return []"),
]

def main():
    res = cases(COLLECTOR)
    for n, ok in res:
        print(("OK   " if ok else "FAIL ") + n)
    if not all(ok for _, ok in res):
        return 1
    if "--no-mutants" in sys.argv:
        print("OK   all %d cases pass (mutants not run)" % len(res))
        return 0
    with open(COLLECTOR) as fh:
        src = fh.read()
    caught = 0
    with tempfile.TemporaryDirectory() as md:
        for i, (what, old, new) in enumerate(MUTANTS):
            if src.count(old) != 1:
                print("FAIL mutant %d (%s): anchor not exactly once" % (i + 1, what))
                continue
            p = os.path.join(md, "m%d.py" % i)
            with open(p, "w") as fh:
                fh.write(src.replace(old, new))
            bad = [n for n, ok in cases(p) if not ok]
            if bad:
                caught += 1
                print("OK   mutant %d (%s) caught by: %s" % (i + 1, what, bad[0]))
            else:
                print("FAIL mutant %d (%s) passed every case" % (i + 1, what))
    if caught != len(MUTANTS):
        return 1
    print("OK   all %d cases pass, %d of %d mutants caught" % (len(res), caught, len(MUTANTS)))
    return 0

if __name__ == "__main__":
    sys.exit(main())
