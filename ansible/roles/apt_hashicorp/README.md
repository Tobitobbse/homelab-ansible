# apt_hashicorp

The HashiCorp apt repository on a host: the signing key through `apt_signing_key`, a deb822 `.sources`
file whose `Signed-By` names that key, and a package index refresh.

- The key is trusted for this repository only (`Signed-By`), not for everything apt knows.
- The pin is `hashicorp_apt_key_fingerprint`. A rotation is a reviewed change to that line, confirmed
  from a second source.
- Suite and architecture come from facts, so one role serves several releases.
- A hand-written legacy `.list` file is removed, because two entries for one repository make apt warn.

## Inputs

| Variable | Meaning |
|---|---|
| `hashicorp_apt_key_fingerprint` | the pinned fingerprint |
| `hashicorp_apt_keyring` | where the binary keyring is installed |
| `hashicorp_apt_key_url`, `hashicorp_apt_uri` | built from `artifact_base_hashicorp_apt` in the inventory: the vendor itself, or a caching mirror |

## Needs

`roles/apt_signing_key`; `gpg` on the host; `artifact_base_hashicorp_apt` defined in `group_vars`.
Run it with `playbooks/apt-hashicorp.yml`.
