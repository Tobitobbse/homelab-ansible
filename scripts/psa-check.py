#!/usr/bin/env python3
# psa-check.py: checks the pod templates of a rendered chart, or of the workloads in a cluster, against the Pod Security level of their namespace (--rendered <namespace> reads helm template output on stdin; --self-test runs the built-in cases).
import json
import subprocess
import sys

import yaml

CAPS = {"AUDIT_WRITE", "CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "KILL", "MKNOD", "NET_BIND_SERVICE", "SETFCAP",
        "SETGID", "SETPCAP", "SETUID", "SYS_CHROOT"}
SYSCTLS = {"kernel.shm_rmid_forced", "net.ipv4.ip_local_port_range", "net.ipv4.ip_unprivileged_port_start",
           "net.ipv4.tcp_syncookies", "net.ipv4.ping_group_range", "net.ipv4.ip_local_reserved_ports",
           "net.ipv4.tcp_keepalive_time", "net.ipv4.tcp_fin_timeout", "net.ipv4.tcp_keepalive_intvl",
           "net.ipv4.tcp_keepalive_probes"}
RESTRICTED_VOLUMES = {"configMap", "csi", "downwardAPI", "emptyDir", "ephemeral", "persistentVolumeClaim", "projected", "secret"}

def violations(ps, level):
    v = []
    psc = ps.get("securityContext") or {}
    for k in ("hostNetwork", "hostPID", "hostIPC"):
        if ps.get(k):
            v.append(k)
    for s in psc.get("sysctls") or []:
        if s["name"] not in SYSCTLS:
            v.append(f"sysctl {s['name']}")
    for vol in ps.get("volumes") or []:
        if "hostPath" in vol:
            v.append("hostPath")
        if level == "restricted" and not set(vol) - {"name"} <= RESTRICTED_VOLUMES:
            v.append(f"volume {sorted(set(vol) - {'name'})}")
    for c in (ps.get("containers") or []) + (ps.get("initContainers") or []):
        sc = c.get("securityContext") or {}
        seccomp = (sc.get("seccompProfile") or psc.get("seccompProfile") or {}).get("type")
        if sc.get("privileged"):
            v.append(f"{c['name']}: privileged")
        if set((sc.get("capabilities") or {}).get("add") or []) - CAPS - ({"NET_BIND_SERVICE"} if level == "restricted" else set()):
            v.append(f"{c['name']}: capabilities {sorted((sc.get('capabilities') or {}).get('add'))}")
        if seccomp == "Unconfined":
            v.append(f"{c['name']}: seccomp Unconfined")
        if (sc.get("appArmorProfile") or {}).get("type") == "Unconfined":
            v.append(f"{c['name']}: AppArmor Unconfined")
        if any(p.get("hostPort") for p in c.get("ports") or []):
            v.append(f"{c['name']}: hostPort")
        if level == "restricted":
            if not (sc.get("runAsNonRoot", psc.get("runAsNonRoot"))):
                v.append(f"{c['name']}: runAsNonRoot")
            if sc.get("allowPrivilegeEscalation") is not False:
                v.append(f"{c['name']}: allowPrivilegeEscalation")
            if "ALL" not in ((sc.get("capabilities") or {}).get("drop") or []):
                v.append(f"{c['name']}: capabilities drop ALL")
            if seccomp not in ("RuntimeDefault", "Localhost"):
                v.append(f"{c['name']}: seccomp unset")
    return v

def templates(o):
    s = o["spec"]
    if o["kind"] == "Pod":
        return s
    if o["kind"] == "CronJob":
        return s["jobTemplate"]["spec"]["template"]["spec"]
    return s["template"]["spec"]

