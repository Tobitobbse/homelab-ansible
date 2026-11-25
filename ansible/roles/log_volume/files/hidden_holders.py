#!/usr/bin/env python3
# roles/log_volume: moving /var/log onto a volume of its own, in reversible stages. See the role's README.md.
import os
import sys

# (device, inode) of every entry under root. Matching open files by inode rather than by path
# finds them even after the path was renamed or the directory is reached through another mount.
def tree_keys(root):
    keys = {}
    st = os.lstat(root)
    keys[(st.st_dev, st.st_ino)] = "."
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=_raise):
        for name in dirnames + filenames:
            path = os.path.join(dirpath, name)
            try:
                s = os.lstat(path)
            except FileNotFoundError:
                continue
            if os.path.islink(path):
                continue
            keys.setdefault((s.st_dev, s.st_ino), os.path.relpath(path, root))
    return keys

def _raise(err):
    raise err

# Walks /proc/<pid>/fd and reports every process that holds a file of the tree open. A process that
# cannot be read is counted; the caller refuses to trust a scan that skipped any.
def holders(root, proc):
    keys = tree_keys(root)
    found = []
    scanned = 0
    unreadable = 0
    for entry in sorted(os.listdir(proc), key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else 0, x)):
        if not entry.isdigit():
            continue
        fd_dir = os.path.join(proc, entry, "fd")
        try:
            fds = os.listdir(fd_dir)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError:
            unreadable += 1
            continue
        scanned += 1
        comm = "?"
        try:
            with open(os.path.join(proc, entry, "comm")) as f:
                comm = f.read().strip() or "?"
        except OSError:
            pass
        seen = set()
        for fd in fds:
            try:
                s = os.stat(os.path.join(fd_dir, fd))
            except OSError:
                continue
            rel = keys.get((s.st_dev, s.st_ino))
            if rel is not None and rel not in seen:
                seen.add(rel)
                found.append((int(entry), comm, rel))
    return found, scanned, unreadable

# Exit 2 when the scan could not look (not run as root, directory missing), 0 with a summary line
# otherwise. The summary line is how the caller tells a finished scan from a crashed one.
def main(argv):
    args = argv[1:]
    proc = "/proc"
    if "--proc" in args:
        i = args.index("--proc")
        if i + 1 >= len(args):
            sys.stderr.write("usage: hidden_holders.py DIR [--proc /proc]\n")
            return 2
        proc = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        sys.stderr.write("usage: hidden_holders.py DIR [--proc /proc]\n")
        return 2
    root = args[0]
    if not os.path.isdir(root) or os.path.islink(root):
        sys.stderr.write("hidden_holders: %s is not a directory\n" % root)
        return 2
    try:
        found, scanned, unreadable = holders(root, proc)
    except OSError as e:
        sys.stderr.write("hidden_holders: cannot scan: %s\n" % e)
        return 2
    if unreadable:
        sys.stderr.write("hidden_holders: %d process(es) could not be read (permission denied): run as root\n" % unreadable)
        return 2
    for pid, comm, rel in found:
        print("holder pid=%d comm=%s path=%s" % (pid, comm, rel))
    print("scanned %d processes, %d holders" % (scanned, len(found)))
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
