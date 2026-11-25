# rke2_etcd_unwedge

A watchdog for RKE2 control-plane nodes. When `rke2-server` is stuck in a restart loop because its etcd child is
blocked writing to a log pipe nobody reads any more, the unit can never become healthy again by itself. The
watchdog recognises exactly that situation and sends the blocked etcd process a SIGKILL so the unit can start clean.

## How it guards itself

- It acts only when all of these hold on consecutive runs: the unit is `activating` or `failed`, its restart counter keeps
  rising, the container runtime process is gone, exactly one etcd process exists and it is blocked in a pipe write.
- Before signalling it re-reads the process identity (name and start time), so a recycled pid is never hit.
- A cooldown between signals and a daily cap bound what a misjudgement can do. Beyond the cap it refuses and reports.
- State (previous observation, kill times) is written and read back; the role checks that the state file and the metric
  file exist after a first run through the unit.
- Before installing, the role checks that the kernel names one of the wait channels in `rke2_etcd_unwedge_wchan_allow`; the names depend on the kernel.
- `--dry-run` measures and decides without acting; exit code 2 means "cannot measure" and fails the role.

## Inputs

See `defaults/main.yml`: the watched unit, process names, accepted wait-channel names, thresholds (restarts, confirmations,
minimum etcd age, cooldown, daily cap, wait time), and the paths of the state file and the metrics file.

## Needs

- Control-plane nodes of an RKE2 cluster (`/usr/local/lib/systemd/system/rke2-server.service` must exist).
- `node_exporter_textfile_dir` and `node_exporter_textfile_group` in the inventory, shared with the `node_exporter` role,
  and a node exporter that reads that directory, to get the metrics into Prometheus.
