# common

Base setup of an Ubuntu VM. Each concern is its own task file and its own tag, so it can run alone.

- **Disk growth:** grows the partition, the LVM physical volume and the file system after the
  virtual disk was enlarged.
- **Data disk:** finds a second disk by its stable id, serial, vendor and model, and refuses to
  touch anything that is not provably the empty data disk (a signature, partitions or non-zero
  data stop it). Formats and mounts it once.
- **sshd:** never restarts sshd while a listener exists that systemd does not track; closes
  password login only where the connecting user holds a key, then reads the effective setting
  back from `sshd -T`.
- **apt:** optionally points apt at a caching proxy after `artifact_proxy_gate` proved it serves,
  and restores the stock sources when the proxy is switched off.
- **Smaller pieces:** disk timeouts, network wait-online, an optional daily fstrim, git and shell
  aliases for every user.

Offline tests in `tests/` run the real task files against stub tools.
