# tang

A Tang server for network-bound disk encryption (clevis). A machine whose root disk is bound to it
unlocks at boot while it can reach the server; a stolen disk on its own opens nothing.

- Tang holds no secret about a disk; it answers a key exchange. Its keys are generated once and
  never replaced, because a new key set would orphan every disk bound to the old one.
- Only the clients in `tang_clients` (and loopback) may connect: systemd `IPAddressDeny=any` plus
  `IPAddressAllow` on the socket and on every per-connection service.
- After the install the role reads the advertisement back and fails unless it is a signed key set,
  then prints the signing-key thumbprint a client pins with `clevis luks bind`.
- Keep a passphrase slot on every bound disk as the fallback.
