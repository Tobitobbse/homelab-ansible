# rke2_etcd_offsite

Copies the newest RKE2 etcd snapshot, together with what is needed to rebuild a cluster from it, to an NFS share outside
the cluster, so losing a control-plane node does not lose its snapshots too.

## What a bundle holds

A tar file per run and host with the snapshot, the server TLS directory (including the CA keys), the join token and, if present,
the secrets encryption configuration. The tar is streamed through `age` to a public key, so the share only ever receives
ciphertext and no plaintext file is written on the node. The private key belongs in a password manager, not on a machine
that writes or stores bundles.

## How it guards itself

- The share must really be mounted over NFS, otherwise the run fails instead of filling the local disk.
- Without a public age key in `rke2_etcd_offsite_age_recipient` the role stops before it writes anything.
- A missing or stale snapshot, one that does not match the checksum etcd wrote into it, and a missing CA key or token fail
  the run before anything is written.
- The bundle is written to a temporary name and read back: checksum, age header and exact length are compared. Only then
  does it get its final name. A bundle that fails is removed. This does not prove that the private key opens it: decrypt
  one bundle by hand after the first run, and again whenever the key changes.
- Retention runs after verification and keeps at most `rke2_etcd_offsite_keep` bundles and `rke2_etcd_offsite_max_bytes`
  per host, but always the newest two. If the new bundle is smaller than the
  previous good one by more than `rke2_etcd_offsite_shrink_pct`, nothing is pruned and the run reports a failure; the new
  bundle is kept either way.
- A metric file for the node exporter textfile collector reports last run, last success, snapshot age and retention state.

## Inputs

See `defaults/main.yml`: the public age key (empty by default), NFS server and path (the server value is an example; set your
own), mount point, bundles and bytes kept,
shrink tolerance, maximum snapshot age, and the hours and staggered minute of the timer (keep the hours in step with
`rke2_etcd_snapshot_schedule`).

## Needs

Control-plane nodes of an RKE2 cluster with local snapshots enabled (see `rke2_server`), an NFS export writable by root from them,
and `node_exporter_textfile_dir` in the inventory.
