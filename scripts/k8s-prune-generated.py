#!/usr/bin/env python3
# k8s-prune-generated.py: deletes only the ConfigMap generations of a kustomization that nothing
# names any more (not the current hash, not one a Pod or ReplicaSet still references). --plan reads,
# --delete deletes, --self-test runs the built-in test cases.
import json, re, subprocess, sys

try:
    import yaml
except ImportError:
    print("REFUSED PyYAML missing (apt install python3-yaml)")
    sys.exit(2)

HASH = "[245-9bcdfghkmt]{10}"
WORKLOAD_KINDS = "pods,replicasets,deployments,statefulsets,daemonsets,jobs,cronjobs,replicationcontrollers"

class Refused(Exception):
    pass

# Finds the ConfigMap generators of a kustomization that append a content hash to the name.
def hashed_generators(kustomization):
    off = bool((kustomization.get("generatorOptions") or {}).get("disableNameSuffixHash"))
    out = []
    for g in kustomization.get("configMapGenerator") or []:
        opt = (g.get("options") or {}).get("disableNameSuffixHash")
        if not (opt if opt is not None else off):
            out.append(g["name"])
    return out

# The generation the kustomization builds now: never deleted.
def current(generators, rendered):
    out = {}
    for gen in generators:
        pat = re.compile(rf"^{re.escape(gen)}-{HASH}$")
        hits = [o for o in rendered if o.get("kind") == "ConfigMap" and pat.match(o["metadata"]["name"])]
        if len(hits) != 1:
            raise Refused(f"the render holds {len(hits)} ConfigMaps for generator {gen} "
                          f"(expected exactly one named {gen}-<hash>) — the names would be guesses")
        m = hits[0]["metadata"]
        out[gen] = (m.get("namespace", "default"), m["name"], m.get("labels") or {})
    return out

def pod_spec(o):
    s = o.get("spec") or {}
    if o.get("kind") == "Pod":
        return s
    if o.get("kind") == "CronJob":
        return (((s.get("jobTemplate") or {}).get("spec") or {}).get("template") or {}).get("spec") or {}
    return (s.get("template") or {}).get("spec") or {}

# Names a Pod or ReplicaSet still mounts or reads: a rollout in progress may still use an older generation.
def references(workloads):
    refs = {}
    for o in workloads:
        s = pod_spec(o)
        names = []
        for v in s.get("volumes") or []:
            if (v.get("configMap") or {}).get("name"):
                names.append(v["configMap"]["name"])
            for src in (v.get("projected") or {}).get("sources") or []:
                if (src.get("configMap") or {}).get("name"):
                    names.append(src["configMap"]["name"])
        for c in (s.get("containers") or []) + (s.get("initContainers") or []) + (s.get("ephemeralContainers") or []):
            for e in c.get("envFrom") or []:
                if (e.get("configMapRef") or {}).get("name"):
                    names.append(e["configMapRef"]["name"])
            for e in c.get("env") or []:
                if ((e.get("valueFrom") or {}).get("configMapKeyRef") or {}).get("name"):
                    names.append(e["valueFrom"]["configMapKeyRef"]["name"])
        tag = f"{o.get('kind')}/{o['metadata']['name']}"
        if o.get("kind") == "ReplicaSet" and (o.get("spec") or {}).get("replicas") == 0:
            tag += " (replicas 0: rollback history)"
        for n in names:
            refs.setdefault(n, []).append(tag)
    return refs

