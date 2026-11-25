# apt_signing_key

Installs a vendor's apt signing key **only when its fingerprint matches a pin**. Other roles import
it once per vendor (`apt_hashicorp`, `docker`), so there is one implementation of the check.

The usual way to add a repository, `curl | gpg --dearmor`, trusts whatever the server answers on that
day. This role fetches the key into a private directory, asks gpg for the fingerprints of the file's
**primary** keys, and compares the list with the pin. Exactly the approved key passes; a missing key,
a different key, or an extra key next to the right one all stop the run before anything is installed.

- The pin is the full 40-digit fingerprint in capitals; the role refuses a short key ID, which gpg
  would never print.
- Exactly one source: `apt_signing_key_url` (https, fetched on the managed host) or
  `apt_signing_key_src` (a file on the control node).
- The file that was checked is the file that is installed (`remote_src`), so a second download cannot
  differ from the first.
- The working directory is a fresh private one and is removed on success and on failure.
- When a vendor rotates its key the message says what to do: confirm the new fingerprint from a source
  other than the download, then change the pin. Never paste the new value from the failing run.

## Inputs

| Variable | Meaning |
|---|---|
| `apt_signing_key_fingerprint` | the pin, 40 hex digits, capitals |
| `apt_signing_key_url` or `apt_signing_key_src` | where the key comes from (exactly one) |
| `apt_signing_key_dest` | where the keyring goes; the repository entry names it in `Signed-By` |
| `apt_signing_key_dearmor` | `true` for a binary `.gpg`, `false` for the armoured file as it is |
| `apt_signing_key_label` | the vendor's name, for task names and messages |
| `apt_signing_key_pin_location` | where the pin lives, for the failure message |

## Needs

`gpg` on the managed host (the role does not install it; `docker` does before it imports this role).
