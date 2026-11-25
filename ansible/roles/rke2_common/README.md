# rke2_common

Node prerequisites for RKE2 and Longhorn, included by `rke2_server` and `rke2_agent`.

- Packages for Longhorn (iSCSI, NFS client), `iscsid` running, `multipathd` stopped and masked
  (a running multipathd can claim Longhorn volumes).
- Swap off, kernel modules and sysctls for Kubernetes networking.
- `rke2_extra_packages` and `rke2_extra_kernel_modules` add to the minimal set, e.g. `cryptsetup` and
  `dm_crypt` for Longhorn's encrypted volumes.
- `rke2_expose_metrics` (off) binds the control-plane metrics endpoints on all interfaces.
- Kubelet reservations and eviction thresholds as RKE2 configuration. The image clean-up marks are
  checked before they are written (0 < low < high <= 100, and high below the hard eviction
  threshold), because a kubelet that refuses its configuration is a node that left the cluster.
- Optionally `registries.yaml` for containerd mirrors, written only after `artifact_proxy_gate`
  allowed it.

Offline tests in `tests/` run the real tasks with ansible-playbook on localhost.
