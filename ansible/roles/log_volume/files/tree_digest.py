#!/usr/bin/env python3
# roles/log_volume: moving /var/log onto a volume of its own, in reversible stages. See the role's README.md.
import hashlib
import os
import stat
import sys

# Files are read in blocks so a large log does not need to fit in memory.
CHUNK = 1 << 20

# A SHA-256 over a sorted list of records, one per entry: path, type, mode, owner and group, link
# target or content hash. Two trees with the same digest agree in content and metadata. Symlinks are
# noted by target, never followed.
def digest(root):
    h = hashlib.sha256()
    files = 0
    total = 0
    entries = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=_raise):
        dirnames.sort()
        for name in sorted(dirnames) + sorted(filenames):
            entries.append(os.path.join(dirpath, name))
    for path in entries:
        rel = os.path.relpath(path, root).encode("utf-8", "surrogateescape")
        st = os.lstat(path)
        kind = stat.S_IFMT(st.st_mode)
        if kind == stat.S_IFLNK:
            target = os.readlink(path).encode("utf-8", "surrogateescape")
            rec = b"L\0" + rel + b"\0" + target
        elif kind == stat.S_IFDIR:
            rec = b"D\0" + rel + b"\0%o:%d:%d" % (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid)
        elif kind == stat.S_IFREG:
            fh = hashlib.sha256()
            size = 0
            with open(path, "rb") as f:
                while True:
                    block = f.read(CHUNK)
                    if not block:
                        break
                    fh.update(block)
                    size += len(block)
            files += 1
            total += size
            rec = b"F\0" + rel + b"\0%o:%d:%d:%d:" % (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid, size) + fh.hexdigest().encode()
        else:
            rec = b"O\0" + rel + b"\0%o:%d:%d" % (st.st_mode, st.st_uid, st.st_gid)
        h.update(rec + b"\n")
    return h.hexdigest(), files, total

def _raise(err):
    raise err

# Prints sha256=... files=N bytes=N. A tree that cannot be read completely exits 2: a digest of
# part of a tree must never be taken for the digest of the whole.
def main(argv):
    if len(argv) != 2:
        sys.stderr.write("usage: tree_digest.py DIR\n")
        return 2
    root = argv[1]
    if not os.path.isdir(root) or os.path.islink(root):
        sys.stderr.write("tree_digest: %s is not a directory\n" % root)
        return 2
    try:
        hexd, files, total = digest(root)
    except OSError as e:
        sys.stderr.write("tree_digest: cannot read %s completely: %s\n" % (root, e))
        return 2
    print("sha256=%s files=%d bytes=%d" % (hexd, files, total))
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
