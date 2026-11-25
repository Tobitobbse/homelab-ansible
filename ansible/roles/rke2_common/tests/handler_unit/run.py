#!/usr/bin/env python3
# roles/rke2_common: node prerequisites for RKE2 and Longhorn, with kubelet thresholds checked before they are written. See the role's README.md.
import os, shutil, subprocess, sys, tempfile

try:
    import yaml
except ImportError:
    print("SKIP: PyYAML missing")
    sys.exit(77)
if shutil.which("ansible-playbook") is None:
    print("SKIP: ansible-playbook missing")
    sys.exit(77)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", ".."))
handlers = yaml.safe_load(open(f"{ROOT}/ansible/roles/rke2_common/handlers/main.yml"))
assert [h["name"] for h in handlers] == ["Look for the rke2 unit", "Restart rke2 service"], "handlers changed shape"
old = {k: v for k, v in handlers[1].items() if k != "when"}

def run(hs, swap=None):
    text = yaml.safe_dump(hs)
    if swap:
        text = text.replace("rke2-agent", swap)
    play = [{"hosts": "localhost", "connection": "local", "gather_facts": False, "vars": {"rke2_is_server": False},
             "tasks": [{"name": "config changed", "ansible.builtin.command": "true", "changed_when": True, "check_mode": False,
                        "notify": "Restart rke2 service"}],
             "handlers": yaml.safe_load(text)}]
    with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as f:
        yaml.safe_dump(play, f)
    try:
        return subprocess.run(["ansible-playbook", "--check", f.name], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, cwd=f"{ROOT}/ansible")
    finally:
        os.unlink(f.name)

a = run(handlers)
b = run([old])
c = run(handlers, swap="systemd-journald")
tail_c = c.stdout.split("RUNNING HANDLER [Restart rke2 service]")[-1]
cases = [
    ("unit missing, dry run: passes and skips",
     a.returncode == 0 and "skipping: [localhost]" in a.stdout.split("RUNNING HANDLER [Restart rke2 service]")[-1], a),
    ("mutant, old handler: fails", b.returncode != 0 and "Could not find the requested service" in b.stdout + b.stderr, b),
    ("unit present, dry run: restart not skipped",
     c.returncode == 0 and "RUNNING HANDLER [Restart rke2 service]" in c.stdout and "skipping: [localhost]" not in tail_c, c),
]
bad = 0
for name, ok, r in cases:
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        bad += 1
        print(r.stdout[-800:], r.stderr[-400:])
sys.exit(1 if bad else 0)
