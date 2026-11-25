# loki

Loki as a log store, installed through `helm_release` in monolithic mode: one pod, filesystem storage
on one volume, no gateway and no caches.

- The role does **not** create the namespace or the StorageClass. Create both first
  (`loki_namespace`, `loki_storage_class`); the role stops with the cause if the class is missing.
- It is opt-in in the playbook (`-e loki_enabled=true`).
- Retention is enforced by the compactor, with a longer period for the streams matched by
  `loki_retention_login_idents` (a regular expression over the `ident` label your shipper sets).
- The image is pinned by digest, the chart by version and checksum.

## Inputs

`defaults/main.yml`: `loki_namespace`, `loki_image`, `loki_chart_sha256`, `loki_retention_hours`,
`loki_retention_login_hours`, `loki_retention_login_idents`, `loki_node`, `loki_volume_size`,
`loki_storage_class`, `loki_resources`. Inventory: `loki_chart_version`, plus the play variables `target_cluster` and
`target_kubeconfig`, the map `cluster_kubeconfigs` and `helm_values_dir`.

## Needs

A cluster, a StorageClass, `kubectl_bin`, the `helm_release` role, and something that ships logs to
Loki (this role installs only the store). The volume is the only copy of the logs: size it for the
retention and back it up if the logs matter.
