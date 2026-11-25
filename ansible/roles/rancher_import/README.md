# rancher_import

Attaches one existing cluster to Rancher. Call it once per cluster (the playbook loops over
`rancher_import_targets`, a list of `{name, kubeconfig}`).

- Checks first that the target's API answers; a cluster that is unreachable is never registered.
- Logs in to the Rancher API, creates the cluster entry unless it exists, fetches the registration
  token, applies the agent manifest to the target (unless the agent is already there) and waits
  until Rancher reports `active`. Re-running it changes nothing.
- Every task that touches the token or the password has `no_log`.

## Inputs

`rancher_import_name`, `rancher_import_kubeconfig` (required), `rancher_url`,
`rancher_validate_certs`, `rancher_import_timeout` (`defaults/main.yml`); `rancher_admin_user` and
`rancher_admin_password` (vault, at least 12 characters), `rancher_hostname`, `helm_values_dir`,
`kubectl_bin`.

## Needs

A running Rancher (role `rancher`) reachable from the control node, and the target's kubeconfig.
