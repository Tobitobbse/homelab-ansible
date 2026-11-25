# host_firewall

An nftables input allowlist for a plain VM, written so that it cannot lock out the SSH session
that applies it.

## What it does

- Keeps its rules in one table of its own (`inet host_firewall`) and never runs `flush ruleset`,
  so container runtimes that keep their own nftables tables are left alone.
- Loads the table atomically: the file creates, deletes and redefines the table in one
  transaction, so there is no moment without rules.
- Drops everything on input except established traffic, loopback, the ICMP a network needs, DHCP
  replies and the entries of `host_firewall_allow`. Dropped packets are logged at a limited rate.
- Refuses to run on a Kubernetes node (a policy-drop input chain breaks pod-to-host traffic) and
  next to an active ufw (two firewalls make every drop ambiguous).
- Covers the host's input chain only: ports a container publishes go through Docker's forwarding
  and bypass it, so filter them in the DOCKER-USER chain or bind them to 127.0.0.1 or an allowed
  interface.

## How it avoids a lockout

1. **Before:** the address this SSH connection arrives from, as the host sees it, must be allowed
   on port 22 by the new rules, or nothing is loaded.
2. **While:** a rollback timer is armed before a changed ruleset is loaded.
3. **Proof:** the connection is closed and a new one opened. Only a new connection passes the new
   input chain. If it gets through, the timer is stopped; if not, the play fails and the timer
   restores the previous ruleset after `host_firewall_rollback_seconds`.

Afterwards the ruleset is read back from the kernel. In `--check` the guard and the kernel's syntax
check run for real; nothing is loaded.

## Inputs

`host_firewall_allow` (required): a list of `{name, port, proto, sources, comment}`; exactly one
entry for port 22. See `defaults/main.yml` and the example in `inventory/example/group_vars/`.
