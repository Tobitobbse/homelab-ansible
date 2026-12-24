#!/usr/bin/env python3
# roles/rke2_etcd_offsite: a copy of the RKE2 etcd snapshots off the cluster. See the role's README.md.
import hashlib
import os
import re
import subprocess
import sys
import tarfile
import threading
import time

E = os.environ.get
AGE = "/usr/bin/age"
RECIPIENT = E("OFFSITE_RECIPIENT", "")
MOUNT = E("OFFSITE_MOUNT", "/mnt/etcd-backup")
HOST = E("OFFSITE_HOST", os.uname().nodename)
RKE2 = E("RKE2_DIR", "/var/lib/rancher/rke2")
KEEP = int(E("OFFSITE_KEEP", "14"))
MAX_BYTES = int(E("OFFSITE_MAX_BYTES", "10737418240"))
SHRINK = int(E("OFFSITE_SHRINK_PCT", "70"))
MAX_AGE = int(E("OFFSITE_MAX_SNAPSHOT_AGE", "54000"))
METRICS = E("OFFSITE_METRICS", "")
SUFFIX = ".tar.age"
# A bundle without these cannot rebuild the cluster and is rejected.
REQUIRED = ("tls/server-ca.key", "tls/client-ca.key", "tls/request-header-ca.key", "token")

class Fail(Exception):
    pass

class CountWriter:
    def __init__(self, f):
        self.f, self.n = f, 0

    def write(self, b):
        self.n += len(b)
        return self.f.write(b)

# Refuse to write if the share is not mounted: the data would silently fill the local disk.
def is_nfs_mount(path):
    with open("/proc/mounts") as f:
        return any(p[1] == path and p[2].startswith("nfs") for p in (line.split() for line in f))

# Fail on a missing, stale or damaged snapshot instead of copying it; etcd ends every snapshot with its own sha256.
def newest_snapshot():
    d = os.path.join(RKE2, "server/db/snapshots")
    files = [os.path.join(d, n) for n in os.listdir(d) if n.startswith("etcd-snapshot-") and not n.endswith(".part")]
    if not files:
        raise Fail(f"no etcd-snapshot-* in {d}: rke2 made no snapshot")
    snap = max(files, key=os.path.getmtime)
    age = time.time() - os.path.getmtime(snap)
    if age > MAX_AGE:
        raise Fail(f"newest snapshot {os.path.basename(snap)} is {int(age)} s old (limit {MAX_AGE}): rke2 stopped snapshotting")
    h, left = hashlib.sha256(), os.path.getsize(snap) - 32
    with open(snap, "rb") as f:
        while left > 0:
            chunk = f.read(min(1 << 20, left))
            if not chunk:
                break
            h.update(chunk)
            left -= len(chunk)
        if left != 0 or f.read() != h.digest():
            raise Fail(f"snapshot {os.path.basename(snap)} does not match the checksum etcd wrote into it: truncated or damaged")
    return snap

def members(snap):
    out = [("snapshot/" + os.path.basename(snap), snap)]
    tls = os.path.join(RKE2, "server/tls")
    for root, _, names in os.walk(tls):
        for n in sorted(names):
            p = os.path.join(root, n)
            out.append(("tls/" + os.path.relpath(p, tls), p))
    for arc, rel in (("token", "server/token"), ("encryption-config.json", "server/cred/encryption-config.json")):
        if os.path.exists(os.path.join(RKE2, rel)):
            out.append((arc, os.path.join(RKE2, rel)))
    have = dict(out)
    missing = [r for r in REQUIRED if r not in have or os.path.getsize(have[r]) == 0]
    if missing:
        raise Fail(f"this node lacks {', '.join(missing)}: the bundle could not rebuild the cluster")
    return out

