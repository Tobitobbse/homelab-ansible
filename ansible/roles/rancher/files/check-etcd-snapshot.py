#!/usr/bin/env python3
# roles/rancher: Rancher through helm_release. See the role's README.md.
import hashlib
import sys

path, wanted, reference = sys.argv[1], sys.argv[2], int(sys.argv[3])
with open(path, "rb") as f:
    data = f.read()
if hashlib.sha256(data).hexdigest() != wanted:
    sys.exit(f"{path}: differs from the file on the node")
if len(data) % 512 != 32 or hashlib.sha256(data[:-32]).digest() != data[-32:]:
    sys.exit(f"{path}: etcd's own checksum at the end does not match, the snapshot is damaged")
if reference <= 0 or len(data) < reference / 2:
    sys.exit(f"{path}: {len(data)} bytes, less than half of the newest scheduled snapshot ({reference})")
print(f"{path}: {len(data)} bytes, sha256 {wanted}")
