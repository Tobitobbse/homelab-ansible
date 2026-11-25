#!/usr/bin/env python3
# roles/common: base setup of an Ubuntu VM: disk growth, a data disk found by its stable id, sshd hardening with guards. See the role's README.md.
import copy
import pathlib
import sys

import yaml

TASKS = pathlib.Path(__file__).resolve().parents[2] / "tasks" / "main.yml"
RESTORE = "Restore the stock apt sources when the proxy is switched off"
POINT = "Point apt at the artifact proxy"
REFRESH = "Refresh the package index after changing sources"

def judge(tasks):
    by = {t.get("name"): t for t in tasks if isinstance(t, dict)}
    problems = []
    for name in (RESTORE, POINT, REFRESH):
        if name not in by:
            return [f"task '{name}' is missing"]
    reg = {n: by[n].get("register") for n in (RESTORE, POINT)}
    if not reg[RESTORE]:
        problems.append("the restore task registers nothing, so nothing can refresh after it")
    if not reg[POINT]:
        problems.append("the switch task registers nothing")
    when = by[REFRESH].get("when")
    when = " ".join(when) if isinstance(when, list) else str(when)
    for n, r in reg.items():
        if r and f"{r} is changed" not in when:
            problems.append(f"the refresh does not wait for '{r} is changed' (task '{n}')")
    return problems

def main():
    tasks = yaml.safe_load(TASKS.read_text())
    bad = 0
    p = judge(tasks)
    if p:
        bad += 1
        print("FAIL real tasks/main.yml:", "; ".join(p))
    def mutate(f):
        t = copy.deepcopy(tasks)
        for x in t:
            if isinstance(x, dict):
                f(x)
        return t
    mutants = {
        "restore without register": lambda x: x.pop("register", None) if x.get("name") == RESTORE else None,
        "refresh ignores the restore": lambda x: x.update(when="_apt_sources is changed") if x.get("name") == REFRESH else None,
        "refresh ignores the switch": lambda x: x.update(when="_apt_restore is changed") if x.get("name") == REFRESH else None,
        "refresh task renamed away": lambda x: x.update(name="x") if x.get("name") == REFRESH else None,
    }
    for name, f in mutants.items():
        if not judge(mutate(f)):
            bad += 1
            print(f"FAIL mutant not caught: {name}")
    if bad:
        return 1
    print(f"OK   all 1 cases, all {len(mutants)} mutants caught")
    return 0

if __name__ == "__main__":
    sys.exit(main())
