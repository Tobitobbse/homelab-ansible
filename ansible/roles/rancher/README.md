# rancher

Rancher, the multi-cluster management UI, installed through `helm_release` on a cluster of its own.

- Refuses to install with a missing or placeholder bootstrap password (at least 12 characters).
- The rendered values contain that password: mode 0600 and no diff output.
- Waits for the Deployment, then prints how to reach it. Change the password at the first login.
- Attach other clusters afterwards with `rancher_import`.

## Inputs (inventory)

`rancher_version`, `rancher_namespace`, `rancher_repo`, `rancher_hostname`, `rancher_replicas`,
`rancher_tls_source`, `rancher_bootstrap_password` (vault), plus the play variables
`target_cluster` and `target_kubeconfig`, the map `cluster_kubeconfigs` and `helm_values_dir`.

## Needs

A cluster with an ingress controller, `kubectl_bin` and the `helm_release` role. With
`rancher_tls_source: letsEncrypt` or a requested certificate, cert-manager must already run on
that cluster; this repository does not install it. Rancher keeps its state in the cluster's own
etcd, so back that up.