def self_test():
    ok = [violations({"containers": [{"name": "c"}]}, "baseline") == [],
          violations({"containers": [{"name": "c", "securityContext": {"capabilities": {"add": ["NET_RAW"]}}}]}, "baseline") != [],
          violations({"containers": [{"name": "c", "securityContext": {"seccompProfile": {"type": "Unconfined"}}}]}, "baseline") != [],
          violations({"volumes": [{"name": "v", "hostPath": {"path": "/"}}], "containers": [{"name": "c"}]}, "baseline") != [],
          violations({"securityContext": {"sysctls": [{"name": "net.ipv4.ping_group_range", "value": "0 1"}]},
                      "containers": [{"name": "c"}]}, "baseline") == [],
          violations({"containers": [{"name": "c"}]}, "restricted") != [],
          rendered([{"kind": "Deployment", "metadata": {"name": "d"}, "spec": {"template": {"spec": {"containers": [
              {"name": "c", "securityContext": {"capabilities": {"add": ["NET_RAW"]}}}]}}}}], "baseline") == 1,
          rendered([{"kind": "ConfigMap", "metadata": {"name": "x"}}], "baseline") == 1,
          rendered([{"kind": "Deployment", "metadata": {"name": "d"}, "spec": {"template": {"spec": {"containers": [
              {"name": "c"}]}}}}], "baseline") == 0,
          rendered([{"kind": "Deployment", "metadata": {"name": "d"}, "spec": {"template": {"spec": {"containers": [
              {"name": "c", "securityContext": {"privileged": True}}]}}}}], "privileged") == 0]
    print("self-test:", "ok" if all(ok) else f"FAIL {ok}")
    return 0 if all(ok) else 1

KINDS = ("Pod", "Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job", "CronJob")

def rendered(docs, level):
    if level in ("", "privileged"):
        print(f"PSA: enforce={level or 'unset'}, nothing to check")
        return 0
    pods = [o for o in docs if isinstance(o, dict) and o.get("kind") in KINDS]
    if not pods:
        print("STOP: the render holds no pod template")
        return 1
    bad = 0
    for o in pods:
        v = violations(templates(o), level)
        if v:
            bad = 1
            print(f"STOP: {o['kind']}/{o['metadata']['name']} would be refused by enforce={level}: {', '.join(v)}")
    print("RENDERED GO" if not bad else "RENDERED STOP")
    return bad

def main():
    if "--self-test" in sys.argv:
        return self_test()
    if "--rendered" in sys.argv:
        ns = sys.argv[sys.argv.index("--rendered") + 1]
        r = subprocess.run(["kubectl", "get", "ns", ns, "-o", "json"], capture_output=True, text=True)
        if r.returncode != 0 and "NotFound" not in r.stderr:
            print(f"STOP: namespace {ns} unreadable: {r.stderr.strip()[:200]}")
            return 2
        labels = json.loads(r.stdout)["metadata"].get("labels", {}) if r.returncode == 0 else {}
        return rendered(list(yaml.safe_load_all(sys.stdin)), labels.get("pod-security.kubernetes.io/enforce", ""))
    with open("namespaces.yaml") as f:
        levels = {d["metadata"]["name"]: d["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] for d in yaml.safe_load_all(f)
                  if d and "pod-security.kubernetes.io/enforce" in d["metadata"]["labels"]}
    r = subprocess.run(["kubectl", "get", "deploy,sts,ds,cronjob,job", "-A", "-o", "json"], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"STOP: kubectl get failed: {r.stderr.strip()[:200]}")
        return 2
    items = json.loads(r.stdout).get("items") or []
    if not items:
        print("STOP: no workload came back -- a broken kubeconfig, not an empty cluster")
        return 2
    bad = 0
    for o in items:
        ns = o["metadata"]["namespace"]
        if ns not in levels or levels[ns] == "privileged" or o["kind"] == "Job" and o["metadata"].get("ownerReferences"):
            continue
        v = violations(templates(o), levels[ns])
        if v:
            bad = 1
            print(f"STOP: {ns}/{o['kind']}/{o['metadata']['name']} would be refused by enforce={levels[ns]}: {', '.join(v)}")
    print("TEMPLATES GO" if not bad else "TEMPLATES STOP")
    return bad

if __name__ == "__main__":
    sys.exit(main())