# Delete candidates are the generations that are neither current nor referenced. Anything unclear is kept.
def plan(generators, cur, live_by_ns, workloads_by_ns):
    rows, delete = [], []
    for gen in generators:
        ns, cur_name, cur_labels = cur[gen]
        pat = re.compile(rf"^{re.escape(gen)}-{HASH}$")
        refs = references(workloads_by_ns.get(ns, []))
        live = sorted((c for c in live_by_ns.get(ns, []) if pat.match(c["metadata"]["name"])),
                      key=lambda c: c["metadata"].get("creationTimestamp", ""))
        bundle_refs = [n for n in refs if pat.match(n)]
        gen_delete = []
        for c in live:
            m = c["metadata"]
            name = m["name"]
            labels = m.get("labels") or {}
            if name == cur_name:
                rows.append(("current", name, f"{ns}, what the repository renders now"))
            elif any(labels.get(k) != v for k, v in cur_labels.items()):
                rows.append(("keep", name, f"{ns}, lacks a label of this bundle "
                             f"({', '.join(f'{k}={v}' for k, v in cur_labels.items())})"))
            elif m.get("ownerReferences"):
                rows.append(("keep", name, f"{ns}, owned by "
                             f"{', '.join(r.get('kind', '?') + '/' + r.get('name', '?') for r in m['ownerReferences'])}"))
            elif name in refs:
                rows.append(("keep", name, f"{ns}, named by {', '.join(sorted(set(refs[name])))}"))
            else:
                rows.append(("DELETE", name, f"{ns}, created {m.get('creationTimestamp', '?')}, "
                             f"no workload in {ns} names it"))
                gen_delete.append((ns, name))
        if cur_name not in [c["metadata"]["name"] for c in live]:
            rows.append(("current", cur_name, f"{ns}, not live yet — the next apply creates it"))
        if gen_delete and not bundle_refs:
            raise Refused(f"generator {gen}: {len(gen_delete)} ConfigMaps look unused, but no workload in "
                          f"{ns} names ANY ConfigMap {gen}-<hash> — either the bundle is not running or the "
                          f"reference scan is broken, and 'unused' is not a measurement then")
        delete += gen_delete
    return rows, delete

