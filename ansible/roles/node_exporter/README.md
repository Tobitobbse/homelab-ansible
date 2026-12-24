# node_exporter

Installs node_exporter from the upstream release (checksum pinned) as a systemd service, with the
textfile collector enabled, and adds three collectors of its own.

- **Installed packages:** source package and version of every installed package and of the running
  kernel, so a vulnerability check can compare them with the distribution's fixed versions.
- **Failed units:** one series per failed systemd unit, so an alert can name the unit.
- **Certificate expiry:** the end date of the certificate files and TLS endpoints named in the inventory; off while both
  lists are empty.
- Each collector writes its file atomically and reports its own failure as a metric instead of
  leaving a quiet file behind.
- After a restart the role asks the exporter for the series it expects and fails if they are
  missing. `--check` on a host without the exporter reports what would be installed instead of failing.
