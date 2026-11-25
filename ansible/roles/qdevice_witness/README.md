# qdevice_witness

The third vote of a two-node Proxmox VE cluster: a small Debian machine running `corosync-qnetd`.
Without a witness, one node rebooting costs the cluster its quorum.

- Installs and enables `corosync-qnetd` and asserts that it listens on TCP 5403, where the nodes
  connect.
- Authorizes each current node's root key for the login that `pvecm qdevice setup` performs. The
  keys are picked out of the cluster's shared `authorized_keys` by their `root@<node>` comment.
- Keys are only added, never removed, and the file is never written exclusively: a mistake there
  can lock the playbook out of a host that has no console. Keys of nodes that left the cluster are
  reported for you to remove deliberately.
- The role does not run `pvecm qdevice setup`; that is done on a cluster node.

## Inputs

`qdevice_witness_packages`, `qdevice_witness_cluster_nodes` (default: the `hypervisors` group),
`qdevice_witness_cluster_authorized_keys`.