def kubectl(k, *args):
    r = subprocess.run([k, *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise Refused(f"kubectl {' '.join(args[:3])} … failed (exit {r.returncode}): "
                      f"{(r.stderr.strip().splitlines() or ['no output'])[-1]}")
    return r.stdout

def read_cluster(k, namespaces):
    live, work = {}, {}
    for ns in namespaces:
        live[ns] = json.loads(kubectl(k, "-n", ns, "get", "configmaps", "-o", "json"))["items"]
        work[ns] = json.loads(kubectl(k, "-n", ns, "get", WORKLOAD_KINDS, "-o", "json"))["items"]
    return live, work

# --plan only reads; --delete removes the candidates and prints each one.
def run(directory, k, delete, dry_run):
    kust = yaml.safe_load(open(f"{directory.rstrip('/')}/kustomization.yaml"))
    gens = hashed_generators(kust)
    if not gens:
        print(f"{directory}: no configMapGenerator with a hash suffix — nothing a generator leaves behind")
        return 0
    rendered = [o for o in yaml.safe_load_all(kubectl(k, "kustomize", directory)) if o]
    cur = current(gens, rendered)
    namespaces = sorted({ns for ns, _, _ in cur.values()})
    rows, names = plan(gens, cur, *read_cluster(k, namespaces))
    print(f"{directory}: generators with a hash suffix: {', '.join(gens)} (namespace {', '.join(namespaces)})")
    for verdict, name, detail in rows:
        print(f"  {verdict:<8} {name:<40} {detail}")
    keep = sum(1 for v, _, _ in rows if v == "keep")
    if not names:
        print(f"nothing to delete ({keep} kept)")
        return 0
    if not delete:
        print(f"{len(names)} to delete, {keep} kept — plan only; --delete deletes exactly these after reading the cluster again")
        return 1
    _, again = plan(gens, cur, *read_cluster(k, namespaces))
    final = [n for n in names if n in again]
    for ns, name in names:
        if (ns, name) not in again:
            print(f"  kept     {name:<40} became referenced or changed between the two reads")
    rc = 0
    for ns in namespaces:
        batch = [name for n, name in final if n == ns]
        if batch:
            extra = [f"--dry-run={dry_run}"] if dry_run else []
            print(kubectl(k, "-n", ns, "delete", "configmap", *extra, *batch).rstrip())
            rc = 1
    return rc

# Built-in test cases, run before any deletion: a planner that fails them deletes nothing.
def self_test():
    L = {"app.kubernetes.io/part-of": "example-app", "app.kubernetes.io/managed-by": "kustomize"}
    kust = {"namespace": "apps", "configMapGenerator": [
        {"name": "example-app-web", "files": ["web/index.html"]},
        {"name": "example-app-fixed", "files": ["x"], "options": {"disableNameSuffixHash": True}}]}

    def cm(name, labels=L, owner=None):
        md = {"name": name, "namespace": "apps", "labels": dict(labels), "creationTimestamp": "2000-01-01T00:00:00Z"}
        if owner:
            md["ownerReferences"] = [{"kind": "Deployment", "name": owner}]
        return {"kind": "ConfigMap", "metadata": md}

    def dep(kind, name, spec, replicas=None):
        o = {"kind": kind, "metadata": {"name": name}, "spec": {}}
        if kind == "Pod":
            o["spec"] = spec
        elif kind == "CronJob":
            o["spec"] = {"jobTemplate": {"spec": {"template": {"spec": spec}}}}
        else:
            o["spec"] = {"template": {"spec": spec}}
        if replicas is not None:
            o["spec"]["replicas"] = replicas
        return o

    vol = lambda n: {"volumes": [{"name": "v", "configMap": {"name": n}}]}
    cur_name = "example-app-web-t7c9b2kd5m"
    rendered = [cm(cur_name), cm("example-app-fixed")]
    running = dep("Pod", "example-app-1", vol(cur_name))
    gens = hashed_generators(kust)
    fails = []

    def outcome(live, work):
        try:
            return plan(gens, current(gens, rendered), {"apps": live}, {"apps": work})[1]
        except Refused:
            return "refused"

    if gens != ["example-app-web"]:
        fails.append(f"hashed_generators: {gens} — a generator with disableNameSuffixHash must be left out")
    if hashed_generators({"generatorOptions": {"disableNameSuffixHash": True},
                          "configMapGenerator": [{"name": "a"}, {"name": "b", "options": {"disableNameSuffixHash": False}}]}) != ["b"]:
        fails.append("hashed_generators: a per-generator disableNameSuffixHash: false must win over generatorOptions")

    must_delete = {
        "an old generation nothing names (example-app-web-b6m2tk9c4h)":
            ([cm(cur_name), cm("example-app-web-b6m2tk9c4h")], [running]),
    }
    must_keep = {
        "the name the repository renders now": ([cm(cur_name)], [running]),
        "named by a ReplicaSet scaled to 0 (rollback history)":
            ([cm(cur_name), cm("example-app-web-5dk8t2bgc7")], [running, dep("ReplicaSet", "rs-old", vol("example-app-web-5dk8t2bgc7"), 0)]),
        "named by a Pod through envFrom":
            ([cm(cur_name), cm("example-app-web-5dk8t2bgc7")], [running, dep("Pod", "p", {"containers": [{"envFrom": [{"configMapRef": {"name": "example-app-web-5dk8t2bgc7"}}]}]})]),
        "named by an initContainer through env valueFrom":
            ([cm(cur_name), cm("example-app-web-5dk8t2bgc7")], [running, dep("Pod", "p", {"initContainers": [{"env": [{"name": "X", "valueFrom": {"configMapKeyRef": {"name": "example-app-web-5dk8t2bgc7", "key": "k"}}}]}]})]),
        "named by a projected volume in a StatefulSet":
            ([cm(cur_name), cm("example-app-web-5dk8t2bgc7")], [running, dep("StatefulSet", "s", {"volumes": [{"name": "v", "projected": {"sources": [{"configMap": {"name": "example-app-web-5dk8t2bgc7"}}]}}]})]),
        "named by a CronJob's job template":
            ([cm(cur_name), cm("example-app-web-5dk8t2bgc7")], [running, dep("CronJob", "c", vol("example-app-web-5dk8t2bgc7"))]),
        "lacks the bundle's part-of label":
            ([cm(cur_name), cm("example-app-web-5dk8t2bgc7", labels={"app.kubernetes.io/managed-by": "kustomize"})], [running]),
        "has an ownerReference":
            ([cm(cur_name), cm("example-app-web-5dk8t2bgc7", owner="x")], [running]),
        "a suffix that is no kustomize hash (vowel)": ([cm(cur_name), cm("example-app-web-aaaaaaaaaa")], [running]),
        "a longer name that only starts like the generator":
            ([cm(cur_name), cm("example-app-web-extra-5dk8t2bgc7")], [running]),
        "a generator with a fixed name": ([cm(cur_name), cm("example-app-fixed-5dk8t2bgc7")], [running]),
    }
    for what, (live, work) in must_delete.items():
        got = outcome(live, work)
        if got != [("apps", "example-app-web-b6m2tk9c4h")]:
            fails.append(f"must delete exactly the old generation: {what} — got {got}")
        else:
            print(f"OK   self-test: deletes — {what}")
    for what, (live, work) in must_keep.items():
        got = outcome(live, work)
        if got != []:
            fails.append(f"must keep: {what} — got {got}")
        else:
            print(f"OK   self-test: keeps — {what}")
    if outcome([cm(cur_name), cm("example-app-web-b6m2tk9c4h")], []) != "refused":
        fails.append("must refuse: something looks unused but no workload names any ConfigMap of the generator (broken scan)")
    else:
        print("OK   self-test: refuses when the reference scan sees no workload of the bundle")
    if outcome([cm(cur_name)], []) != []:
        fails.append("must be quiet: nothing to delete and nothing running (fresh cluster, --check before the first apply)")
    else:
        print("OK   self-test: quiet on a bundle that is not applied yet")
    try:
        current(gens, [cm("example-app-fixed")])
        fails.append("must refuse: the render holds no ConfigMap for a hashed generator")
    except Refused:
        print("OK   self-test: refuses a render without the generator's ConfigMap")
    root = __file__.rsplit("/scripts/", 1)[0] if "/scripts/" in __file__ else "."
    rc = main([f"{root}/path/to/kustomization/", "--plan", "--kubectl=/nonexistent/kubectl"])
    if rc != 2:
        fails.append(f"must refuse with exit 2 when the kubectl binary does not exist — got {rc}")
    else:
        print("OK   self-test: refuses (exit 2) when the kubectl binary does not exist")
    for f in fails:
        print(f"FAIL self-test of k8s-prune-generated.py — the selection itself is broken: {f}")
    return 1 if fails else 0

def main(argv):
    if "--self-test" in argv:
        return self_test()
    args = [a for a in argv if not a.startswith("--")]
    opts = [a for a in argv if a.startswith("--")]
    known = {"--delete", "--plan"} | {a for a in opts if a.startswith(("--kubectl=", "--dry-run="))}
    if "--plan" in opts and "--delete" in opts:
        print("REFUSED --plan and --delete contradict each other")
        return 2
    if len(args) != 1 or set(opts) - known:
        print("usage: k8s-prune-generated.py <kustomization dir> [--delete [--dry-run=server]] [--kubectl=<path>] | --self-test")
        return 2
    k = next((a.split("=", 1)[1] for a in opts if a.startswith("--kubectl=")), "kubectl")
    dry = next((a.split("=", 1)[1] for a in opts if a.startswith("--dry-run=")), "")
    if dry and dry != "server":
        print("REFUSED --dry-run only takes 'server': a client dry run would not ask the API server anything")
        return 2
    try:
        return run(args[0], k, "--delete" in opts, dry)
    except Refused as e:
        print(f"REFUSED {e} — nothing deleted")
        return 2
    except Exception as e:
        print(f"REFUSED {type(e).__name__}: {e} — stopped; any deletion that already ran is printed above")
        return 2

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
