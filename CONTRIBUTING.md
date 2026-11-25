# Contributing

Improvements are welcome: bug reports, fixes, and better explanations alike.

- **Issues:** describe what you ran, what you expected, and what happened (Ansible version, target
  OS, the relevant part of the output).
- **Pull requests:** keep them small and focused. Run the checks before you open one:

  ```bash
  for t in $(find ansible/roles -path '*tests*' -name '*.py'); do python3 -I "$t" || echo "FAILED: $t"; done
  python3 scripts/prom.py --self-test
  python3 scripts/k8s-prune-generated.py --self-test
  cd ansible && ansible-galaxy collection install -r requirements.yml \
    && for p in playbooks/*.yml; do ansible-playbook --syntax-check "$p"; done && ansible-lint
  ```

- **Explain why.** A changed default needs its reason in the role's README.md, not only in the
  commit message.
- **Tests for new checks.** Add an input that makes the new check fail, next to one that passes.

This repository is generated from a private one. Accepted changes are carried over there and come
back with the next sync, so a merged pull request may reappear as part of a sync commit.
