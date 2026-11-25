# ca_trust

Installs the certificate authority of the cluster into a machine's trust store, so `apt`, `curl`,
`git`, `helm` and the container runtime accept certificates the cluster signed.

- The CA certificate is read from the cert-manager secret that holds the root. Only the public
  `ca.crt` field is requested; the private key in the same secret never reaches Ansible.
- The read runs once, on the control node (`ca_trust_control_host`), because the machines being
  configured have no kubeconfig and should not need one.
- With `ca_trust_system_store: true` the file lands in `/usr/local/share/ca-certificates` and
  `update-ca-certificates` rebuilds the system bundle. With `false` it is only written to
  `ca_trust_dir`, for one program that names the file itself.
- Processes that are already running keep the old bundle. The role does not restart a container
  runtime for you; restart it in a step of your own choosing.

## Inputs

See `defaults/main.yml`: `ca_trust_dir`, `ca_trust_filename`, `ca_trust_namespace`,
`ca_trust_secret`, `ca_trust_control_host`, `ca_trust_system_store`.

## Needs

cert-manager with a CA `ClusterIssuer` whose root secret exists, and a `kubectl_bin` and
`kubeconfig_path` defined for the control node.
