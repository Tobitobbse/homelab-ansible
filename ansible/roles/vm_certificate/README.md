# vm_certificate

A certificate from the cluster's own CA for a daemon that runs outside the cluster (a load balancer's
stats page, a hypervisor's web interface). cert-manager only serves Ingress objects, so the
`Certificate` is rendered by hand, applied from the control node, and the signed result is copied to
the machine.

- Everything that talks to Kubernetes is delegated to the control node and runs once.
- The role waits for the generation it just applied, not for any earlier `Ready`, and then checks
  that the signed certificate carries exactly the names that were asked for. Nothing is written
  otherwise.
- `vm_certificate_files` lists what goes where: `cert`, `key`, `combined` (certificate then key) or
  `ca`. The reload command runs once, and only if a file changed.
- Renewal is not automatic: cert-manager renews the secret, but a playbook run copies it. The
  defaults follow cert-manager (duration 2160h, renewal 720h before expiry); lengthen them if your
  playbook runs are rare.

## Inputs

See `defaults/main.yml`. `vm_certificate_name` and `vm_certificate_files` are required.
Addresses a client connects to belong in `vm_certificate_ip_addresses`, otherwise verification by
address fails.

## Needs

cert-manager with a `ClusterIssuer` (default name `lab-ca`, change `vm_certificate_issuer_name`),
and `kubectl_bin`, `kubeconfig_path` and `helm_values_dir` defined for the control node.