# The tar is streamed through age: only ciphertext reaches the share and no plaintext file exists. If packing breaks off,
# age is killed instead of its input being closed, or it would finish a valid file from half a tar.
def write_encrypted(part, items):
    proc = subprocess.Popen([AGE, "--encrypt", "--recipient", RECIPIENT], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    plain, errors = CountWriter(proc.stdin), []

    def feed():
        try:
            with tarfile.open(fileobj=plain, mode="w|") as tar:
                for arc, path in items:
                    tar.add(path, arcname=arc, recursive=False)
            proc.stdin.close()
        except BaseException as e:
            errors.append(e)
            proc.kill()
            try:
                proc.stdin.close()
            except OSError:
                pass

    feeder = threading.Thread(target=feed)
    feeder.start()
    h = hashlib.sha256()
    try:
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as raw:
            for chunk in iter(lambda: proc.stdout.read(1 << 20), b""):
                h.update(chunk)
                raw.write(chunk)
            raw.flush()
            os.fsync(raw.fileno())
    except BaseException:
        proc.kill()
        raise
    finally:
        feeder.join()
        rc = proc.wait()
        proc.stdout.close()
    if errors and not isinstance(errors[0], BrokenPipeError):
        raise Fail(f"packing the bundle failed: {errors[0]}")
    if rc != 0 or errors:
        raise Fail(f"age exited {rc} (its own message is in the journal): nothing was encrypted")
    return h.hexdigest(), plain.n

# Re-read the bundle (not from cache) and compare checksum, age header and exact length. It cannot prove that the private key
# opens the bundle; only decrypting one does. A bundle that fails is removed.
def read_back(part, want_sha, plain_len):
    fd = os.open(part, os.O_RDONLY)
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    finally:
        os.close(fd)
    h = hashlib.sha256()
    with open(part, "rb") as f:
        head = f.read(4096)
        f.seek(0)
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != want_sha:
        raise Fail("the copy reads back differently from what was written")
    header = re.match(rb"age-encryption\.org/v1\n-> X25519 [^\n]+\n(?:[^\n]*\n)*?--- [^\n]+\n", head)
    if not header:
        raise Fail("the copy is not an age file for a public key: refusing to call it encrypted")
    want = header.end() + 16 + plain_len + 16 * max(1, -(-plain_len // 65536))
    if os.path.getsize(part) != want:
        raise Fail(f"the copy has {os.path.getsize(part)} B, the whole tar encrypted is {want} B: incomplete")

# Retention by count and by bytes, never the newest two. Called after read_back(); keeps everything when the new bundle is smaller than the last good
# one by more than OFFSITE_SHRINK_PCT.
def prune(dest_dir, new_name, new_size):
    good = sorted(n for n in os.listdir(dest_dir) if n.endswith(SUFFIX) and os.path.exists(os.path.join(dest_dir, n + ".sha256")))
    older = [n for n in good if n != new_name]
    if older:
        base = os.path.getsize(os.path.join(dest_dir, older[-1]))
        if new_size * 100 < base * (100 - SHRINK):
            raise Fail(f"new bundle {new_size} B is more than {SHRINK} % smaller than the last good one ({base} B): nothing deleted")
    total, doomed = 0, []
    for i, n in enumerate(reversed(good)):
        total += os.path.getsize(os.path.join(dest_dir, n))
        if i >= 2 and (i >= KEEP or total > MAX_BYTES):
            doomed.append(n)
    for n in doomed:
        for suffix in ("", ".sha256"):
            os.unlink(os.path.join(dest_dir, n + suffix))
    return len(doomed)

def last_success():
    try:
        for line in open(METRICS):
            if line.startswith("rke2_etcd_offsite_last_success_timestamp_seconds "):
                return int(float(line.split()[1]))
    except OSError:
        pass
    return 0

# Written atomically for the node exporter's textfile collector.
def metrics(ok, retention_ok, size, snap_age, success_ts):
    if not METRICS:
        return
    text = (
        f"rke2_etcd_offsite_last_run_timestamp_seconds {int(time.time())}\n"
        f"rke2_etcd_offsite_last_run_status {0 if ok else 1}\n"
        f"rke2_etcd_offsite_last_success_timestamp_seconds {success_ts}\n"
        f"rke2_etcd_offsite_retention_ok {1 if retention_ok else 0}\n"
        f"rke2_etcd_offsite_last_bundle_bytes {size}\n"
        f"rke2_etcd_offsite_snapshot_age_seconds {snap_age}\n"
    )
    with open(METRICS + ".tmp", "w") as f:
        f.write(text)
    os.chmod(METRICS + ".tmp", 0o644)
    os.replace(METRICS + ".tmp", METRICS)

def main():
    success_ts, size, snap_age, retention_ok = last_success(), 0, 0, True
    try:
        if not re.fullmatch(r"age1[02-9ac-hj-np-z]{58}", RECIPIENT):
            raise Fail("OFFSITE_RECIPIENT is not a public age key (age1…): nothing leaves this node unencrypted")
        if not is_nfs_mount(MOUNT):
            raise Fail(f"{MOUNT} is not an NFS mount: writing there would fill the local disk")
        snap = newest_snapshot()
        snap_age = int(time.time() - os.path.getmtime(snap))
        items = members(snap)
        dest = os.path.join(MOUNT, HOST)
        os.makedirs(dest, mode=0o700, exist_ok=True)
        for left in (f for f in os.listdir(dest) if f.endswith(".part")):
            os.unlink(os.path.join(dest, left))
        name = time.strftime("etcd-%Y%m%dT%H%M%SZ-", time.gmtime()) + HOST + SUFFIX
        final = os.path.join(dest, name)
        part = final + ".part"
        try:
            sha, plain_len = write_encrypted(part, items)
            read_back(part, sha, plain_len)
            size = os.path.getsize(part)
            with open(final + ".sha256", "w") as f:
                f.write(f"{sha}  {name}\n")
            os.chmod(final + ".sha256", 0o600)
            os.rename(part, final)
        except BaseException:
            for p in (part, final + ".sha256"):
                if os.path.exists(p):
                    os.unlink(p)
            raise
        success_ts = int(time.time())
        try:
            print(f"ok: {name} {size} B encrypted and read back, {prune(dest, name, size)} old bundle(s) removed")
        except Fail as e:
            retention_ok = False
            print(f"RETENTION REFUSED: {e}", file=sys.stderr)
        metrics(True, retention_ok, size, snap_age, success_ts)
        return 0 if retention_ok else 1
    except (Fail, OSError, tarfile.TarError) as e:
        print(f"FAILED: {e}", file=sys.stderr)
        metrics(False, retention_ok, size, snap_age, success_ts)
        return 1

if __name__ == "__main__":
    sys.exit(main())
