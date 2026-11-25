# log_volume

Moves `/var/log` of a running VM onto a disk of its own, in phases that can each be stopped, inspected
and repeated. The point of a separate log volume is that a runaway log fills the log volume, not the
root disk; the point of the phases is that moving a live directory under a running system can lose
data, so every step proves the one before it.

| Phase | Tag | What it does | Writes to |
|---|---|---|---|
| prepare | `prepare` | finds the disk by serial, proves it empty, builds LVM and ext4, copies `/var/log` onto it | the new disk only |
| activate | `activate` | journald and logrotate limits; with `log_volume_reboot` also a last mirror and the fstab line, then the playbook reboots | `/etc`, fstab |
| adopt | `adopt` | reads the mount back, archives the old `/var/log` that the mount hides, proves the archive by digest, writes a metric file | the new volume |
| purge | `purge` | deletes the hidden old directory behind five gates | root filesystem |
| discard_partial | `discard_partial` | removes the half-written archive of an interrupted adopt | the new volume |

No phase runs unless it is named with `--tags` (each is tagged `never`), and the role refuses to run
as a whole. See `playbooks/log-volume.yml`.

## How it guards itself

- **A disk is only written when it is proven empty, or is this role's own.** The disk is found by its
  serial. A disk with any other signature stops the run with the commands to look at it; the role
  never clears a disk.
- **Every read is judged, not trusted.** `lvs`, `blkid`, `findmnt`, `du` run with `failed_when: false`
  and the result is evaluated in a gate, so a failing tool cannot look like an empty answer.
- **Read-backs.** After building, the volume is read back (one logical volume, ext4, the label). After
  the fstab write the line is read back and must exist exactly once, or the playbook does not reboot.
- **No deletion without a verified copy.** adopt copies the hidden old directory into an archive on
  the volume and compares a digest of names, modes, owners, link targets and content. Only then does
  it write the record. purge compares three digests again (hidden directory, archive, record) and
  writes a `purge-started` record before the first delete.
- **The hidden directory is proven to be the old one.** It is reached through a bind mount of `/`;
  device numbers show it is on the root filesystem and the live path is not. A scan of `/proc` refuses
  to continue while a process still holds one of its files open.
- **A volume that was live is never mirrored over.** The superblock's last-mount field and an archive
  directory on the volume both stop `rsync --delete`.
- **Operator gates.** One host per run for reboot and delete phases; the host's short name typed into the
  purge command; a guard play that requires `--limit`.
- **Check mode** reports what each phase would do, including the capacity arithmetic.

## Inputs (`defaults/main.yml`)

| Variable | Default | Meaning |
|---|---|---|
| `log_volume_serial` | `logdisk-<short host name>` | serial of the disk to use |
| `log_volume_vg`, `log_volume_lv`, `log_volume_label` | `vg_logs`, `logs`, `logs` | LVM names and filesystem label |
| `log_volume_mount_opts`, `log_volume_required_opts` | `nodev,nosuid,noexec,...` | fstab options and what must be visible after the switch |
| `log_volume_journal_max_use_percent`, `log_volume_journal_keep_free_percent` | 10, 15 | journald limits as a share of the volume |
| `log_volume_logrotate_maxsize` | `50M` | rotate any log above this size |
| `log_volume_reboot` | `false` | arm the switch (last mirror, fstab line, reboot) |
| `log_volume_purge`, `log_volume_discard_partial` | empty | the confirmation for a delete phase |

## Needs

- A second disk attached to the VM with the serial from `log_volume_serial`.
- `lvm2` and `rsync` (the role installs them if missing).
- `roles/common` for its `data_disk.yml` emptiness check.
- Optional: `roles/node_exporter` with its textfile collector, so adopt can leave a metric behind.
