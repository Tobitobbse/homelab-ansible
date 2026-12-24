#!/usr/bin/env python3
# roles/rke2_common: node prerequisites for RKE2 and Longhorn, with kubelet thresholds checked before they are written. See the role's README.md.
import os, re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

try:
    import yaml
except ImportError:
    print("SKIP: PyYAML missing")
    sys.exit(77)
if shutil.which("ansible-playbook") is None:
    print("SKIP: ansible-playbook missing")
    sys.exit(77)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".."))
ROLES = f"{ROOT}/ansible/roles"
HANDLERS = open(f"{ROLES}/rke2_common/handlers/main.yml").read()
REAL = ("Refuse an unknown rke2_restart", "Ask for the restart if rke2 hangs in its start")
APT = "linux-image-9.9.0-8-generic\nlinux-base\n"
bad = 0

def tasks(role):
    return yaml.safe_load(open(f"{ROLES}/{role}/tasks/main.yml"))

TASKS = yaml.safe_dump([t for t in tasks("rke2_common") if t["name"] in REAL], width=1000, sort_keys=False)

def world(tmp, swap=("", ""), unit=True, state="active", changed=True):
    os.makedirs(f"{tmp}/bin")
    os.makedirs(f"{tmp}/run")
    open(f"{tmp}/ansible.cfg", "w").write("[defaults]\n")
    me = yaml.safe_dump({"owner": os.getuid(), "group": os.getgid()})
    for role in ("rke2_common", "rke2_server", "rke2_agent"):
        for part in ("defaults", "meta"):
            if os.path.isdir(f"{ROLES}/{role}/{part}"):
                shutil.copytree(f"{ROLES}/{role}/{part}", f"{tmp}/roles/{role}/{part}")
        stand_in = yaml.safe_load(TASKS.replace(*swap)) if role == "rke2_common" else []
        stand_in += [{"name": "config changed", "ansible.builtin.command": "true", "changed_when": changed, "check_mode": False,
                      "notify": n} for n in sorted({t["notify"] for t in tasks(role) if "notify" in t})]
        os.makedirs(f"{tmp}/roles/{role}/tasks")
        yaml.safe_dump(stand_in, open(f"{tmp}/roles/{role}/tasks/main.yml", "w"))
    text = HANDLERS.replace(*swap).replace("/var/run", f"{tmp}/run").replace("owner: root\n    group: root", me.strip().replace("\n", "\n    "))
    os.makedirs(f"{tmp}/roles/rke2_common/handlers")
    open(f"{tmp}/roles/rke2_common/handlers/main.yml", "w").write(text)
    with open(f"{tmp}/bin/systemctl", "w") as f:
        f.write(f"""#!/bin/sh
case "$1" in
  cat) exit {0 if unit else 1} ;;
  restart|start|stop) echo "$1 $2" >> {tmp}/calls ;;
  show) printf 'LoadState={"loaded" if unit else "not-found"}\\nActiveState={state if unit else "inactive"}\\nId=%s\\n' "$2" ;;
  is-active) echo {state if unit else "inactive"}; exit {0 if unit and state == "active" else 3} ;;
  *) exit {0 if unit else 4} ;;
esac
""")
    os.chmod(f"{tmp}/bin/systemctl", 0o755)

def play(tmp, role, *args):
    yaml.safe_dump([{"hosts": "localhost", "connection": "local", "gather_facts": False, "roles": [role]}], open(f"{tmp}/play.yml", "w"))
    return subprocess.run(["ansible-playbook", "-i", "localhost,", "play.yml", *args], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, cwd=tmp, env={**os.environ, "PATH": f"{tmp}/bin:{os.environ['PATH']}",
                                                                  "ANSIBLE_CONFIG": f"{tmp}/ansible.cfg", "ANSIBLE_LOCAL_TEMP": f"{tmp}/a",
                                                                  "ANSIBLE_REMOTE_TEMP": f"{tmp}/a"})

def read(path):
    return open(path).read() if os.path.exists(path) else None

def scenario(role="rke2_agent", args=(), runs=1, apt=False, **kw):
    with tempfile.TemporaryDirectory() as tmp:
        world(tmp, **kw)
        if apt:
            open(f"{tmp}/run/reboot-required", "w").write("apt\n")
            open(f"{tmp}/run/reboot-required.pkgs", "w").write(APT)
        for _ in range(runs):
            r = play(tmp, role, *args)
        return (r.returncode, (read(f"{tmp}/calls") or "").split("\n")[:-1], read(f"{tmp}/run/reboot-required"),
                read(f"{tmp}/run/reboot-required.pkgs"), r.stdout + r.stderr)

def check(name, ok, detail=""):
    global bad
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        bad += 1
        print(str(detail)[-1500:])

