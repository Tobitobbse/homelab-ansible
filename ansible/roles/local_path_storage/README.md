# local_path_storage

Persistent volumes for a single-node cluster: the local-path provisioner, with its volumes on a
data disk of their own.

- The manifest goes into RKE2's auto-apply directory; there is no helm release.
- The role refuses to continue unless `local_path_storage_path` is a mount point of its own, so
  volumes never land on the root file system.
- The StorageClass is the cluster's only default, with reclaim policy `Retain` by default. The
  role reads both back and fails if there are two defaults or the policy differs.
- An end-to-end probe (tag `storage_probe`) writes a token through a real claim, reads it back
  from the node's file system and cleans up after itself.

## Inputs (`defaults/main.yml`)

`local_path_storage_version`, `_image`, `_helper_image`, `_path`, `_class`, `_default_class`,
`_reclaim_policy`, `_manifest_dir`, `_probe`, `_probe_namespace`. Also read:
`rke2_bin_dir` and `rke2_kubeconfig` from `rke2_common`.

## Needs

A node running RKE2 and a formatted, mounted data disk. A single node has nothing to replicate to:
this is storage without redundancy, so back the data up. On a multi-node cluster use `longhorn`.
