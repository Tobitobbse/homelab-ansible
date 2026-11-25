#!/usr/bin/env python3
# roles/longhorn: compares the settings Longhorn holds with the settings the values say.
# Usage: verify-settings.py <kubectl> <namespace> <expected.json | -> or --self-test.
# Exit codes: 0 all match, 1 a difference, 2 the check itself could not run.
import json
import subprocess
import sys

# Some settings are stored per engine, as JSON ({"v1": "2", "v2": "2"}); the v1 value is the
# one the values file controls.
def normalise(live_value):
    text = "" if live_value is None else str(live_value)
    if text.startswith("{"):
        try:
            per_engine = json.loads(text)
        except ValueError:
            return text, "unparsable JSON"
        if isinstance(per_engine, dict) and "v1" in per_engine:
            return str(per_engine["v1"]), "v1 of " + text
    return text, None

# A missing setting is a failure, not a skip: Longhorn drops names it does not know.
def compare(live, expected):
    lines, bad = [], []
    for name in sorted(expected):
        want = str(expected[name]).lower() if isinstance(expected[name], bool) else str(expected[name])
        if name not in live:
            line = f"MISSING {name}: Longhorn has no such setting (expected {want!r})"
            bad.append(line)
            lines.append(line)
            continue
        got, how = normalise(live[name])
        if got == want:
            lines.append(f"OK      {name} = {got}" + (f"  [{how}]" if how else ""))
        else:
            line = (f"DIFFERS {name}: cluster has {got!r}, the values say {want!r}"
                    + (f"  [{how}]" if how else ""))
            bad.append(line)
            lines.append(line)
    return lines, bad

# Test cases, among them inputs that must fail: an empty live value and unparsable JSON.
def self_test():
    cases = [
        ("plain match", {"auto-salvage": "true"}, {"auto-salvage": True}, 0),
        ("plain mismatch", {"auto-salvage": "false"}, {"auto-salvage": True}, 1),
        ("number as string", {"concurrent-replica-rebuild-per-node-limit": "1"},
         {"concurrent-replica-rebuild-per-node-limit": 1}, 0),
        ("setting Longhorn does not know", {}, {"nodeDrainPolicy": "block"}, 1),
        ("per-engine value matches on v1", {"default-replica-count": '{"v1":"2","v2":"2"}'},
         {"default-replica-count": 2}, 0),
        ("per-engine value differs on v1", {"default-replica-count": '{"v1":"3","v2":"2"}'},
         {"default-replica-count": 2}, 1),
        ("empty live value is not a pass", {"node-drain-policy": ""},
         {"node-drain-policy": "block-if-contains-last-replica"}, 1),
        ("unparsable JSON is not a pass", {"default-replica-count": "{v1:2"},
         {"default-replica-count": 2}, 1),
    ]
    failed = 0
    for name, live, expected, want_bad in cases:
        _, bad = compare(live, expected)
        if len(bad) == want_bad:
            print(f"OK   self-test: {name} ({len(bad)} failure(s), as required)")
        else:
            failed += 1
            print(f"FAIL self-test: {name} — {len(bad)} failure(s), {want_bad} required: {bad}")
    if failed:
        print(f"FAIL {failed} of {len(cases)} self-test cases")
        return 1
    print(f"OK   all {len(cases)} self-test cases")
    return 0

def main(argv):
    if "--self-test" in argv:
        return self_test()
    if len(argv) != 4:
        print("usage: verify-settings.py <kubectl> <namespace> <expected.json> | --self-test")
        return 2
    kubectl, namespace, expected_file = argv[1], argv[2], argv[3]
    expected = json.load(sys.stdin) if expected_file == "-" else json.load(open(expected_file))
    # An empty expectation would "pass" without checking anything: refuse instead.
    if not expected:
        print("ERROR the expected-settings map is empty — nothing would be checked")
        return 2

    proc = subprocess.run([kubectl, "-n", namespace, "get", "settings.longhorn.io", "-o", "json"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        print(f"ERROR kubectl exited {proc.returncode}: {proc.stderr.strip()[:400]}")
        return 2
    try:
        items = json.loads(proc.stdout)["items"]
    except (ValueError, KeyError) as exc:
        print(f"ERROR kubectl output is not a settings list: {exc}")
        return 2
    live = {i["metadata"]["name"]: i.get("value") for i in items}

    lines, bad = compare(live, expected)
    for line in lines:
        print(line)
    if bad:
        print(f"FAIL {len(bad)} of {len(expected)} pinned Longhorn settings differ from the values file")
        return 1
    print(f"OK all {len(expected)} pinned Longhorn settings match the values file")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
