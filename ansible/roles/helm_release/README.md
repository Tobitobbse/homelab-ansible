# helm_release

An idempotent `helm upgrade --install`, meant to be included from other roles.

- Reads what is deployed (chart, version, values) and compares it with what is wanted; nothing runs
  when they match, so `changed` means something changed.
- Values come from a rendered file outside the repository (they may carry a password), never from
  `--set` on the command line, where they would be visible in the process list.
- Prints the exact command, so it can be reproduced by hand.
- Inputs: `helm_release_name`, `_chart`, `_repo`, `_version`, `_namespace`, `_values_file` and more;
  see `defaults/main.yml`.
