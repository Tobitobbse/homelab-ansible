#!/usr/bin/env python3
# roles/node_exporter: node_exporter with textfile collectors for installed packages, failed units and certificate expiry. See the role's README.md.
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROLE = os.path.normpath(os.path.join(HERE, ".."))
VERSION = "9.9.9"
UNIT = "ne-rehearsal-absent"

def build(root, mutate=None):
    shutil.copytree(ROLE, root + "/roles/node_exporter", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    for dirpath, _, names in os.walk(root + "/roles/node_exporter"):
        for n in names:
            p = os.path.join(dirpath, n)
            t = open(p).read()
            t = t.replace("/usr/local/bin", root + "/usr/local/bin").replace("/etc/systemd/system", root + "/etc/systemd/system")
            t = re.sub(r"(?m)^(\s+name: )node_exporter$", r"\g<1>" + UNIT, t)
            open(p, "w").write(t)
    if mutate:
        mutate(root + "/roles/node_exporter")
    os.makedirs(root + "/usr/local/bin")
    os.makedirs(root + "/etc/systemd/system")
    dl = root + "/dl/prometheus/node_exporter/releases/download/v%s" % VERSION
    os.makedirs(dl)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("node_exporter-%s.linux-amd64/node_exporter" % VERSION)
        data = b"#!/bin/sh\nexit 0\n"
        info.size, info.mode = len(data), 0o755
        tf.addfile(info, io.BytesIO(data))
    blob = buf.getvalue()
    open("%s/node_exporter-%s.linux-amd64.tar.gz" % (dl, VERSION), "wb").write(blob)
    sha = hashlib.sha256(blob).hexdigest()
    open(root + "/play.yml", "w").write("""---
- hosts: localhost
  connection: local
  gather_facts: true
  become: false
  vars:
    node_exporter_textfile_dir: %(root)s/textfile
    node_exporter_textfile_group: ne-rehearsal-group
    artifact_base_github: file://%(root)s/dl
    node_exporter_sha256sums: {"%(v)s": "%(sha)s"}
    node_exporter_version: "%(v)s"
  roles:
    - node_exporter
""" % dict(root=root, v=VERSION, sha=sha))
    return root + "/play.yml"

def run(root, extra=()):
    env = dict(os.environ, ANSIBLE_ROLES_PATH=root + "/roles", ANSIBLE_CONFIG="/dev/null",
               ANSIBLE_LOCAL_TEMP=root + "/tmp", ANSIBLE_REMOTE_TEMP=root + "/tmp",
               ANSIBLE_HOME=root + "/home", ANSIBLE_RETRY_FILES_ENABLED="false", ANSIBLE_NOCOLOR="1")
    for k in [k for k in env if k.startswith("ANSIBLE_") and k not in (
            "ANSIBLE_ROLES_PATH", "ANSIBLE_CONFIG", "ANSIBLE_LOCAL_TEMP", "ANSIBLE_REMOTE_TEMP", "ANSIBLE_HOME",
            "ANSIBLE_RETRY_FILES_ENABLED", "ANSIBLE_NOCOLOR")]:
        del env[k]
    os.makedirs(root + "/tmp", exist_ok=True)
    open(root + "/ansible.cfg", "w").write("[defaults]\nhost_key_checking = False\n")
    env["ANSIBLE_CONFIG"] = root + "/ansible.cfg"
    p = subprocess.run(["ansible-playbook", "-i", "localhost,", "--check", "--diff", root + "/play.yml", *extra],
                       env=env, capture_output=True, text=True, cwd=root, timeout=300)
    return p.returncode, p.stdout + p.stderr

def mut_unpack(role):
    p = role + "/tasks/main.yml"
    t = open(p).read()
    new = t.replace("    - _ne_install | bool\n    - not ansible_check_mode\n  ansible.builtin.unarchive", "    - _ne_install | bool\n  ansible.builtin.unarchive")
    assert new != t, "mutant anchor (unpack guard) missing"
    open(p, "w").write(new)

def mut_enable(role):
    p = role + "/tasks/main.yml"
    t = open(p).read()
    new = t.replace("    daemon_reload: true\n  when: not ansible_check_mode or _ne_unit_stat.stat.exists\n\n- name: Apply a pending", "    daemon_reload: true\n\n- name: Apply a pending")
    assert new != t, "mutant anchor (enable guard) missing"
    open(p, "w").write(new)

def mut_handler(role):
    p = role + "/handlers/main.yml"
    t = open(p).read()
    new = t.replace("    daemon_reload: true\n  when: not ansible_check_mode or _ne_unit_stat.stat.exists\n", "    daemon_reload: true\n", 1)
    assert new != t, "mutant anchor (handler guard) missing"
    open(p, "w").write(new)

def main():
    if not shutil.which("ansible-playbook"):
        print("SKIP ansible-playbook not found")
        return 77
    bad = 0

    def report(ok, name, why=""):
        nonlocal bad
        print(("OK   " if ok else "FAIL ") + name + ("" if ok else "\n       " + why[-700:].replace("\n", "\n       ")))
        bad += 0 if ok else 1

    with tempfile.TemporaryDirectory() as root:
        build(root)
        rc, out = run(root)
        recap = re.search(r"failed=(\d+)", out)
        report(rc == 0 and recap and recap.group(1) == "0", "1 the real role: --check on a host without an exporter ends with failed=0", out)
        report("did not unpack" in out or "the dry run does neither" in out, "1b the dry run says that it did not unpack", out)
        report(re.search(r"TASK \[node_exporter : Unpack node_exporter\][^\n]*\n(?:skipping|ok)", out) is not None
               and not os.path.exists(root + "/usr/local/bin/node_exporter"), "1c nothing was unpacked or installed", out)
        report(re.search(r"TASK \[node_exporter : Enable and start node_exporter\][^\n]*\nskipping", out) is not None
               and re.search(r"TASK \[node_exporter : Check that the metrics endpoint answers\][^\n]*\nskipping", out) is not None,
               "1d Enable-and-start and the endpoint check are skipped, not failed", out)
    for label, fn, expect in (("2 MUTANT without the Unpack guard", mut_unpack, "Source .* does not exist"),
                              ("3 MUTANT without the Enable-and-start guard", mut_enable, "Could not find the requested service"),
                              ("4 MUTANT without the handler guard", mut_handler, "Could not find the requested service")):
        with tempfile.TemporaryDirectory() as root:
            build(root, mutate=fn)
            rc, out = run(root)
            report(rc != 0 and re.search(expect, out) is not None,
                   label + ": the dry run FAILS for the reason the guard prevents (so case 1 sees the guard)", out)
    with tempfile.TemporaryDirectory() as root:
        build(root)
        rc, out = run(root, extra=("-e", "node_exporter_version=9.9.8"))
        report(rc != 0 and "no entry in" in out, "5 a version without a pinned checksum is refused", out)
    if bad:
        print("FAIL %d case(s) failed" % bad)
        return 1
    print("OK   all cases pass: the dry run of node_exporter gets through on a host without an exporter, 3 mutants and the unpinned version caught")
    return 0

if __name__ == "__main__":
    sys.exit(main())
