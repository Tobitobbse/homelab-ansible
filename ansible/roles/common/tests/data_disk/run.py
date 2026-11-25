#!/usr/bin/env python3
# roles/common: base setup of an Ubuntu VM: disk growth, a data disk found by its stable id, sshd hardening with guards. See the role's README.md.
import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROLE = HERE.parent.parent
NEW = ROLE / "tasks" / "data_disk.yml"
MOUNT = ROLE / "tasks" / "data_disk_mount.yml"
MOUNT_TASKS = ("Create the data disk mount point", "Mount the data disk (persistent via /etc/fstab)")
OLD = HERE / "fixtures" / "pre-fix.yml"
PLAY = HERE / "play.yml"

MIB = 1 << 20
SIZE = 64 * MIB
LABEL = "data"
BY_ID = "scsi-0QEMU_QEMU_HARDDISK_drive-scsi1"
WRITERS = ("parted", "mkfs.ext4", "mkfs.xfs")

VERSION = {"if_args": ["--version"], "rc": 0,
           "stdout": "blkid from util-linux 2.99.0  (libblkid 2.99.0, 01-Jan-2000)\n"}
SIGNATURE = "DEVNAME={dev}\nPTUUID=00000000-0000-4000-8000-000000000001\nPTTYPE=gpt\n"
SIGNATURE_LVM = "DEVNAME={dev}\nUUID=Xk3dVa-1111-2222-3333-4444-5555-abcdef\nTYPE=LVM2_member\nUSAGE=raid\n"

def blkid(rc, stdout="", stderr=""):
    return [VERSION, {"rc": rc, "stdout": stdout, "stderr": stderr}]

def lsblk(**over):
    d = {"name": "sdb", "type": "disk", "size": SIZE, "fstype": None, "pttype": None,
         "mountpoints": [None], "tran": None, "vendor": "QEMU    ", "model": "QEMU HARDDISK   ",
         "serial": "drive-scsi1"}
    d.update(over)
    return [{"rc": 0, "stdout": json.dumps({"blockdevices": [d]}, indent=3) + "\n"}]

IO_ERROR_CMP = [{"rc": 2, "stderr": "cmp: {dev}: Input/output error\n"}]

