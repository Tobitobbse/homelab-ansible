# rancher

Rancher, the multi-cluster management UI, installed through `helm_release` on a cluster of its own.

- Refuses to install with a missing or placeholder bootstrap password (at least 12 characters).
- The rendered values contain that password: mode 0600 and no diff output.
- Waits for the Deployment, then prints how to reach it. Change the password at the first login.
- Before a version jump it takes an etcd snapshot, copies it to the control node and reads the copy
  back; an older version than the running one is refused.
- Attach other clusters afterwards with `rancher_import`.

## Inputs (inventory)

`rancher_version`, `rancher_namespace`, `rancher_repo`, `rancher_hostname`, `rancher_replicas`,
`rancher_tls_source`, `rancher_bootstrap_password` (vault), plus the play variables
`target_cluster` and `target_kubeconfig`, the map `cluster_kubeconfigs` and `helm_values_dir`. For
the snapshot: `rancher_etcd_host`, `rancher_etcd_snapshot_dir`, `rancher_rke2_bin`,
`rancher_snapshot_copy_dir` and `rancher_snapshot_copies`.

## Needs

A cluster with an ingress controller, `kubectl_bin` and the `helm_release` role. With
`rancher_tls_source: letsEncrypt` or a requested certificate, cert-manager must already run on
that cluster; this repository does not install it. Rancher keeps its state in the cluster's own
etcd, so back that up.
