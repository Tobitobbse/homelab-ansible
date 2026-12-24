#!/usr/bin/env python3
# roles/node_exporter: node_exporter with textfile collectors for installed packages, failed units and certificate expiry. See the role's README.md.
import importlib.util
import os
import pwd
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
COLLECTOR = os.path.normpath(os.path.join(HERE, "..", "files", "node-exporter-failed-units.py"))

TWO = ("systemd-networkd-wait-online.service loaded failed failed Wait for Network to be Configured\n"
       "foo\\bar.service loaded failed failed A quoted one\n")
ME = pwd.getpwuid(os.getuid()).pw_name
USER_FAILED = ("mail-sync.service loaded failed failed Fetch new mail\n"
               "notes-index.service  loaded failed failed Index the notes\n"
               "photo-upload.service loaded failed failed Upload new photos\n")
BULLET = "● ssh.service loaded failed failed OpenBSD Secure Shell server\n"
SUCCESS = "node_systemd_failed_units_collector_success"

def run(script, body, exe=True, timeout="2", user=""):
    with tempfile.TemporaryDirectory() as d:
        fake = os.path.join(d, "systemctl")
        if exe:
            with open(fake, "w") as fh:
                fh.write("#!/bin/sh\n" + body)
            os.chmod(fake, stat.S_IRWXU)
        out = os.path.join(d, "out.prom")
        env = dict(os.environ, FAILED_UNITS_OUTPUT=out, SYSTEMCTL_BIN=fake, SYSTEMCTL_TIMEOUT=timeout, FAILED_UNITS_USER=user)
        env.pop("XDG_RUNTIME_DIR", None)
        subprocess.run([sys.executable, "-I", script], env=env, check=True, timeout=30)
        with open(out) as fh:
            text = fh.read()
        return text, [f for f in os.listdir(d) if f.endswith(".tmp")]

def series(text):
    return sorted(ln for ln in text.splitlines() if ln.startswith("node_systemd_failed_unit{"))

def printer(text):
    return "cat <<'EOF_X'\n" + text + "EOF_X\n"

def both(system, user_body):
    return ('case " $* " in *" --user "*)\n'
            '[ "$XDG_RUNTIME_DIR" = /run/user/%d ] || exit 1\n%s;;\n*)\n%s;;\nesac\n' % (os.getuid(), user_body, system))

def dropped_to(script):
    spec = importlib.util.spec_from_file_location("collector_under_test", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    seen = {}
    real_run, real_euid = subprocess.run, os.geteuid
    subprocess.run = lambda cmd, **kw: seen.update(kw) or subprocess.CompletedProcess(cmd, 0, "", "")
    os.geteuid = lambda: os.getuid() + 1
    try:
        mod.units(ME)
    finally:
        subprocess.run, os.geteuid = real_run, real_euid
    return seen.get("user"), seen.get("group"), seen.get("extra_groups")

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
    one_system = "echo ssh.service loaded failed failed x\n"
    t, _ = run(script, both(one_system, printer(USER_FAILED)), user=ME)
    r.append(("user units: three series with manager=user beside the system one, both collectors 1", series(t) == [
        'node_systemd_failed_unit{manager="user",unit="mail-sync.service"} 1',
        'node_systemd_failed_unit{manager="user",unit="notes-index.service"} 1',
        'node_systemd_failed_unit{manager="user",unit="photo-upload.service"} 1',
        'node_systemd_failed_unit{unit="ssh.service"} 1']
        and SUCCESS + " 1\n" in t and SUCCESS + '{manager="user"} 1\n' in t))
    t, _ = run(script, both(one_system, "echo a.service x\nexit 1\n"), user=ME)
    r.append(("user manager unreadable: its collector 0 and no user series, the system one unharmed",
              series(t) == ['node_systemd_failed_unit{unit="ssh.service"} 1']
              and SUCCESS + " 1\n" in t and SUCCESS + '{manager="user"} 0\n' in t))
    t, _ = run(script, "exit 0\n", user="no-such-account-here")
    r.append(("unknown account: user collector 0, never clean",
              SUCCESS + '{manager="user"} 0\n' in t and SUCCESS + " 1\n" in t))
    t, _ = run(script, printer(TWO))
    r.append(("no account configured: nothing about a user manager", 'manager=' not in t))
    r.append(("run as root: the query drops to the account, without supplementary groups",
              dropped_to(script) == (os.getuid(), pwd.getpwnam(ME).pw_gid, [])))
    return r

MUTANTS = [
    ("user query goes to the system manager", '            cmd.insert(1, "--user")\n', ""),
    ("runtime directory not set", 'XDG_RUNTIME_DIR="/run/user/%d" % account.pw_uid', 'UNUSED="%d" % account.pw_uid'),
    ("root asks as root", "                as_user.update(", "                dict().update("),
    ("user units not marked", "found.append(('manager=\"user\"', units(USER)))", "found.append(('', units(USER)))"),
    ("unreadable user manager reads as clean", "    except (KeyError, OSError, subprocess.SubprocessError):\n        return None",
     "    except (KeyError, OSError, subprocess.SubprocessError):\n        return []"),
    ("non-zero exit is believed", "    if p.returncode != 0:\n        return None\n", ""),
    ("bullet kept as name", 'if f and f[0] in ("\\u25cf", "*", "x"):', "if False:"),
    ("label not escaped", 'return s.replace("\\\\", "\\\\\\\\").replace', "return s.replace"),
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