FORMAT = ["parted mklabel", "parted mkpart", "mkfs.ext4"]
FORMAT_XFS = ["parted mklabel", "parted mkpart", "mkfs.xfs"]
CASES = [
    dict(name="A-empty", stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="empty", writes=FORMAT,
                     reason=r"blkid -p found nothing .* read as zeros",
                     reads=["blkid --version", "blkid -p", "lsblk", "cmp", "cmp"]),
         old_writes=FORMAT),
    dict(name="B-signature", stubs={"blkid": blkid(0, SIGNATURE), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="signature", writes=[], reason=r"PTTYPE=gpt",
                     reads=["blkid --version", "blkid -p", "lsblk"], not_called=["cmp"]),
         old_writes=[]),
    dict(name="C-blkid-exit-4", stubs={"blkid": blkid(4), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"exit 4",
                     task="Refuse to write to a data disk", not_called=["lsblk", "cmp"]),
         old_writes=FORMAT),
    dict(name="D-ambivalent-exit-8",
         stubs={"blkid": blkid(8, stderr="blkid: {dev}: ambivalent result (probably more filesystems on the device, use wipefs(8) to see more details)\n"),
                "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"exit 8: ambivalent",
                     task="Refuse to write to a data disk"),
         old_writes=FORMAT),
    dict(name="E-open-error-exit-2", stubs={"blkid": blkid(2, stderr="blkid: error: {dev}: Input/output error\n"),
                                            "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"exit 2 with an error: .*Input/output error",
                     task="Refuse to write to a data disk", not_called=["lsblk", "cmp"]),
         old_writes=FORMAT),
    dict(name="F-silent-read-error", stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": IO_ERROR_CMP}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"first .* not proven zero: cmp rc 2 .*Input/output error",
                     task="Refuse to write to a data disk"),
         old_writes=FORMAT),
    dict(name="F2-unreadable-device", stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device="unreadable",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"not proven zero: cmp rc 2 .*Permission denied",
                     task="Refuse to write to a data disk"),
         old_writes=FORMAT),
    dict(name="G-partition-mounted",
         stubs={"blkid": blkid(2), "cmp": "real",
                "lsblk": lsblk(children=[{"name": "sdb1", "type": "part", "size": SIZE - MIB, "fstype": "ext4",
                                          "pttype": None, "mountpoints": ["/var/lib/longhorn"]}])},
         device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"partitions or holders under it: sdb1",
                     task="Refuse to write to a data disk", not_called=["cmp"]),
         old_writes=FORMAT),
    dict(name="H-nonzero-head", stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device=("byte", 511),
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"first .* not proven zero: cmp rc 1 .*differ",
                     task="Refuse to write to a data disk"),
         old_writes=FORMAT),
    dict(name="H2-nonzero-tail", stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device=("byte", SIZE - 4096),
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"last .* not proven zero: cmp rc 1 .*differ",
                     task="Refuse to write to a data disk"),
         old_writes=FORMAT),
    dict(name="I-blkid-missing", stubs={"blkid": None, "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"blkid did not run",
                     task="Refuse to write to a data disk", not_called=["lsblk", "cmp"]),
         old_writes=FORMAT),
    dict(name="J-blkid-exit-1", stubs={"blkid": blkid(1, stderr="blkid: invalid option -- 'p'\n"), "lsblk": lsblk(), "cmp": "real"},
         device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"exit 1: it rejected its arguments",
                     task="Refuse to write to a data disk"),
         old_writes=FORMAT),
    dict(name="K-no-device", stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device="absent",
         expect=dict(outcome="ok", verdict="absent", writes=[], not_called=["blkid", "lsblk", "cmp"]),
         old_writes=[]),
    dict(name="L-longhorn-iscsi-volume", stubs={"blkid": blkid(2), "cmp": "real",
                                               "lsblk": lsblk(tran="iscsi", vendor="IET     ", model="VIRTUAL-DISK    ")},
         device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"not the own virtual disk of the VM: transport iscsi, vendor IET",
                     task="Refuse to write to a data disk", not_called=["cmp"]),
         old_writes=FORMAT),
    dict(name="M-lsblk-missing", stubs={"blkid": blkid(2), "lsblk": None, "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"lsblk did not answer: rc 2",
                     task="Refuse to write to a data disk", not_called=["cmp"]),
         old_writes=FORMAT),
    dict(name="N-parted-fails", stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real",
                                      "parted": [{"rc": 1, "stderr": "Error: Could not stat device - No such file or directory.\n"}]},
         device="zeros",
         expect=dict(outcome="failed", verdict="empty", writes=["parted mklabel"], task="Create GPT partition table"),
         old_writes=["parted mklabel"]),
    dict(name="P-blkid-exit-0-silent", stubs={"blkid": blkid(0), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"exit 0 but printed nothing",
                     task="Refuse to write to a data disk"),
         old_writes=[]),
    dict(name="S-too-small", stubs={"blkid": blkid(2), "lsblk": lsblk(size=8 * MIB), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"smaller than two read windows",
                     task="Refuse to write to a data disk", not_called=["cmp"]),
         old_writes=FORMAT),
    dict(name="Q-format-off-empty", vars={"common_data_disk_format": False},
         stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="empty", writes=[], reason=r"blkid -p found nothing .* read as zeros",
                     reads=["blkid --version", "blkid -p", "lsblk", "cmp", "cmp"])),
    dict(name="Q2-format-off-nonzero-head", vars={"common_data_disk_format": False},
         stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device=("byte", 511),
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"first .* not proven zero: cmp rc 1 .*differ",
                     task="Refuse to write to a data disk")),
    dict(name="Q3-format-off-signature", vars={"common_data_disk_format": False},
         stubs={"blkid": blkid(0, SIGNATURE), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="signature", writes=[], reason=r"PTTYPE=gpt", not_called=["cmp"])),
    dict(name="R-log-disk-at-sdb-empty", stubs={"blkid": blkid(2), "lsblk": lsblk(serial="logdisk-a"), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"serial is logdisk-a: that is the /var/log disk of a VM",
                     task="Refuse to write to a data disk", not_called=["cmp"]),
         old_writes=FORMAT),
    dict(name="R2-log-disk-at-sdb-with-lvm", stubs={"blkid": blkid(0, SIGNATURE_LVM), "lsblk": lsblk(serial="logdisk-a"), "cmp": "real"},
         device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"serial is logdisk-a: that is the /var/log disk of a VM",
                     task="Refuse to write to a data disk", not_called=["cmp"]),
         old_writes=[]),
    dict(name="R3-another-disk-empty", stubs={"blkid": blkid(2), "lsblk": lsblk(serial="drive-scsi2"), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"serial is drive-scsi2, this host's data disk has drive-scsi1",
                     task="Refuse to write to a data disk", not_called=["cmp"]),
         old_writes=FORMAT),
    dict(name="R4-no-serial-reported", stubs={"blkid": blkid(2), "lsblk": lsblk(serial=None), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"reports no serial",
                     task="Refuse to write to a data disk", not_called=["cmp"]),
         old_writes=FORMAT),
    dict(name="R5-worker-by-id-link-empty", link=True, stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="empty", writes=FORMAT, reason=r"blkid -p found nothing .* read as zeros",
                     reads=["blkid --version", "blkid -p", "lsblk", "cmp", "cmp"]),
         old_writes=FORMAT),
    dict(name="X1-xfs-empty", link=True, vars={"common_data_disk_fstype": "xfs"},
         stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="empty", writes=FORMAT_XFS, reason=r"blkid -p found nothing .* read as zeros",
                     reads=["blkid --version", "blkid -p", "lsblk", "cmp", "cmp"])),
    dict(name="X2-xfs-empty-without-mkfs-xfs", link=True, vars={"common_data_disk_fstype": "xfs"},
         stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real", "mkfs.xfs": None}, device="zeros",
         expect=dict(outcome="failed", verdict="empty", writes=[], reason=r"mkfs\.xfs\s+is not installed.*NOTHING was written",
                     task="Refuse to partition a disk that cannot be formatted as XFS")),
    dict(name="X3-xfs-host-disk-with-signature", link=True, vars={"common_data_disk_fstype": "xfs"},
         stubs={"blkid": blkid(0, SIGNATURE), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="signature", writes=[], reason=r"PTTYPE=gpt",
                     reads=["blkid --version", "blkid -p", "lsblk"], not_called=["cmp"])),
    dict(name="X4-unknown-file-system", link=True, vars={"common_data_disk_fstype": "btrfs"},
         stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict=None, writes=[], reason=r"formats ext4 or xfs\. Nothing was read or written",
                     task="Refuse a file system this role does not format", reads=[])),
    dict(name="R6-worker-by-id-link-longhorn-disk", link=True,
         stubs={"blkid": blkid(0, SIGNATURE), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="signature", writes=[], reason=r"PTTYPE=gpt",
                     reads=["blkid --version", "blkid -p", "lsblk"], not_called=["cmp"]),
         old_writes=[]),
    dict(name="R7-by-id-link-to-the-log-disk", link=True, stubs={"blkid": blkid(2), "lsblk": lsblk(serial="logdisk-a"), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"that is the /var/log disk of a VM",
                     task="Refuse to write to a data disk", not_called=["cmp"])),
    dict(name="R8-log-volume-call-own-disk", vars={"common_data_disk_format": False, "common_data_disk_serial": "logdisk-a"},
         stubs={"blkid": blkid(2), "lsblk": lsblk(serial="logdisk-a"), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="empty", writes=[], reason=r"blkid -p found nothing .* read as zeros",
                     reads=["blkid --version", "blkid -p", "lsblk", "cmp", "cmp"])),
    dict(name="R9-log-volume-call-names-the-data-disk", vars={"common_data_disk_format": False, "common_data_disk_serial": "logdisk-a"},
         stubs={"blkid": blkid(2), "lsblk": lsblk(serial="drive-scsi1"), "cmp": "real"}, device="zeros",
         expect=dict(outcome="failed", verdict="refuse", writes=[], reason=r"serial is drive-scsi1, this host's data disk has logdisk-a",
                     task="Refuse to write to a data disk", not_called=["cmp"])),
    dict(name="MA-mount-runs-for-the-data-disk", check=True, mount=True, link=True,
         stubs={"blkid": blkid(0, SIGNATURE), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="signature", writes=[], mount="ran")),
    dict(name="MB-mount-skips-a-vm-without-scsi1", check=True, mount=True, device_name="absent-link",
         stubs={"blkid": blkid(2), "lsblk": lsblk(serial="logdisk-a"), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="absent", writes=[], mount="skipped")),
    dict(name="MC-mount-skips-the-log-disk-at-sdb", check=True, mount=True,
         stubs={"blkid": blkid(0, SIGNATURE_LVM), "lsblk": lsblk(serial="logdisk-a"), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="refuse", writes=[], mount="skipped")),
    dict(name="CA-check-empty", check=True, stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="empty", writes=[], report=r"a real run would FORMAT it",
                     reads=["blkid --version", "blkid -p", "lsblk", "cmp", "cmp"])),
    dict(name="CB-check-ambivalent", check=True, stubs={"blkid": blkid(8, stderr="blkid: {dev}: ambivalent result\n"),
                                                        "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="refuse", writes=[], report=r"a real run would REFUSE and stop before any write \(blkid exit 8")),
    dict(name="CD-check-format-off", check=True, vars={"common_data_disk_format": False},
         stubs={"blkid": blkid(2), "lsblk": lsblk(), "cmp": "real"}, device="zeros",
         expect=dict(outcome="ok", verdict="empty", writes=[], report=r"a real run would leave it to the caller, which writes \(common_data_disk_format is false",
                     reads=["blkid --version", "blkid -p", "lsblk", "cmp", "cmp"])),
    dict(name="CC-check-signature", check=True, stubs={"blkid": blkid(0, SIGNATURE), "lsblk": lsblk(), "cmp": "real"},
         device="zeros",
         expect=dict(outcome="ok", verdict="signature", writes=[], report=r"a real run would leave it alone \(blkid exit 0 with a signature")),
]

ID_COND = r"_data_disk_blkid_says in \['signature', 'nothing'\] and _data_disk_identity_problems != ''"
MUTANTS = [
    dict(name="identity: the serial is never held against the disk (verdict and reason)",
         edits=[("data_disk.yml", ID_COND, "false", 2)],
         bite=["R-log-disk-at-sdb-empty", "R2-log-disk-at-sdb-with-lvm", "R3-another-disk-empty", "R4-no-serial-reported",
               "R7-by-id-link-to-the-log-disk", "R9-log-volume-call-names-the-data-disk"]),
    dict(name="identity: only a disk that looks empty is held to its serial (a signature passes)",
         edits=[("data_disk.yml", ID_COND, "_data_disk_blkid_says == 'nothing' and _data_disk_identity_problems != ''", 2)],
         bite=["R2-log-disk-at-sdb-with-lvm"]),
    dict(name="identity: lsblk is read only for a disk that looks empty (the serial of a signature disk is never asked)",
         edits=[("data_disk.yml", r"when: _data_disk_blkid_says in \['nothing', 'signature'\]", "when: _data_disk_blkid_says == 'nothing'", 1)],
         bite=["B-signature", "R6-worker-by-id-link-longhorn-disk"]),
    dict(name="identity: a logdisk- serial is just 'another serial' (no message of its own)",
         edits=[("data_disk.yml", r"s\.startswith\('logdisk-'\) and not common_data_disk_serial\.startswith\('logdisk-'\)", "false", 1)],
         bite=["R-log-disk-at-sdb-empty", "R7-by-id-link-to-the-log-disk"]),
    dict(name="identity: a disk that reports no serial is accepted as 'another serial' only (no refusal of its own)",
         edits=[("data_disk.yml", r"\{%- elif s == '' -%\}", "{%- elif false -%}", 1)],
         bite=["R4-no-serial-reported"]),
    dict(name="node: mkfs.ext4 acts on the link name plus 1 (...drive-scsi11)",
         edits=[("data_disk.yml", r'"\{\{ _data_disk_node \}\}1"', '"{{ common_data_disk_device }}1"', 2)],
         bite=["R5-worker-by-id-link-empty", "X1-xfs-empty"]),
    dict(name="node: parted acts on the link name, the proof on the node",
         edits=[("data_disk.yml", r'parted, -s, "\{\{ _data_disk_node \}\}"', 'parted, -s, "{{ common_data_disk_device }}"', 2)],
         bite=["R5-worker-by-id-link-empty"]),
    dict(name="xfs: the XFS write never runs (the disk would stay without a file system)",
         edits=[("data_disk.yml", r"(?s)(Format the data partition as XFS.*?)- common_data_disk_fstype == 'xfs'", r"\1- false", 1)],
         bite=["X1-xfs-empty"]),
    dict(name="xfs: the ext4 write ignores the file system setting (both would run)",
         edits=[("data_disk.yml", r"    - common_data_disk_fstype == 'ext4'\n", "", 1)],
         bite=["X1-xfs-empty"]),
    dict(name="xfs: partitioning does not wait for the proof that mkfs.xfs exists",
         edits=[("data_disk.yml", r"    - not ansible_check_mode\n    - _data_disk_verdict == 'empty'\n    - common_data_disk_format \| bool\n    - common_data_disk_fstype == 'xfs'\n",
                 "    - false\n", 1)],
         bite=["X2-xfs-empty-without-mkfs-xfs"]),
    dict(name="xfs: an unknown file system is not refused before the disk is read",
         edits=[("data_disk.yml", r"that: common_data_disk_fstype in \['ext4', 'xfs'\]", "that: true", 1)],
         bite=["X4-unknown-file-system"]),
    dict(name="mount: the tasks run on 'the device exists' alone, whatever the verdict says",
         edits=[("data_disk_mount.yml", r"- _data_disk_verdict in \['empty', 'signature'\]", "- true", 2)],
         bite=["MC-mount-skips-the-log-disk-at-sdb"]),
]

STUB = r'''#!/usr/bin/python3
import json, os, sys
CASE = {case!r}
TOOL = {tool!r}
with open(os.path.join(CASE, "calls.log"), "a") as f:
    f.write(json.dumps([TOOL] + sys.argv[1:]) + "\n")
spec = json.load(open(os.path.join(CASE, "stubs.json")))[TOOL]
if spec == "real":
    os.execv({real!r}, [TOOL] + sys.argv[1:])
for rule in spec:
    if all(a in sys.argv[1:] for a in rule.get("if_args", [])):
        sys.stdout.write(rule.get("stdout", ""))
        sys.stderr.write(rule.get("stderr", ""))
        sys.exit(rule.get("rc", 0))
sys.stderr.write("stub: no rule for %r\n" % sys.argv)
sys.exit(97)
'''

def label_call(call):
    tool, args = call[0], call[1:]
    if tool == "parted":
        return "parted " + (args[2] if len(args) > 2 else "?")
    if tool == "blkid":
        return "blkid --version" if "--version" in args else ("blkid -p" if "-p" in args else "blkid")
    return tool

def build(base, case, variant, new_tasks, mount_tasks=None):
    d = base / f"{case['name']}.{variant}"
    (d / "bin").mkdir(parents=True)
    dev = d / "sdb"
    stubs = {}
    real_cmp = shutil.which("cmp")
    for tool in ("blkid", "lsblk", "cmp", "parted", "mkfs.ext4", "mkfs.xfs"):
        spec = case["stubs"].get(tool, [{"rc": 0}])
        if spec is None:
            continue
        if spec != "real":
            spec = [{k: (v.replace("{dev}", str(dev)) if isinstance(v, str) else v) for k, v in r.items()} for r in spec]
        stubs[tool] = spec
        p = d / "bin" / tool
        p.write_text(STUB.format(case=str(d), tool=tool, real=real_cmp))
        p.chmod(0o755)
    (d / "stubs.json").write_text(json.dumps(stubs))
    (d / "calls.log").write_text("")
    kind = case["device"]
    if kind != "absent":
        with open(dev, "wb") as f:
            f.truncate(SIZE)
            if isinstance(kind, tuple):
                f.seek(kind[1])
                f.write(b"\x01")
        if kind == "unreadable":
            dev.chmod(0)
    host = {"ansible_connection": "local", "ansible_python_interpreter": sys.executable,
            "case_dir": str(d), "tasks_file": str(new_tasks if variant == "new" else OLD),
            "common_data_disk_device": str(dev), "common_data_disk_label": LABEL}
    if case.get("link"):
        (d / "by-id").mkdir()
        os.symlink(dev, d / "by-id" / BY_ID)
        host["common_data_disk_device"] = str(d / "by-id" / BY_ID)
    elif case.get("device_name") == "absent-link":
        host["common_data_disk_device"] = str(d / "by-id" / BY_ID)
    if case.get("mount"):
        host["mount_file"] = str(mount_tasks or MOUNT)
        host["common_data_disk_path"] = str(d / "mnt")
    host.update(case.get("vars", {}))
    return f"{case['name']}.{variant}", d, dev, host

def run_play(base, hosts, check):
    inv = base / ("inventory-check.yml" if check else "inventory.yml")
    import yaml
    defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())
    inv.write_text(json.dumps({"all": {"vars": defaults, "hosts": hosts}}))
    cfg = base / "ansible.cfg"
    cfg.write_text("[defaults]\nforks = 8\nretry_files_enabled = False\nhost_key_checking = False\n"
                   "stdout_callback = default\ndeprecation_warnings = False\n"
                   "[privilege_escalation]\nbecome = False\n[connection]\npipelining = True\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
    env.update(ANSIBLE_CONFIG=str(cfg), ANSIBLE_NOCOLOR="1", ANSIBLE_LOCAL_TEMP=str(base / "tmp"),
               ANSIBLE_REMOTE_TEMP=str(base / "tmp"))
    cmd = ["ansible-playbook", "-i", str(inv), str(PLAY)] + (["--check"] if check else [])
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, env=env, timeout=600)
    return p.stdout

def debug_msgs(output):
    out = {}
    for m in re.finditer(r'ok: \[([^\]]+)\] => \{\s*"msg": "((?:[^"\\]|\\.)*)"', output):
        out.setdefault(m.group(1), []).append(json.loads('"' + m.group(2) + '"'))
    return out

def task_status(output, task):
    res, cur = {}, None
    for line in output.splitlines():
        m = re.match(r"TASK \[(.*)\] \*+", line)
        if m:
            cur = m.group(1)
            continue
        if cur == task:
            m = re.match(r"(ok|changed|skipping|fatal): \[([^\]]+)\]", line)
            if m:
                res[m.group(2)] = m.group(1)
    return res

def outcome(output, host):
    for m in debug_msgs(output).get(host, []):
        if m.startswith("TEST-OUTCOME "):
            return json.loads(m[len("TEST-OUTCOME "):])
    return None

def judge(case, d, dev, output, variant):
    exp = case["expect"]
    calls = [json.loads(l) for l in (d / "calls.log").read_text().splitlines() if l.strip()]
    labels = [label_call(c) for c in calls]
    writes = [l for l in labels if l.split()[0] in WRITERS]
    probs = []
    if variant == "old":
        want = case["old_writes"]
        if writes != want:
            probs.append(f"pre-fix block wrote {writes}, expected {want}")
        return probs, writes
    oc = outcome(output, f"{case['name']}.{variant}")
    if oc is None:
        return ["no outcome recorded; the play did not reach the end for this host"], writes
    if oc["outcome"] != exp["outcome"]:
        probs.append(f"outcome {oc['outcome']} (task {oc.get('task')!r}: {str(oc.get('msg'))[:300]}), expected {exp['outcome']}")
    if oc.get("verdict") != exp["verdict"]:
        probs.append(f"verdict {oc.get('verdict')!r}, expected {exp['verdict']!r}")
    if writes != exp["writes"]:
        probs.append(f"writes {writes}, expected {exp['writes']}")
    if "task" in exp and not str(oc.get("task", "")).startswith(exp["task"]):
        probs.append(f"failed at {oc.get('task')!r}, expected {exp['task']!r}")
    if "reason" in exp:
        text = oc.get("msg") if exp["outcome"] == "failed" else oc.get("reason")
        if not re.search(exp["reason"], str(text)):
            probs.append(f"cause does not match /{exp['reason']}/: {str(text)[:300]}")
        if exp["verdict"] == "refuse" and not re.search(r"is not proven empty.*NOTHING was written.*Cause: ", str(text), re.S):
            probs.append(f"refusal message lacks 'not proven empty ... NOTHING was written ... Cause:': {str(text)[:300]}")
    for r in exp.get("not_called", []):
        if any(l.split()[0] == r for l in labels):
            probs.append(f"{r} was called but must not be: {labels}")
    if "reads" in exp:
        reads = [l for l in labels if l.split()[0] not in WRITERS]
        if reads != exp["reads"]:
            probs.append(f"reads {reads}, expected {exp['reads']}")
    if exp["writes"] == FORMAT:
        mk = [c for c in calls if c[0] == "mkfs.ext4"]
        if mk and mk[0][1:] != ["-L", LABEL, f"{dev}1"]:
            probs.append(f"mkfs.ext4 called as {mk[0][1:]}, expected -L {LABEL} {dev}1")
        pt = [c for c in calls if c[0] == "parted"]
        if any(str(dev) not in c for c in pt):
            probs.append(f"parted called on another device: {pt}")
    if exp["writes"] == FORMAT_XFS:
        mk = [c for c in calls if c[0] == "mkfs.xfs"]
        if mk and mk[0][1:] != ["-L", LABEL, f"{dev}1"]:
            probs.append(f"mkfs.xfs called as {mk[0][1:]}, expected -L {LABEL} {dev}1")
        if any(c[0] == "mkfs.ext4" for c in calls):
            probs.append("mkfs.ext4 was called for an XFS disk")
        pt = [c for c in calls if c[0] == "parted"]
        if [c[5] for c in pt if len(c) > 5 and c[3] == "mkpart"] != ["xfs"]:
            probs.append(f"parted mkpart was not given the file system type xfs: {pt}")
    if "mount" in exp:
        host = f"{case['name']}.{variant}"
        stat = {t: task_status(output, t).get(host) for t in MOUNT_TASKS}
        ran = {t: st not in (None, "skipping") for t, st in stat.items()}
        want = exp["mount"] == "ran"
        if any(r != want for r in ran.values()):
            probs.append(f"mount tasks should be {'run' if want else 'skipped'}, they were {stat}")
    if "report" in exp:
        host = f"{case['name']}.{variant}"
        msgs = [m for m in debug_msgs(output).get(host, []) if m.startswith("Check mode — data disk")]
        if not any(re.search(exp["report"], m) for m in msgs):
            probs.append(f"check-mode report does not match /{exp['report']}/: {msgs}")
    return probs, writes

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="keep the case directories and print where")
    ap.add_argument("--tasks", default=str(NEW),
                    help="task file to test instead of tasks/data_disk.yml (a mutant, to prove a check bites)")
    ap.add_argument("--no-counter-test", action="store_true", help="skip the pre-fix block (only with --tasks)")
    ap.add_argument("--no-mutants", action="store_true", help="skip the mutants (a guard removed, its cases must fail)")
    args = ap.parse_args()
    for tool in ("ansible-playbook", "cmp"):
        if not shutil.which(tool):
            print(f"FAIL {tool} not found — the test cannot run"); return 1
    base = pathlib.Path(tempfile.mkdtemp(prefix="data-disk-test."))
    (base / "tmp").mkdir()
    try:
        cases = [c for c in CASES if not (c["device"] == "unreadable" and os.geteuid() == 0)]
        if len(cases) != len(CASES):
            print("NOTE F2-unreadable-device skipped: running as root, mode 000 does not stop a read")
        runs = {False: {}, True: {}}
        built = {}
        for c in cases:
            variants = ["new"] + (["old"] if "old_writes" in c and not args.no_counter_test else [])
            for v in variants:
                host, d, dev, hv = build(base, c, v, pathlib.Path(args.tasks).resolve())
                runs[bool(c.get("check"))][host] = hv
                built[host] = (c, d, dev, v)
        by_name = {c["name"]: c for c in CASES}
        mutant_hosts = {}
        if not args.no_mutants and not args.tasks != str(NEW):
            for i, m in enumerate(MUTANTS, 1):
                md = base / f"mutant{i:02d}"
                md.mkdir()
                for fname in ("data_disk.yml", "data_disk_mount.yml"):
                    (md / fname).write_text((ROLE / "tasks" / fname).read_text())
                for fname, pattern, repl, n in m["edits"]:
                    text = (md / fname).read_text()
                    new_text, k = re.subn(pattern, repl, text)
                    if k != n:
                        print(f"FAIL  mutant {m['name']!r} does not apply: /{pattern[:70]}/ matched {k} times in {fname}, wanted {n}")
                        return 1
                    (md / fname).write_text(new_text)
                for b in m["bite"]:
                    c = by_name[b]
                    if c["device"] == "unreadable" and os.geteuid() == 0:
                        continue
                    host, d, dev, hv = build(base, c, f"m{i:02d}", md / "data_disk.yml", md / "data_disk_mount.yml")
                    runs[bool(c.get("check"))][host] = hv
                    mutant_hosts[host] = (m, c, d, dev, f"m{i:02d}")
        outputs = {chk: run_play(base, hosts, chk) for chk, hosts in runs.items() if hosts}
        fails = 0
        print("Matrix — tasks/data_disk.yml:")
        for host, (c, d, dev, v) in built.items():
            if v != "new":
                continue
            probs, writes = judge(c, d, dev, outputs[bool(c.get("check"))], v)
            mode = "check" if c.get("check") else "real "
            if probs:
                fails += 1
                print(f"FAIL  {mode} {c['name']}")
                for p in probs:
                    print(f"      {p}")
            else:
                oc = outcome(outputs[bool(c.get("check"))], host)
                print(f"PASS  {mode} {c['name']:<26} {oc['outcome']:<6} verdict={str(oc['verdict']):<9} writes={writes or '-'}")
                shown = oc.get("msg") if oc["outcome"] == "failed" else oc.get("reason")
                if shown:
                    print(f"      {'message' if oc['outcome'] == 'failed' else 'cause'}: "
                          f"{' '.join(str(shown).replace(str(d) + '/', '').split())[:260]}")
        if mutant_hosts:
            print("Mutants — one guard removed, the cases that need it must fail:")
            caught_by = {}
            for host, (m, c, d, dev, variant) in mutant_hosts.items():
                probs, _writes = judge(c, d, dev, outputs[bool(c.get("check"))], variant)
                caught_by.setdefault(m["name"], []).append((c["name"], bool(probs)))
            for m in MUTANTS:
                res = caught_by.get(m["name"], [])
                bitten = [n for n, hit in res if hit]
                if res and len(bitten) == len(res):
                    print(f"PASS  caught: {m['name']}  ({len(bitten)}/{len(res)} cases failed)")
                else:
                    fails += 1
                    missed = [n for n, hit in res if not hit]
                    print(f"FAIL  NOT caught: {m['name']} - still passing with the guard removed: {missed or 'no case ran'}")
        print("Counter-test — fixtures/pre-fix.yml (the block before the fix) on the same cases:")
        caught = 0
        for host, (c, d, dev, v) in built.items():
            if v != "old":
                continue
            probs, writes = judge(c, d, dev, outputs[False], v)
            if probs:
                fails += 1
                print(f"FAIL  {c['name']}: {'; '.join(probs)}")
                continue
            danger = bool(writes) and c["expect"]["writes"] != writes
            caught += danger
            print(f"PASS  {c['name']:<26} pre-fix writes={writes or '-'}"
                  + ("   <- the fixed file refuses here" if danger else ""))
        if caught == 0 and not args.no_counter_test:
            fails += 1
            print("FAIL  the pre-fix block never wrote where the fixed file refuses — the harness cannot see the defect")
        n_new = sum(1 for _, (_, _, _, v) in built.items() if v == "new")
        n_mut = len(MUTANTS) if mutant_hosts else 0
        if fails:
            print(f"{fails} problem(s). ansible-playbook output of the real-mode run, last 60 lines:")
            print("\n".join(outputs[False].splitlines()[-60:]))
            return 1
        print(f"{n_new} cases passed; the pre-fix block would have formatted in {caught} of them"
              + (f"; all {n_mut} mutants caught" if n_mut else ""))
        return 0
    finally:
        if args.keep:
            print(f"kept: {base}")
        else:
            for p in base.rglob("sdb"):
                try:
                    p.chmod(0o600)
                except OSError:
                    pass
            shutil.rmtree(base, ignore_errors=True)

if __name__ == "__main__":
    sys.exit(main())