LATER = ("-e", "rke2_restart=with_reboot")
MARK = "*** System restart required ***\n"
CASES = {
    "now, agent: one restart of rke2-agent for two changed files, no mark":
        (dict(), lambda s: s[:4] == (0, ["restart rke2-agent"], None, None)),
    "now, server: one restart of rke2-server, no mark":
        (dict(role="rke2_server"), lambda s: s[:4] == (0, ["restart rke2-server"], None, None)),
    "with_reboot, server: no restart, mark and reason written":
        (dict(role="rke2_server", args=LATER), lambda s: s[:4] == (0, [], MARK, "rke2-config\n")),
    "with_reboot twice, next to apt's lines: one reason, apt's mark kept":
        (dict(args=LATER, runs=2, apt=True), lambda s: s[:4] == (0, [], "apt\n", APT + "rke2-config\n")),
    "with_reboot --check: writes nothing, restarts nothing":
        (dict(args=(*LATER, "--check")), lambda s: s[:4] == (0, [], None, None)),
    "now --check with the unit: restart announced, not done":
        (dict(args=("--check",)), lambda s: s[:4] == (0, [], None, None) and
         re.search(r"RUNNING HANDLER \[\S* ?:? ?Restart rke2 service\] \**\s*changed", s[4])),
    "unit missing, --check: passes":
        (dict(args=("--check",), unit=False), lambda s: s[:4] == (0, [], None, None)),
    "unit missing, real run: fails, also with_reboot, no mark":
        (dict(args=LATER, unit=False), lambda s: s[0] != 0 and s[2:4] == (None, None) and "Could not find the requested service" in s[4]),
    "unknown value: refused before anything":
        (dict(args=("-e", "rke2_restart=with-reboot"), state="activating"), lambda s: s[0] != 0 and s[1:4] == ([], None, None) and "allowed are" in s[4]),
    "now, nothing changed, rke2 hangs in its start: restarted":
        (dict(role="rke2_server", state="activating", changed=False), lambda s: s[:4] == (0, ["restart rke2-server"], None, None)),
    "now, nothing changed, rke2 runs: left alone":
        (dict(role="rke2_server", changed=False), lambda s: s[:4] == (0, [], None, None)),
    "with_reboot, nothing changed, rke2 hangs in its start: left alone, no mark":
        (dict(role="rke2_server", args=LATER, state="activating", changed=False), lambda s: s[:4] == (0, [], None, None)),
}
pool = ThreadPoolExecutor(3)
for name, s in zip(CASES, pool.map(lambda c: scenario(**c[0]), CASES.values())):
    check(name, CASES[name][1](s), s)

MUTANTS = {
    "with_reboot restarts anyway": ("rke2_restart != 'with_reboot' or _rke2_unit.rc != 0", "true",
                                    "with_reboot, server: no restart, mark and reason written"),
    "now restarts nothing": ("rke2_restart != 'with_reboot' or _rke2_unit.rc != 0", "_rke2_unit.rc != 0",
                             "now, agent: one restart of rke2-agent for two changed files, no mark"),
    "the server's topic is not heard": ("Restart rke2-server, ", "", "now, server: one restart of rke2-server, no mark"),
    "apt's mark overwritten": ("force: false", "force: true", "with_reboot twice, next to apt's lines: one reason, apt's mark kept"),
    "reason appended on every run": ("""ansible.builtin.lineinfile:
    path: /var/run/reboot-required.pkgs
    line: rke2-config
    create: true
    owner: root
    group: root
    mode: "0644"
""", """ansible.builtin.shell: echo rke2-config >> /var/run/reboot-required.pkgs
""", "with_reboot twice, next to apt's lines: one reason, apt's mark kept"),
    "dry run without the unit restarts": ("not (ansible_check_mode and _rke2_unit.rc != 0)", "true", "unit missing, --check: passes"),
    "missing unit is only marked": ("rke2_restart != 'with_reboot' or _rke2_unit.rc != 0", "rke2_restart != 'with_reboot'",
                                    "unit missing, real run: fails, also with_reboot, no mark"),
    "a hanging start is not noticed": ("== 'activating'", "== 'x'", "now, nothing changed, rke2 hangs in its start: restarted"),
    "a running rke2 is restarted on every run": ("== 'activating'", "!= 'x'", "now, nothing changed, rke2 runs: left alone"),
    "with_reboot restarts a hanging start": ("when: rke2_restart == 'now'", "when: true",
                                             "with_reboot, nothing changed, rke2 hangs in its start: left alone, no mark"),
}
runs = pool.map(lambda m: scenario(swap=m[:2], **CASES[m[2]][0]), MUTANTS.values())
for (name, (old, _, case)), s in zip(MUTANTS.items(), runs):
    check(f"mutant noticed: {name}", old in HANDLERS + TASKS and "config changed]" in s[4] and not CASES[case][1](s), s)

sys.exit(1 if bad else 0)
