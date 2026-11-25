#!/usr/bin/env python3
# roles/rke2_etcd_offsite: a copy of the RKE2 etcd snapshots off the cluster. See the role's README.md.
import hashlib
import os
import sys
import tarfile
import time

E = os.environ.get
MOUNT = E("OFFSITE_MOUNT", "/mnt/etcd-backup")
HOST = E("OFFSITE_HOST", os.uname().nodename)
RKE2 = E("RKE2_DIR", "/var/lib/rancher/rke2")
KEEP = int(E("OFFSITE_KEEP", "14"))
SHRINK = int(E("OFFSITE_SHRINK_PCT", "30"))
MAX_AGE = int(E("OFFSITE_MAX_SNAPSHOT_AGE", "54000"))
METRICS = E("OFFSITE_METRICS", "")
# A bundle without these cannot rebuild the cluster and is rejected.
REQUIRED = ("tls/server-ca.key", "tls/client-ca.key", "tls/request-header-ca.key", "token")

class Fail(Exception):
    pass

class HashWriter:
    def __init__(self, f):
        self.f, self.h = f, hashlib.sha256()

    def write(self, b):
        self.h.update(b)
        return self.f.write(b)

def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

# Refuse to write if the share is not mounted: the data would silently fill the local disk.
def is_nfs_mount(path):
    with open("/proc/mounts") as f:
        return any(p[1] == path and p[2].startswith("nfs") for p in (line.split() for line in f))

# Fail on a missing, empty or stale snapshot instead of copying it.
def newest_snapshot():
    d = os.path.join(RKE2, "server/db/snapshots")
    files = [os.path.join(d, n) for n in os.listdir(d) if n.startswith("etcd-snapshot-")]
    if not files:
        raise Fail(f"no etcd-snapshot-* in {d}: rke2 made no snapshot")
    snap = max(files, key=os.path.getmtime)
    age = time.time() - os.path.getmtime(snap)
    if os.path.getsize(snap) == 0 or age > MAX_AGE:
        raise Fail(f"newest snapshot {os.path.basename(snap)} is empty or {int(age)} s old (limit {MAX_AGE}): rke2 stopped snapshotting")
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
    return out

# Written to a `.part` file, synced, then renamed: a reader never sees a half-written bundle.
def write_bundle(dest_dir, name, items):
    part = os.path.join(dest_dir, name + ".part")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as raw:
        hw = HashWriter(raw)
        with tarfile.open(fileobj=hw, mode="w|") as tar:
            for arc, path in items:
                tar.add(path, arcname=arc, recursive=False)
        raw.flush()
        os.fsync(raw.fileno())
    final = os.path.join(dest_dir, name)
    os.rename(part, final)
    return final, hw.h.hexdigest()

# Re-read the bundle (not from cache) and compare hash, required members and snapshot size. A bundle that fails is removed.
def read_back(path, want_sha, snap):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    finally:
        os.close(fd)
    if sha256_of(path) != want_sha:
        raise Fail(f"read-back of {os.path.basename(path)} hashes differently from what was written")
    with tarfile.open(path) as tar:
        sizes = {m.name: m.size for m in tar.getmembers()}
    missing = [r for r in REQUIRED if sizes.get(r, 0) == 0]
    if missing:
        raise Fail(f"bundle lacks {', '.join(missing)}: it could not rebuild the cluster")
    if sizes.get("snapshot/" + os.path.basename(snap)) != os.path.getsize(snap):
        raise Fail("snapshot member differs in size from the source snapshot")

# Retention. Called after verify(); keeps everything when the new bundle is smaller than the last good
# one by more than OFFSITE_SHRINK_PCT.
def prune(dest_dir, new_name, new_size):
    good = sorted(n for n in os.listdir(dest_dir) if n.endswith(".tar") and os.path.exists(os.path.join(dest_dir, n + ".sha256")))
    older = [n for n in good if n != new_name]
    if older:
        base = os.path.getsize(os.path.join(dest_dir, older[-1]))
        if new_size * 100 < base * (100 - SHRINK):
            raise Fail(f"new bundle {new_size} B is more than {SHRINK} % smaller than the last good one ({base} B): nothing deleted")
    doomed = good[:-KEEP] if KEEP > 0 else []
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
    os.replace(METRICS + ".tmp", METRICS)

def main():
    success_ts, size, snap_age, retention_ok = last_success(), 0, 0, True
    try:
        if not is_nfs_mount(MOUNT):
            raise Fail(f"{MOUNT} is not an NFS mount: writing there would fill the local disk")
        dest = os.path.join(MOUNT, HOST)
        os.makedirs(dest, mode=0o700, exist_ok=True)
        for left in (f for f in os.listdir(dest) if f.endswith(".part")):
            os.unlink(os.path.join(dest, left))
        snap = newest_snapshot()
        snap_age = int(time.time() - os.path.getmtime(snap))
        name = time.strftime("etcd-%Y%m%dT%H%M%SZ-", time.gmtime()) + HOST + ".tar"
        final, sha = write_bundle(dest, name, members(snap))
        size = os.path.getsize(final)
        try:
            read_back(final, sha, snap)
        except Fail:
            os.unlink(final)
            raise
        with open(final + ".sha256", "w") as f:
            f.write(f"{sha}  {name}\n")
        os.chmod(final + ".sha256", 0o600)
        success_ts = int(time.time())
        try:
            print(f"ok: {name} {size} B verified, {prune(dest, name, size)} old bundle(s) removed")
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
