# rke2_etcd_offsite

Copies the newest RKE2 etcd snapshot, together with what is needed to rebuild a cluster from it, to an NFS share outside
the cluster, so losing a control-plane node does not lose its snapshots too.

## What a bundle holds

A tar file per run and host with the snapshot, the server TLS directory (including the CA keys), the join token and, if present,
the secrets encryption configuration. The bundle is mode 0600 and the share should be reachable only from the control-plane nodes.

## How it guards itself

- The share must really be mounted over NFS, otherwise the run fails instead of filling the local disk.
- A missing, empty or stale snapshot fails the run; a stale copy would hide that snapshotting stopped.
- The bundle is written to a temporary name, synced, renamed, then read back from disk: hash, required members
  (the CA keys and the token) and snapshot size are compared. A bundle that fails is removed.
- Retention runs after verification and keeps `rke2_etcd_offsite_keep` bundles. If the new bundle is smaller than the
  previous good one by more than `rke2_etcd_offsite_shrink_pct`, nothing is pruned and the run reports a failure; the new
  bundle is kept either way.
- A metric file for the node exporter textfile collector reports last run, last success, snapshot age and retention state.

## Inputs

See `defaults/main.yml`: NFS server and path (the server value is an example; set your own), mount point, bundles kept,
shrink tolerance, maximum snapshot age, and the hours and staggered minute of the timer (keep the hours in step with
`rke2_etcd_snapshot_schedule`).

## Needs

Control-plane nodes of an RKE2 cluster with local snapshots enabled (see `rke2_server`), an NFS export writable by root from them,
and `node_exporter_textfile_dir` in the inventory.
