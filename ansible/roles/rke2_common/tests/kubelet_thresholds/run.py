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
tasks = yaml.safe_load(open(f"{ROOT}/ansible/roles/rke2_common/tasks/main.yml"))
task = next(t for t in tasks if t.get("name", "").startswith("Refuse kubelet disk thresholds"))
defaults = yaml.safe_load(open(f"{ROOT}/ansible/roles/rke2_common/defaults/main.yml"))
keys = ["rke2_image_gc_high_percent", "rke2_image_gc_low_percent", "rke2_eviction_hard_nodefs",
        "rke2_eviction_hard_nodefs_inodes", "rke2_eviction_minimum_reclaim"]
base = {k: defaults[k] for k in keys}
cases = [
    ("defaults", {}, True),
    ("low == high", {"rke2_image_gc_low_percent": base["rke2_image_gc_high_percent"]}, False),
    ("low > high", {"rke2_image_gc_low_percent": base["rke2_image_gc_high_percent"] + 1}, False),
    ("low 0", {"rke2_image_gc_low_percent": 0}, False),
    ("high above eviction line (90)", {"rke2_image_gc_high_percent": 90, "rke2_image_gc_low_percent": base["rke2_image_gc_low_percent"]}, False),
    ("high 89 just under the 90 line", {"rke2_image_gc_high_percent": 89, "rke2_image_gc_low_percent": base["rke2_image_gc_low_percent"]}, True),
    ("eviction threshold without %", {"rke2_eviction_hard_nodefs": "10"}, False),
    ("eviction 20% pulls the line to 80, below the default high mark", {"rke2_eviction_hard_nodefs": "20%"}, False),
    ("high 101", {"rke2_image_gc_high_percent": 101}, False),
    ("inode threshold without % (a bare 5 is read as bytes)", {"rke2_eviction_hard_nodefs_inodes": "5"}, False),
    ("minimum reclaim without % (a bare 10 is read as bytes)", {"rke2_eviction_minimum_reclaim": "10"}, False),
]
bad = 0
for name, over, expect_ok in cases:
    play = [{"hosts": "localhost", "connection": "local", "gather_facts": False,
             "vars": {**base, **over}, "tasks": [task]}]
    with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as f:
        yaml.safe_dump(play, f)
    r = subprocess.run(["ansible-playbook", f.name], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, cwd=f"{ROOT}/ansible")
    os.unlink(f.name)
    ok = r.returncode == 0
    verdict = "ok " if ok == expect_ok else "WRONG"
    if ok != expect_ok:
        bad += 1
    print(f"{verdict} {name}: asserted {'pass' if ok else 'fail'} (expected {'pass' if expect_ok else 'fail'})")
print("FAILED" if bad else "OK all cases as expected")
sys.exit(1 if bad else 0)
