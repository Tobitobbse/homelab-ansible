# qemu_guest_agent

Installs the QEMU guest agent in a VM and proves that the hypervisor can reach it. The hypervisor uses the agent for clean
shutdowns, to freeze file systems during a backup, and to read the guest's addresses.

## How it guards itself

- It refuses to install when the agent's virtio port is missing: the VM option is off, and a service without a channel
  starts and silently does nothing. The option takes effect after a full stop and start of the VM, not a reboot from inside.
- It reads the service state back instead of trusting the start task.
- With `qemu_guest_agent_vmid` set it asks the hypervisor (`pvesh`, delegated to a cluster node) to ping the agent, after
  checking that the VM id matches exactly one guest.

## Inputs

See `defaults/main.yml`: the VM id (empty skips the hypervisor-side check), the hypervisor node to ask (default: first of
`hypervisors`) and the port device path.

## Needs

A VM on a Proxmox-style hypervisor with the guest agent option enabled; for the ping, the hypervisor in the inventory.
