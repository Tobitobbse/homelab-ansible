# ssh_keys

One ed25519 key pair per connection, generated on the control node: (local user, remote user,
destination host). A leaked key opens one account on one host, revoking it is deleting one file,
and the name of the key is its documentation.

- Key names follow `<user>@<source>--<remote user>@<destination>_ed25519.pub`; the public halves
  are copied into the registry in `ansible/files/authorized_keys/`.
- The run stops while a new public half in the registry is not committed: a key that exists only on
  disk would be authorized by the next run of `users` and be missing from the history.
- `ssh_config: true` on a key set writes a Host entry for interactive use.
- Inputs: `ssh_key_sets` and `ssh_key_targets` (and `_root` variants, `ssh_key_pairs` for single
  connections). See `defaults/main.yml`.
