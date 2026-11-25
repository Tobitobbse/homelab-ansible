# pbs_verify_job

A Proxmox Backup Server verify job kept as code, so a rebuilt backup server verifies its chunks
again instead of silently not.

- Reads the existing jobs (also in `--check`), plans the change with `files/verify_job_plan.py`
  (pure, no side effects), creates or updates only the keys that differ, reads the jobs back, and
  asserts that nothing is left to do.
- Only the keys in the role's variables are managed. Other settings on the live job are left alone.
- In `--check` it reports the plan instead of applying it.

## Inputs

`pbs_verify_job_id`, `pbs_verify_job_store`, `pbs_verify_job_schedule`,
`pbs_verify_job_outdated_after` (see `defaults/main.yml`). Adjust the datastore name to yours.
