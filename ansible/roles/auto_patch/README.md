# auto_patch

Unattended security updates for a machine that should patch itself.

- Security origins only; `-updates` and backports are not installed unattended.
- Reboots by itself at `auto_patch_reboot_time` when an update needs it, because a kernel update
  without a reboot keeps the old code running.
- The configuration is proven, not trusted: the role reads `apt-config dump` and fails unless apt
  reports unattended upgrades as enabled (a syntax error in `/etc/apt/apt.conf.d` is otherwise
  ignored silently).
- A small collector writes the time of the last successful run and of a pending reboot into the
  node_exporter textfile directory, so an alert can notice a machine that stopped patching. "Successful"
  needs fresh package lists as well as a clean upgrade run; one of the stamps it reads is written by
  `update-notifier-common`, and without that package the time stays 0 (never).
