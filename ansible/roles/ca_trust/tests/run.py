#!/usr/bin/env python3
# roles/ca_trust: the cluster CA in the system trust store. See the role's README.md.
import copy
import json
import pathlib
import sys

import yaml

TASKS = pathlib.Path(__file__).resolve().parents[1] / "tasks" / "main.yml"
WANT = r"--output=jsonpath={.data.ca\.crt}"
FORBIDDEN = ("tls.key", r"tls\.key", "from_json")

def judge(tasks):
    problems = []
    reads = [t for t in tasks if isinstance(t, dict)
             and "get" in ((t.get("ansible.builtin.command") or {}).get("argv") or [])
             and "secret" in ((t.get("ansible.builtin.command") or {}).get("argv") or [])]
    if len(reads) != 1:
        return [f"expected exactly one task that reads a secret, found {len(reads)}"]
    argv = [str(a) for a in reads[0]["ansible.builtin.command"]["argv"]]
    if argv[-1] != WANT:
        problems.append(f"the read ends in {argv[-1]!r}, not {WANT!r}")
    if any(a in ("-o", "--output") or a.startswith("-o") or (a.startswith("--output") and a != WANT) for a in argv[:-1]):
        problems.append("the read carries a second output option")
    dumped = json.dumps(tasks)
    for bad in FORBIDDEN:
        if bad in dumped:
            problems.append(f"the tasks mention {bad!r}")
    return problems

def main():
    tasks = yaml.safe_load(TASKS.read_text())
    bad = 0
    p = judge(tasks)
    if p:
        bad += 1
        print("FAIL real tasks/main.yml:", "; ".join(p))

    def with_(f):
        t = copy.deepcopy(tasks)
        for x in t:
            if isinstance(x, dict):
                f(x)
        return t

    def set_last(x):
        if "get" in ((x.get("ansible.builtin.command") or {}).get("argv") or []):
            x["ansible.builtin.command"]["argv"][-1] = "--output=json"

    def whole_data(x):
        if "get" in ((x.get("ansible.builtin.command") or {}).get("argv") or []):
            x["ansible.builtin.command"]["argv"][-1] = "--output=jsonpath={.data}"

    def key_field(x):
        if "get" in ((x.get("ansible.builtin.command") or {}).get("argv") or []):
            x["ansible.builtin.command"]["argv"][-1] = r"--output=jsonpath={.data.tls\.key}"

    def from_json_copy(x):
        if x.get("name") == "Install the CA":
            x["ansible.builtin.copy"]["content"] = "{{ (_ca_trust_crt_b64.stdout | from_json).data['ca.crt'] | b64decode }}"

    def key_in_copy(x):
        if x.get("name") == "Install the CA":
            x["ansible.builtin.copy"]["content"] = "{{ x['tls.key'] | b64decode }}"

    def extra_output(x):
        if "get" in ((x.get("ansible.builtin.command") or {}).get("argv") or []):
            x["ansible.builtin.command"]["argv"].insert(-1, "-o")

    mutants = {
        "whole secret as json": set_last,
        "the whole .data map": whole_data,
        "jsonpath on tls.key": key_field,
        "from_json on the copy": from_json_copy,
        "tls.key in the copy": key_in_copy,
        "a second output option": extra_output,
    }
    for name, f in mutants.items():
        if not judge(with_(f)):
            bad += 1
            print(f"FAIL mutant not caught: {name}")
    if bad:
        return 1
    print(f"OK   all 1 cases, all {len(mutants)} mutants caught")
    return 0

if __name__ == "__main__":
    sys.exit(main())
