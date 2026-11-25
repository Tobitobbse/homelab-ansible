# kubectl_apply

`kubectl apply --server-side`; the task reports `changed` only when the cluster's objects change.

1. `kubectl diff --server-side` (a server-side dry run, so it also runs in `--check`).
2. A debug line names what differs; in `--check` that line is what reports "changed".
3. Apply only when the diff says something differs.
4. Diff again: a field that a controller rewrites shows up here and is reported.
5. For a kustomization, ConfigMap generations that nothing names any more are deleted by
   `scripts/k8s-prune-generated.py` (plan only in `--check`).

Secrets (`kubectl_apply_secret: true`) are compared and applied under `no_log`; only the exit code
is used.
