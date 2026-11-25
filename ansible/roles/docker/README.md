# docker

Docker CE from the vendor's repository, with the image store on a disk of your choice, **read back from
the running daemon** at the end.

- The vendor's key goes through `apt_signing_key`: installed only when its fingerprint matches the pin.
- The repository is a deb822 `.sources` file; `Signed-By` limits the key to this repository.
- `/etc/docker/daemon.json` is written whole: `data-root` from `docker_data_root` plus
  `docker_daemon_options`. A change restarts Docker.
- Optional `docker_containerd_root` bind-mounts a directory over `/var/lib/containerd`, so containerd's
  store leaves the root disk too. The role refuses when that directory already holds data and is not a
  mount: mounting over it would hide the data instead of moving it.
- After the install `docker info` is asked for the root directory and storage driver and must equal
  what was configured; with a bind mount, the mount must exist. In check mode the answer is shown, not
  asserted, because the daemon may not exist yet.
- A compose directory (`docker_stacks_dir`, owned `root:docker`) and the docker group members are set up.

## Inputs

| Variable | Meaning |
|---|---|
| `docker_data_root` | where Docker stores images and volumes (defined in the inventory) |
| `docker_daemon_options` | extra `daemon.json` keys merged over `data-root` |
| `docker_containerd_root` | directory to bind over `/var/lib/containerd`; empty leaves it |
| `docker_stacks_dir` | directory for compose projects; empty skips it |
| `docker_group_members` | accounts added to the `docker` group (root-equivalent, so explicit) |
| `docker_apt_key_fingerprint` | the pinned fingerprint of the vendor key |
| `docker_apt_key_url`, `docker_apt_uri` | built from `artifact_base_docker_apt`: the vendor, or a mirror |

## Needs

`roles/apt_signing_key`; the collection `ansible.posix` (the bind mount); `artifact_base_docker_apt`
and `docker_data_root` defined in `group_vars`. Targets are Ubuntu hosts.
