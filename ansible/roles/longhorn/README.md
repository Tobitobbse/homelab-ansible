# longhorn

Replicated block storage for the cluster, installed through `helm_release`.

- Every setting this role cares about is set explicitly and read back from the cluster after the
  install (`longhorn_pinned_settings`), because a setting that is applied but never checked fails
  silently.
- The values in `defaults/main.yml` are neutral starting points close to Longhorn's own defaults;
  each one is a decision about your data, so read them before the first install.
- A RecurringJob trims the volumes on `longhorn_trim_cron`.
- Longhorn becomes the default StorageClass; a default flag on a local-path class is removed.
