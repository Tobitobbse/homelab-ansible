#!/usr/bin/env python3
# roles/pbs_verify_job: a Proxmox Backup Server verify job as code. See the role's README.md.
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROLE = HERE.parent
PLAN = ROLE / "files" / "verify_job_plan.py"
sys.path.insert(0, str(ROLE / "files"))
import verify_job_plan

JOB = {"id": "nightly-verify", "store": "tank", "schedule": "daily", "outdated-after": 60}
WANT = dict(JOB)
failures = []

def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(name)

def raises(text):
    try:
        verify_job_plan.plan(text, WANT)
    except (ValueError, KeyError):
        return True
    return False

p = verify_job_plan.plan(json.dumps([JOB]), WANT)
check("job equals the code -> none", p["action"] == "none" and p["args"] == [])
p = verify_job_plan.plan(json.dumps([dict(JOB, **{"outdated-after": "60", "ignore-verified": False, "comment": "x"})]), WANT)
check("string 60 and unmanaged keys -> none", p["action"] == "none")
p = verify_job_plan.plan(json.dumps([dict(JOB, schedule="mon 02:15")]), WANT)
check("other schedule -> update of that key only",
      p["action"] == "update" and p["args"] == ["verify-job", "update", "nightly-verify", "--schedule", "daily"], str(p))
p = verify_job_plan.plan("[]", WANT)
check("no job -> create with all three keys",
      p["action"] == "create" and p["args"][:3] == ["verify-job", "create", "nightly-verify"] and "--store" in p["args"]
      and "--schedule" in p["args"] and "--outdated-after" in p["args"], str(p))
p = verify_job_plan.plan(json.dumps([dict(JOB, id="other", store="x")]), WANT)
check("job with another id is ignored -> create", p["action"] == "create")
check("MUST FAIL: empty list output", raises(""))
check("MUST FAIL: not a list", raises("{}"))
check("MUST FAIL: broken JSON", raises("[{"))
check("MUST FAIL: two jobs with the id", raises(json.dumps([JOB, JOB])))
r = subprocess.run([sys.executable, "-I", str(PLAN)], input='{"current": "", "want": {}}', capture_output=True, text=True)
check("MUST FAIL: script exits 2 on unreadable input", r.returncode == 2, r.stderr)

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
st = os.environ["FAKE_STATE"]
a = sys.argv[1:]
jobs = json.load(open(st))
if os.environ.get("FAKE_EMPTY_LIST") and a[:2] == ["verify-job", "list"]:
    sys.exit(0)
if a[:2] == ["verify-job", "list"] and a[2:] == ["--output-format", "json"]:
    print(json.dumps(jobs)); sys.exit(0)
if a[:2] in (["verify-job", "create"], ["verify-job", "update"]):
    if os.environ.get("FAKE_NOOP_WRITE"):
        sys.exit(0)
    rest = a[3:]
    new = {k[2:]: v for k, v in zip(rest[::2], rest[1::2])}
    if "outdated-after" in new:
        new["outdated-after"] = int(new["outdated-after"])
    if a[1] == "create":
        jobs.append(dict(id=a[2], **new))
    else:
        [j for j in jobs if j["id"] == a[2]][0].update(new)
    json.dump(jobs, open(st, "w")); sys.exit(0)
sys.stderr.write("fake: unknown call %r\n" % a); sys.exit(1)
'''

def run(tmp, state, extra_env=None, check_mode=False):
    (tmp / "state.json").write_text(json.dumps(state))
    cmd = ["ansible-playbook", "-i", "localhost,", "-c", "local", str(tmp / "play.yml")]
    if check_mode:
        cmd.append("--check")
    env = dict(os.environ, PATH=f"{tmp / 'bin'}:{os.environ['PATH']}", FAKE_STATE=str(tmp / "state.json"),
               ANSIBLE_ROLES_PATH=str(ROLE.parent), ANSIBLE_HOME=str(tmp / "home"), ANSIBLE_LOCAL_TEMP=str(tmp / "tmp"),
               ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(tmp / "ansible.cfg"), **(extra_env or {}))
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=tmp)
    return r, json.loads((tmp / "state.json").read_text())

def changed(r):
    for line in r.stdout.splitlines():
        if "changed=" in line:
            return int(line.split("changed=")[1].split()[0])
    return -1

if shutil.which("ansible-playbook") is None:
    print("SKIP ansible-playbook not installed")
    sys.exit(77)

with tempfile.TemporaryDirectory() as t:
    tmp = pathlib.Path(t)
    (tmp / "bin").mkdir()
    (tmp / "bin" / "proxmox-backup-manager").write_text(FAKE)
    (tmp / "bin" / "proxmox-backup-manager").chmod(0o755)
    (tmp / "ansible.cfg").write_text("[defaults]\nlocalhost_warning = False\n")
    (tmp / "play.yml").write_text(
        "- hosts: localhost\n  gather_facts: false\n  become: false\n  roles: [pbs_verify_job]\n")

    r, s = run(tmp, [JOB], check_mode=True)
    check("role, job matches, --check: rc 0, nothing changed, says so",
          r.returncode == 0 and changed(r) == 0 and "a real run changes nothing" in r.stdout, r.stdout[-600:] + r.stderr[-300:])
    r, s = run(tmp, [JOB])
    check("role, job matches: changed=0", r.returncode == 0 and changed(r) == 0 and s == [JOB], r.stdout[-600:])

    drift = dict(JOB, schedule="tue 04:45", comment="keep me")
    r, s = run(tmp, [drift], check_mode=True)
    check("role, schedule drifted, --check: reports update (PLAY RECAP changed=1), writes nothing",
          r.returncode == 0 and s == [drift] and changed(r) == 1 and "update" in r.stdout and "daily" in r.stdout,
          f"rc={r.returncode} changed={changed(r)} state_kept={s == [drift]} | {r.stdout[-600:]} | stderr: {r.stderr[-400:]}")
    r, s = run(tmp, [drift])
    check("role, schedule drifted: fixed, comment kept, changed=1",
          r.returncode == 0 and changed(r) == 1 and s == [dict(drift, schedule="daily")], r.stdout[-600:] + str(s))
    r, s = run(tmp, s)
    check("role, second run: changed=0 (idempotent)", r.returncode == 0 and changed(r) == 0)

    r, s = run(tmp, [])
    check("role, job missing: created, changed=1",
          r.returncode == 0 and changed(r) == 1 and s == [JOB], r.stdout[-600:] + str(s))

    r, s = run(tmp, [], extra_env={"FAKE_EMPTY_LIST": "1"})
    check("MUST FAIL: list prints nothing -> run fails with that cause, nothing created",
          r.returncode != 0 and s == [] and "printed nothing" in r.stdout + r.stderr, r.stdout[-600:] + r.stderr[-300:])
    r, s = run(tmp, [drift], extra_env={"FAKE_NOOP_WRITE": "1"})
    check("MUST FAIL: update that changes nothing -> read-back assert fails with its message",
          r.returncode != 0 and s == [drift] and "still differs after the run" in r.stdout + r.stderr, r.stdout[-600:])

if failures:
    print(f"FAILED: {len(failures)} case(s): " + "; ".join(failures))
    sys.exit(1)
print("pbs_verify_job: all cases as expected")
