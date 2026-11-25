# SSH public key registry

**Every public key that grants access to a machine lives here.** If a key is not in this directory,
it does not open a door: `roles/users` sets each account's `authorized_keys` to exactly the matching
files (`exclusive: true`) and removes everything else.

## Naming: one key per connection

```
<source-user>@<source-host>--<destination-user>@<destination-host>_ed25519.pub
```

Read it left to right as "who, from where, may log in as whom, where":

```
operator@control-1--automation@server-1_ed25519.pub   Ansible, run by operator, to server-1
operator@control-1--admin@lb-1_ed25519.pub      operator to the admin account on lb-1
```

The key's comment carries the same string, so `ssh-add -l` and an `authorized_keys` file are
readable without this document.

## How it is consumed

For user `U` on host `H`, `roles/users` authorizes exactly the files matching `*--U@H_ed25519.pub`.
Revoking access is `git rm` of one file plus a playbook run; granting it is adding one file. The
history of this directory is the access history.

## How it is filled

`playbooks/ssh-keys.yml` (`roles/ssh_keys`) generates one key pair per connection on the control
node and copies the public half in here. It stops until the new `.pub` files are committed: a key
that only exists on disk would be authorized by the next run and missing from the history.

Private keys never enter the repository. Only `.pub` files belong here.
