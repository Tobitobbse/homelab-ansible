# users

Accounts from one list, and `authorized_keys` set to exactly the public keys committed to the key
registry (`ansible/files/authorized_keys/`).

- Every account is described once in `managed_users` (name, comment, groups, `sudo_nopasswd`,
  optional `password_hash` from your vault file).
- `authorized_keys` is replaced, not appended to (`exclusive: true`): a key that is not in git does
  not open the door, and the history of the registry is the access history.
- A user with no matching key in the registry is not touched; the play stops instead, because an
  empty `authorized_keys` would lock the account out.
- Passwordless sudo is one file per user in `/etc/sudoers.d`, validated with `visudo -cf` before it
  is installed.
- A `password_hash` that is not a crypt hash is refused.

Run `playbooks/ssh-keys.yml` first and commit what it writes into the registry.
