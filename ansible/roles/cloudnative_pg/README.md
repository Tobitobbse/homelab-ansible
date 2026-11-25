# cloudnative_pg

The CloudNativePG operator for PostgreSQL on Kubernetes, installed through `helm_release`.

- Cluster-wide: one operator for every namespace. The databases are `Cluster` objects you apply
  afterwards.
- After the install the role waits for the operator and asks the API server whether the `Cluster`
  kind is served; it fails if not, because applying a `Cluster` before that produces "no matches
  for kind Cluster", which looks like a typo in the manifest.
- With `artifact_proxy_enabled` the operator image is pulled through a registry mirror (see
  `artifact_proxy_gate`).

## Inputs

`cloudnative_pg_chart_version` and `cloudnative_pg_namespace` (inventory), plus the play variables
`target_cluster` and `target_kubeconfig`, the map `cluster_kubeconfigs` and `helm_values_dir`.
Only with `artifact_proxy_enabled`: `artifact_proxy_host` and `artifact_docker_mirrors`.

## Needs

A cluster, `kubectl_bin` and the `helm_release` role. Backups of the databases are not part of
this role: configure them on the `Cluster` objects.
