#!/usr/bin/env python3
# Plan for the PBS verify job: what has to run so that the job equals `want`.
# stdin:  {"current": <output of `proxmox-backup-manager verify-job list --output-format json`, as text>,
#          "want": {"id": ..., "store": ..., "schedule": ..., "outdated-after": ...}}
# stdout: {"action": "none"|"create"|"update", "args": [...], "diff": {key: [old, new]}}
# Only the keys in `want` are managed. Input that cannot be parsed exits 2 with the
# reason; it is never read as an empty job list.
import json
import sys

# The managed keys. Any other key on the live job (comment, namespace, threads) is left alone.
KEYS = ("store", "schedule", "outdated-after")

# An empty or non-list answer refuses instead of planning a create: creating a job that already
# exists would fail, and "nothing printed" must never read as "no job".
def plan(current_text, want):
    if not current_text.strip():
        raise ValueError("verify-job list printed nothing; refusing to treat that as 'no job'")
    jobs = json.loads(current_text)
    if not isinstance(jobs, list):
        raise ValueError("verify-job list is not a JSON list")
    job_id = want["id"]
    live = [j for j in jobs if j.get("id") == job_id]
    if len(live) > 1:
        raise ValueError(f"{len(live)} jobs named {job_id}")
    if not live:
        args = ["verify-job", "create", job_id]
        diff = {}
        for k in KEYS:
            args += [f"--{k}", str(want[k])]
            diff[k] = [None, want[k]]
        return {"action": "create", "args": args, "diff": diff}
    # str() on both sides: the CLI may print a number with or without quotes.
    diff = {k: [live[0].get(k), want[k]] for k in KEYS if str(live[0].get(k)) != str(want[k])}
    if not diff:
        return {"action": "none", "args": [], "diff": {}}
    args = ["verify-job", "update", job_id]
    for k in diff:
        args += [f"--{k}", str(want[k])]
    return {"action": "update", "args": args, "diff": diff}

if __name__ == "__main__":
    try:
        data = json.load(sys.stdin)
        print(json.dumps(plan(data["current"], data["want"])))
    except (ValueError, KeyError) as e:
        print(f"verify_job_plan: {e}", file=sys.stderr)
        sys.exit(2)
