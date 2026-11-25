# homelab-ansible

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![ansible-core 2.16+](https://img.shields.io/badge/ansible--core-2.16%2B-informational.svg)
![Targets: Ubuntu LTS / Debian](https://img.shields.io/badge/targets-Ubuntu%20LTS%20%7C%20Debian-lightgrey.svg)

*Deutsch: [README.de.md](README.de.md)*

**Ansible for a small RKE2 Kubernetes cluster on Proxmox VMs**, with optional load balancers and the
host setup around it. The roles check their preconditions before they change anything and check the
result afterwards; when something does not match, they stop and say why.

Things worth a look: a firewall role that keeps the SSH connection it is applied over, load balancer
maintenance that waits until the peer holds the virtual address, an SSH key registry kept in git, and
test suites that also run deliberately broken copies of the code.

This repository is a curated, generated extract of a larger private infrastructure repository. Each
sync arrives as one commit; there is no older history to dig through.

## Contents

- [Architecture](#architecture)
- [Roles](#roles)
- [Quick start](#quick-start)
- [Design principles](#design-principles)
- [Testing](#testing)
- [Repository layout](#repository-layout)
- [Contributing, security, licence](#contributing-security-licence)

## Architecture

```mermaid
flowchart LR
  A["control node<br/>ansible-playbook"] -->|SSH| S["RKE2 servers<br/>etcd, API"]
  A -->|SSH| W["RKE2 agents<br/>workloads"]
  W --> S
```

Everything else is optional and independent of the rest: load balancers with a virtual address in
front of the API, a time server, plain VMs with a host firewall, Tang for disk unlocking, a quorum
witness for a hypervisor cluster, a backup-server verify job, and Rancher on a separate cluster. The
roles table below lists them; the example inventory has empty groups for the ones it does not use.

## Roles

| Area | Role | What it does | Tested how | Notable technique |
|---|---|---|---|---|
| Cluster | `rke2_common`, `rke2_server`, `rke2_agent` | Node prerequisites, first server bootstraps, further servers and agents join one at a time | offline tests of the kubelet thresholds and the handler unit | kubelet disk thresholds checked against the real disk **before** they are written |
| Cluster | `artifact_proxy_gate` | Lets containerd and the downloads use a caching proxy, per host, only after proving the proxy serves | assertions at run time | refuses the switch instead of degrading silently |
| Cluster | `rke2_etcd_unwedge`, `rke2_etcd_offsite` | A watchdog that frees etcd when `rke2-server` hangs; a timer that copies the etcd snapshots off the cluster | assertions at run time | refuses to install on a host without an RKE2 server, or on a kernel without the wait channel it looks for |
| Cluster | `qemu_guest_agent` | The hypervisor's guest agent | assertions at run time | the agent is read back and pinged through the hypervisor's API |
| Cluster | `longhorn` | Replicated block storage through `helm_release` | read-back after install | pinned settings compared with what the cluster reports |
| Cluster | `local_path_storage`, `cloudnative_pg`, `vertical_pod_autoscaler` | The local-path provisioner on its own data disk; the CloudNativePG operator; a read-only VPA recommender | read-back after install | storage is probed with a real claim: a pod writes, the node must hold exactly that file; the operators check that the API serves their kinds |
| Cluster | `rancher`, `rancher_import` | Optional: Rancher through `helm_release` on a separate management cluster; attaching a downstream cluster | read-back after install | refuses to register a cluster whose API does not answer |
| Cluster | `loki` | Loki as a log store through `helm_release` | read-back after install | refuses to install before its namespace and StorageClass exist |
| Cluster | `helm_release`, `kubectl_apply`, `k8s_tools` | Idempotent Helm releases; `kubectl apply --server-side` with a diff first; pinned client tools with checksums | `k8s-prune-generated.py --self-test` | `changed` only when the cluster really changed |
| Edge | `haproxy_lb` | HAProxy + keepalived pair for the API and ingress | assertions at run time (VIP held exactly once) | no load balancer goes down until the pair has **settled**: the VIP on exactly one, the expected one, confirmed by several consecutive reads |
| Edge | `ca_trust`, `vm_certificate` | The cluster CA in the system trust store; a certificate from it for a daemon outside the cluster | assertions at run time | waits until cert-manager signed the version just applied, then checks the names the certificate really carries |
| Edge | `qdevice_witness`, `pbs_verify_job` | A corosync QDevice witness for a two-node hypervisor cluster; a backup-server verify job as code | assertions at run time | read-backs: qnetd must listen; the job on the server is planned again and must equal the code |
| Hosts | `common`, `shell_aliases` | Base setup: grow the disk, a data disk found by stable id, fstrim, sshd hardening; shell aliases for every interactive shell | offline tests per task file | password login closed only where the connecting user holds a key, then read back from `sshd -T` |
| Hosts | `host_firewall` | nftables input allowlist, one table of its own | assertions at run time | **cannot lock you out**: the run's own SSH source must be allowed, a rollback timer is armed, a **new** SSH connection must get through |
| Hosts | `users`, `ssh_keys` | Accounts from one list; one key pair per connection | assertions at run time | `authorized_keys` is set to **exactly** the committed registry; git history is the access history |
| Hosts | `node_exporter` | node_exporter plus textfile collectors: installed packages, failed units | offline suites with stubs and mutants | a collector that cannot read reports the failure, never a quiet healthy value |
| Hosts | `auto_patch` | Unattended security updates with reboot | patch-age test | proven through `apt-config dump`, not by trusting the config file |
| Hosts | `ntp_server`, `ntp_client` | chrony serving the network; clients that use it | assertions at run time | asks chronyd whether the sources answer, not whether the unit runs |
| Hosts | `log_volume` | Moves `/var/log` onto a volume of its own in phases | read-backs at every step | a disk is written only when proven empty; nothing is deleted until a digest proves the archive equals the original |
| Hosts | `apt_signing_key`, `apt_hashicorp`, `docker` | A vendor apt key installed only when its fingerprint matches the pin; the HashiCorp repository; Docker CE | assertions at run time | the key file may contain **exactly** the approved primary key, so an extra key next to the right one stops the run |
| Hosts | `tang` | Tang for network-bound disk encryption | assertions at run time | reachable only from its clients (systemd `IPAddressAllow`); keys generated once, never replaced |

Every role has a README.md that explains what it does and why; `defaults/main.yml` lists its inputs.

## Quick start

Requirements: a control node with **ansible-core 2.16+** and Python 3.10+; targets on **a current Ubuntu LTS release**
(the Proxmox and backup hosts are Debian-based, as they ship).

```bash
pip install ansible-core ansible-lint pyyaml
git clone <this repository> && cd homelab-ansible/ansible
ansible-galaxy collection install -r requirements.yml

cp -r inventory/example inventory/mine          # edit hosts.yml and group_vars/
ansible-vault create inventory/mine/group_vars/all/vault.yml
#   rke2_token, haproxy_vrrp_password, rancher_bootstrap_password, ...
# In inventory/mine/group_vars/all/vars.yml set rke2_version and the tool versions you tested: the roles carry no pins.

# Preview with --check --diff, then run without it.
ansible-playbook -i inventory/mine/hosts.yml playbooks/ssh-keys.yml --check --diff
ansible-playbook -i inventory/mine/hosts.yml playbooks/hosts.yml --ask-vault-pass --check --diff
```

The playbooks, in the order a new setup needs them:

| Playbook | Hosts | What |
|---|---|---|
| `ssh-keys.yml` | control node | one key pair per connection, public halves into the registry (commit them) |
| `hosts.yml` | all VMs and infrastructure hosts | base setup, accounts, time, metrics, firewall, patching, Tang |
| `loadbalancers.yml` | `load_balancers` | HAProxy + keepalived |
| `rke2.yml` | `rke2_servers`, `rke2_agents` | the cluster |
| `cluster-addons.yml` | control node | Longhorn |
| `platform.yml` | control node | cluster add-ons: storage, operators, Rancher, logging |
| `certificates.yml` | control node, VMs | the cluster CA's trust and certificates for daemons outside the cluster |
| `ntp.yml`, `tang.yml` | `time_servers`, `unlock_servers` | time and network-bound disk unlock on their own |
| `update.yml`, `reboot.yml` | managed VMs | package updates and reboots, one host at a time |
| `optional.yml` | per play: `rke2_servers`, VMs, `firewalled`, `qdevice`, `backup_servers` | opt-in by tag only: etcd backup and watchdog, local-path storage, guest agent, quorum witness, Docker, backup verify job |
| `aliases.yml` | managed VMs | shell aliases |
| `log-volume.yml` | one VM per run (`--limit`) | `/var/log` onto a volume of its own, phase by phase (`--tags prepare`, `activate`, `adopt`, `purge`) |
| `apt-hashicorp.yml` | control node | the HashiCorp apt repository with a pinned key |

The example inventory uses `home.arpa` names and documentation addresses (`192.0.2.0/24`); nothing
in it reaches a real machine.

## Design principles

The roles follow the same pattern. A run starts with assertions about the environment, and nothing is
written while one of them fails. Tasks that only gather information also run under `--check`, so a
preview shows actual values rather than placeholders. After a change, the role reads the state back
from the system itself (the active nftables ruleset, apt's effective configuration, chronyd's source
list, objects in the cluster) and fails with an explanation if it differs. Passwords and tokens come
from Ansible Vault and are hidden from task output. Each role directory has a README that explains its
choices.

## Testing

- **Syntax and lint:** `ansible-playbook --syntax-check` for every playbook against the example
  inventory, and `ansible-lint` (profile and accepted exceptions in `ansible/.ansible-lint` and
  `ansible/.ansible-lint-ignore`).
- **Offline role tests** under `ansible/roles/*/tests/`: plain Python, no target host needed. Many run
  the real role code against stubs of `dpkg`, `systemctl` and the disk tools, and several also run
  **mutants**, copies of the code with one safeguard removed, and expect the suite to notice.
- **Built-in checks:** the artifact proxy checker and the ConfigMap pruner run their built-in test
  cases before they measure or delete, and stop when one fails.
- **Check mode:** the roles are written so that `--check --diff` gives a usable preview.

Run the whole offline set from the repository root:

```bash
for t in $(find ansible/roles -path '*tests*' -name '*.py'); do python3 -I "$t" || echo "FAILED: $t"; done
python3 scripts/prom.py --self-test
python3 scripts/k8s-prune-generated.py --self-test
```

## Repository layout

```
ansible/
  ansible.cfg, requirements.yml, .ansible-lint, .ansible-lint-ignore
  inventory/example/      hosts.yml and group_vars/ with documentation addresses
  playbooks/              the playbooks in the table above
  roles/                  one directory per role with its README.md, tests/ next to the code
  files/authorized_keys/  the public key registry (README inside)
scripts/                  repository checks and helpers, each with --self-test
```

## Contributing, security, licence

Improvements are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). Please report vulnerabilities
privately, see [SECURITY.md](SECURITY.md). Licensed under the MIT licence, see [LICENSE](LICENSE).
