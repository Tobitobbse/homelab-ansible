#!/usr/bin/python3 -I
# roles/rke2_etcd_unwedge: a watchdog that frees etcd when rke2-server hangs on its own log pipe. See the role's README.md.
import json
import os
import signal
import subprocess
import sys
import time

# Process start times are read in clock ticks and converted with this.
TICKS = os.sysconf("SC_CLK_TCK")

WCHAN_DEFAULT = "pipe_write,anon_pipe_write"

ACT_STATES = ("activating", "failed")

# All settings come from the environment set by the systemd unit; defaults here match the role's defaults.
def config(env=None):
    e = os.environ if env is None else env

    def num(key, default, cast=int):
        raw = e.get(key)
        if raw is None or raw == "":
            return default
        try:
            return cast(raw)
        except ValueError:
            raise ValueError("%s=%r is not a number" % (key, raw))

    return {
        "unit": e.get("UNWEDGE_UNIT") or "rke2-server.service",
        "etcd_comm": e.get("UNWEDGE_ETCD_COMM") or "etcd",
        "runtime_comm": e.get("UNWEDGE_RUNTIME_COMM") or "containerd",
        "wchan_allow": [s.strip() for s in
                        (e.get("UNWEDGE_WCHAN_ALLOW") or WCHAN_DEFAULT).split(",")
                        if s.strip()],
        "min_restarts": num("UNWEDGE_MIN_RESTARTS", 6),
        "min_etcd_age": num("UNWEDGE_MIN_ETCD_AGE", 180),
        "confirmations": num("UNWEDGE_CONFIRMATIONS", 3),
        "cooldown": num("UNWEDGE_COOLDOWN", 3600),
        "max_kills_24h": num("UNWEDGE_MAX_KILLS_24H", 3),
        "wait_after": num("UNWEDGE_WAIT_AFTER", 600),
        "state": e.get("UNWEDGE_STATE") or "/var/lib/rke2-etcd-unwedge/state.json",
        "metrics": (e.get("UNWEDGE_METRICS")
                    or "/var/lib/node_exporter/textfile_collector/rke2_etcd_unwedge.prom"),
        "proc": e.get("UNWEDGE_PROC") or "/proc",
        "snapdir": e.get("UNWEDGE_SNAPDIR") or "/var/lib/rancher/rke2/server/db/snapshots",
        "only_pids": None,
    }

def read_unit(cfg, runner=None):
    out = {"ok": False, "error": None, "active_state": None,
           "sub_state": None, "nrestarts": None}
    try:
        if runner is not None:
            text = runner(cfg["unit"])
        else:
            p = subprocess.run(
                ["systemctl", "show", cfg["unit"],
                 "-p", "ActiveState", "-p", "SubState", "-p", "NRestarts"],
                capture_output=True, text=True, timeout=30, check=False)
            if p.returncode != 0:
                out["error"] = "systemctl show exited %d: %s" % (
                    p.returncode, (p.stderr or "").strip()[:120])
                return out
            text = p.stdout
    except FileNotFoundError:
        out["error"] = "systemctl not found"
        return out
    except subprocess.TimeoutExpired:
        out["error"] = "systemctl show timed out"
        return out
    except Exception as exc:
        out["error"] = "systemctl show failed: %s" % exc
        return out

    got = {}
    for line in (text or "").splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            got[k.strip()] = v.strip()

    for key, name in (("active_state", "ActiveState"), ("sub_state", "SubState")):
        if not got.get(name):
            out["error"] = "systemctl show did not report %s" % name
            return out
        out[key] = got[name]
    if "NRestarts" not in got:
        out["error"] = "systemctl show did not report NRestarts"
        return out
    try:
        out["nrestarts"] = int(got["NRestarts"])
    except ValueError:
        out["error"] = "NRestarts=%r is not a number" % got["NRestarts"]
        return out
    out["ok"] = True
    return out

def _read(path):
    with open(path, "r") as fh:
        return fh.read()

def _proc_ident(procroot, pid):
    try:
        comm = _read("%s/%d/comm" % (procroot, pid)).strip()
        stat = _read("%s/%d/stat" % (procroot, pid))
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        return None
    except OSError:
        return None
    try:
        rest = stat[stat.rindex(")") + 2:].split()
        start = int(rest[19])
        state = rest[0]
    except (ValueError, IndexError):
        return None
    return comm, start, state

def _gone(procroot, pid):
    ident = _proc_ident(procroot, pid)
    return ident is None or ident[2] == "Z"

def scan_procs(cfg):
    procroot = cfg["proc"]
    out = {"ok": False, "error": None, "runtime": [], "etcd": [],
           "total": 0, "saw_pid1": False}

    try:
        entries = os.listdir(procroot)
    except OSError as exc:
        out["error"] = "cannot list %s: %s" % (procroot, exc)
        return out

    pids = sorted(int(n) for n in entries if n.isdigit())
    if cfg["only_pids"] is not None:
        wanted = set(cfg["only_pids"])
        pids = [p for p in pids if p in wanted]
        out["saw_pid1"] = True
    if not pids:
        out["error"] = "%s holds no process entries" % procroot
        return out

    try:
        uptime = float(_read("%s/uptime" % procroot).split()[0])
    except (OSError, ValueError, IndexError) as exc:
        out["error"] = "cannot read %s/uptime: %s" % (procroot, exc)
        return out

    for pid in pids:
        ident = _proc_ident(procroot, pid)
        if ident is None:
            continue
        comm, start, pstate = ident
        out["total"] += 1
        if pid == 1:
            out["saw_pid1"] = bool(comm)
        if pstate == "Z":
            continue
        if comm == cfg["runtime_comm"]:
            out["runtime"].append({"pid": pid, "starttime": start})
        if comm == cfg["etcd_comm"]:
            out["etcd"].append(_etcd_facts(cfg, pid, start, uptime))

    if not out["saw_pid1"]:
        out["error"] = "scan could not read pid 1 in %s — not trusting it" % procroot
        return out
    for e in out["etcd"]:
        if e["error"]:
            out["error"] = "etcd pid %d: %s" % (e["pid"], e["error"])
            return out
    out["ok"] = True
    return out

def _etcd_facts(cfg, pid, start, uptime):
    f = {"pid": pid, "starttime": start, "age": None, "wchans": [],
         "wedged": False, "pipe_fd": None, "error": None}
    f["age"] = uptime - (start / float(TICKS))

    base = "%s/%d/task" % (cfg["proc"], pid)
    try:
        tids = os.listdir(base)
    except OSError as exc:
        f["error"] = "cannot list threads: %s" % exc
        return f
    seen = []
    for tid in tids:
        try:
            seen.append(_read("%s/%s/wchan" % (base, tid)).strip())
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError as exc:
            f["error"] = "cannot read wchan of thread %s: %s" % (tid, exc)
            return f
    if not seen:
        f["error"] = "no thread wchan readable"
        return f
    f["wchans"] = sorted(set(seen))
    in_pipe_write = [w for w in f["wchans"] if w in cfg["wchan_allow"]]

    for fd in (1, 2):
        try:
            target = os.readlink("%s/%d/fd/%d" % (cfg["proc"], pid, fd))
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError as exc:
            f["error"] = "cannot read fd %d: %s" % (fd, exc)
            return f
        if target.startswith("pipe:"):
            f["pipe_fd"] = fd
            break

    f["wedged"] = bool(in_pipe_write) and f["pipe_fd"] is not None
    return f

# A pure decision from the observed facts: none, wait, refuse or kill. It acts only when the unit loops, the container runtime is gone,
# exactly one etcd process is blocked on a pipe, and the same process was seen blocked on enough consecutive runs.
# Cooldown and daily cap are checked last.
def decide(facts, state, cfg, now):
    unit, procs = facts["unit"], facts["procs"]

    if not unit["ok"]:
        return "refuse", "cannot measure the unit: %s" % unit["error"], None
    if not procs["ok"]:
        return "refuse", "cannot measure processes: %s" % procs["error"], None

    if unit["active_state"] == "active":
        return "none", "%s is active" % cfg["unit"], None
    if unit["active_state"] not in ACT_STATES:
        return "none", "%s is %s/%s — not the restart loop" % (
            cfg["unit"], unit["active_state"], unit["sub_state"]), None

    if unit["nrestarts"] < cfg["min_restarts"]:
        return "none", "NRestarts %d < %d — not a loop yet" % (
            unit["nrestarts"], cfg["min_restarts"]), None

    prev = state.get("last") or {}
    prev_n = prev.get("nrestarts")
    if not isinstance(prev_n, int):
        return "wait", "first observation (NRestarts %d) — need a second" % unit["nrestarts"], None
    if unit["nrestarts"] <= prev_n:
        return "none", "NRestarts %d did not rise since the last run (%d)" % (
            unit["nrestarts"], prev_n), None

    if procs["runtime"]:
        return "none", "%s is running (pid %s) — it can drain the pipe" % (
            cfg["runtime_comm"], procs["runtime"][0]["pid"]), None

    cands = procs["etcd"]
    if not cands:
        return "none", "no %s process" % cfg["etcd_comm"], None
    if len(cands) > 1:
        return "refuse", "%d %s processes (%s) — refusing to guess which one" % (
            len(cands), cfg["etcd_comm"],
            ", ".join(str(c["pid"]) for c in cands)), None

    c = cands[0]
    if not c["wedged"]:
        return "none", "%s %d is not wedged (wchan %s, pipe fd %s)" % (
            cfg["etcd_comm"], c["pid"], "/".join(c["wchans"]) or "?",
            c["pipe_fd"]), None
    if c["age"] < cfg["min_etcd_age"]:
        return "none", "%s %d is only %.0fs old (< %ds)" % (
            cfg["etcd_comm"], c["pid"], c["age"], cfg["min_etcd_age"]), None

    pc = prev.get("candidate") or {}
    if pc.get("pid") != c["pid"] or pc.get("starttime") != c["starttime"]:
        return "wait", "%s %d wedged for the first time — need %d confirmations" % (
            cfg["etcd_comm"], c["pid"], cfg["confirmations"]), c
    confirmations = int(pc.get("confirmations") or 0) + 1
    c = dict(c, confirmations=confirmations)
    if confirmations < cfg["confirmations"]:
        return "wait", "%s %d wedged, confirmation %d of %d" % (
            cfg["etcd_comm"], c["pid"], confirmations, cfg["confirmations"]), c

    kills = [k for k in (state.get("kills") or []) if isinstance(k, (int, float))]
    last_kill = max(kills) if kills else None
    if last_kill is not None and now - last_kill < cfg["cooldown"]:
        return "refuse", ("killed %.0fs ago, cooldown is %ds — killing again will not "
                          "fix what killing did not fix" % (now - last_kill, cfg["cooldown"])), c
    recent = [k for k in kills if now - k < 86400]
    if len(recent) >= cfg["max_kills_24h"]:
        return "refuse", "%d kills in the last 24 h (max %d) — this needs a human" % (
            len(recent), cfg["max_kills_24h"]), c

    return "kill", ("%s %d wedged in %s, %s gone, %s %s/%s with NRestarts %d "
                    "(was %d), confirmed %dx" % (
                        cfg["etcd_comm"], c["pid"], "/".join(c["wchans"]),
                        cfg["runtime_comm"], cfg["unit"], unit["active_state"],
                        unit["sub_state"], unit["nrestarts"], prev_n,
                        confirmations)), c

# Re-checks the process identity (name and start time) immediately before signalling, so a recycled pid is never hit,
# and records the attempt first: no record, no signal.
def kill_wedged(cfg, cand, killer=None, sleeper=time.sleep, before_signal=None):
    ident = _proc_ident(cfg["proc"], cand["pid"])
    if ident is None or ident[2] == "Z":
        return False, False, "pid %d disappeared before the signal" % cand["pid"]
    comm, start, _st = ident
    if comm != cfg["etcd_comm"] or start != cand["starttime"]:
        return False, False, ("pid %d is now comm=%r starttime=%d, expected %r/%d — "
                              "not signalling" % (cand["pid"], comm, start,
                                                  cfg["etcd_comm"], cand["starttime"]))
    if before_signal is not None and not before_signal():
        return False, False, ("the attempt could not be recorded — not signalling "
                              "pid %d" % cand["pid"])
    try:
        (killer or os.kill)(cand["pid"], signal.SIGKILL)
    except ProcessLookupError:
        return True, True, "pid %d was already gone" % cand["pid"]
    except PermissionError:
        return False, False, "not allowed to signal pid %d (needs root)" % cand["pid"]

    for _ in range(100):
        if _gone(cfg["proc"], cand["pid"]):
            return True, True, "pid %d is gone" % cand["pid"]
        sleeper(0.1)
    return True, False, "pid %d still there 10 s after SIGKILL" % cand["pid"]

def wait_active(cfg, runner=None, sleeper=time.sleep):
    started = time.time()
    deadline = started + cfg["wait_after"]
    while True:
        u = read_unit(cfg, runner=runner)
        if u["ok"] and u["active_state"] == "active":
            return True, time.time() - started
        if time.time() >= deadline:
            return False, time.time() - started
        sleeper(5)

def load_state(path):
    try:
        with open(path, "r") as fh:
            s = json.load(fh)
        return s if isinstance(s, dict) else {}
    except (FileNotFoundError, ValueError, OSError):
        return {}

def save_state(path, state):
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)

# Write, then read back: the cooldown only works if the state is really on disk.
def save_state_verified(path, state):
    save_state(path, state)
    back = load_state(path)
    if back != json.loads(json.dumps(state)):
        raise OSError("state written to %s does not read back as written" % path)
    return back

def snapshot_facts(snapdir):
    times = []
    try:
        for n in os.listdir(snapdir):
            if not n.startswith("etcd-snapshot-"):
                continue
            st = os.stat(os.path.join(snapdir, n))
            if st.st_size > 0:
                times.append(st.st_mtime)
    except OSError:
        return 0, 0.0
    return len(times), max(times) if times else 0.0

METRIC_HELP = [
    ("rke2_etcd_snapshot_newest_timestamp_seconds", "gauge",
     "Unix time (mtime) of the newest non-empty etcd-snapshot-* file in rke2's snapshot directory, 0 if none or unreadable"),
    ("rke2_etcd_snapshot_count", "gauge",
     "Number of non-empty etcd-snapshot-* files in rke2's snapshot directory"),
    ("rke2_etcd_unwedge_up", "gauge",
     "1 when the watchdog measured everything it needs, 0 when it could not"),
    ("rke2_etcd_unwedge_last_run_timestamp_seconds", "gauge",
     "Unix time of the last completed run"),
    ("rke2_etcd_unwedge_state", "gauge",
     "0 healthy, 1 wedge suspected and waiting for confirmation, 2 wedge confirmed, 3 refused"),
    ("rke2_etcd_unwedge_unit_restarts", "gauge",
     "NRestarts of the watched unit as last read"),
    ("rke2_etcd_unwedge_kills_total", "counter",
     "How often this watchdog has signalled a wedged etcd (attempts, "
     "including ones where the process did not go away)"),
    ("rke2_etcd_unwedge_last_kill_timestamp_seconds", "gauge",
     "Unix time of the last kill, 0 if it never killed"),
    ("rke2_etcd_unwedge_last_kill_recovered", "gauge",
     "1 if the unit was active again after the last kill, 0 if it was not "
     "— including when the signalled process never went away at all"),
    ("rke2_etcd_unwedge_last_kill_seconds", "gauge",
     "How long the unit took to come back after the last kill"),
]

def write_metrics(path, values):
    lines = []
    for name, kind, help_ in METRIC_HELP:
        lines.append("# HELP %s %s" % (name, help_))
        lines.append("# TYPE %s %s" % (name, kind))
        v = values.get(name, 0)
        lines.append("%s %s" % (name, ("%d" % v) if isinstance(v, int)
                                else ("%.3f" % v)))
    body = "\n".join(lines) + "\n"
    d = os.path.dirname(path) or "."
    try:
        os.makedirs(d, exist_ok=True)
        tmp = "%s.tmp.%d" % (path, os.getpid())
        with open(tmp, "w") as fh:
            fh.write(body)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
        return True, body
    except OSError as exc:
        print("warning: cannot write %s: %s" % (path, exc), file=sys.stderr)
        return False, body

# One pass: measure, decide, optionally act, write the metrics file.
def run_once(cfg, state, now=None, dry_run=False,
             unit_runner=None, killer=None, sleeper=time.sleep,
             wait_runner=None, saver=None):
    now = time.time() if now is None else now
    facts = {"unit": read_unit(cfg, runner=unit_runner), "procs": scan_procs(cfg)}
    action, reason, cand = decide(facts, state, cfg, now)

    kills = [k for k in (state.get("kills") or []) if isinstance(k, (int, float))]
    total = state.get("kills_total")
    total = max(0, total if isinstance(total, int) else len(kills))
    result = {"action": action, "reason": reason, "killed": False,
              "signalled": False, "recovered": None, "seconds": None,
              "exit": 0, "state_unwritable": False}
    save = save_state_verified if saver is None else saver
    last_kill = state.get("last_kill")

    def compose(act, kill_list, kill_total, lk):
        last = {"ts": now,
                "nrestarts": facts["unit"]["nrestarts"],
                "active_state": facts["unit"]["active_state"],
                "candidate": None}
        if act in ("wait", "dry-run") and cand:
            last["candidate"] = {"pid": cand["pid"], "starttime": cand["starttime"],
                                 "confirmations": int(cand.get("confirmations") or 1)}
        return {"last": last,
                "kills": [k for k in kill_list if now - k < 30 * 86400],
                "kills_total": kill_total,
                "last_kill": lk}

    if action == "kill" and dry_run:
        result["action"] = "would-kill"
        action = "dry-run"

    if action == "kill":
        why = []
        recorded = []

        def record():
            try:
                save(cfg["state"],
                     compose("kill", kills + [now], total + 1,
                             {"ts": now, "pid": cand["pid"], "died": False,
                              "recovered": False, "seconds": 0.0}))
            except OSError as exc:
                why.append("cannot record the attempt in %s: %s" % (cfg["state"], exc))
                return False
            recorded.append(now)
            return True

        signalled, died, msg = kill_wedged(cfg, cand, killer=killer,
                                           sleeper=sleeper, before_signal=record)
        result["kill_message"] = msg
        if recorded:
            result["signalled"] = bool(signalled)
            kills = kills + [now]
            total += 1
            last_kill = {"ts": now, "pid": cand["pid"], "died": bool(died),
                         "recovered": False, "seconds": 0.0}
        if why:
            result["state_unwritable"] = True
            result["action"] = "refuse"
            result["reason"] = "refusing to signal: %s" % why[0]
            action = "refuse"
        elif not died:
            result["action"] = "refuse"
            result["reason"] = "kill refused or failed: %s" % msg
            action = "refuse"
        else:
            result["killed"] = True
            recovered, seconds = wait_active(cfg, runner=wait_runner or unit_runner,
                                             sleeper=sleeper)
            result["recovered"], result["seconds"] = recovered, seconds
            result["exit"] = 0 if recovered else 1
            last_kill = {"ts": now, "pid": cand["pid"], "died": True,
                         "recovered": bool(recovered),
                         "seconds": round(seconds or 0, 1)}

    if action == "refuse":
        result["exit"] = 2

    new_state = compose(action, kills, total, last_kill)

    level = {"none": 0, "wait": 1, "kill": 2, "would-kill": 2, "refuse": 3}
    lk = new_state["last_kill"] or {}
    snap_n, snap_t = snapshot_facts(cfg["snapdir"])
    values = {
        "rke2_etcd_snapshot_newest_timestamp_seconds": snap_t,
        "rke2_etcd_snapshot_count": snap_n,
        "rke2_etcd_unwedge_up": 0 if (not facts["unit"]["ok"]
                                      or not facts["procs"]["ok"]
                                      or result["state_unwritable"])
                                else 1,
        "rke2_etcd_unwedge_last_run_timestamp_seconds": float(now),
        "rke2_etcd_unwedge_state": level.get(result["action"], 3),
        "rke2_etcd_unwedge_unit_restarts": facts["unit"]["nrestarts"] or 0,
        "rke2_etcd_unwedge_kills_total": new_state["kills_total"],
        "rke2_etcd_unwedge_last_kill_timestamp_seconds": float(lk.get("ts") or 0),
        "rke2_etcd_unwedge_last_kill_recovered": 1 if lk.get("recovered") else 0,
        "rke2_etcd_unwedge_last_kill_seconds": float(lk.get("seconds") or 0),
    }
    result["state"] = new_state
    result["metrics"] = values
    result["facts"] = facts
    return result

def main(argv):
    dry_run = "--dry-run" in argv
    try:
        cfg = config()
    except ValueError as exc:
        print("REFUSE broken configuration: %s" % exc)
        return 2

    state = load_state(cfg["state"])
    res = run_once(cfg, state, dry_run=dry_run)

    print("%s: %s" % (res["action"].upper(), res["reason"]))
    if res.get("kill_message"):
        print("kill: %s" % res["kill_message"])
    if res["killed"]:
        print("%s after the kill: %s (%.0fs)" % (
            cfg["unit"], "active again" if res["recovered"] else "STILL NOT ACTIVE",
            res["seconds"]))

    if not dry_run:
        try:
            save_state_verified(cfg["state"], res["state"])
        except OSError as exc:
            print("REFUSE cannot record the state in %s: %s" % (cfg["state"], exc))
            res["exit"] = 2
            res["metrics"]["rke2_etcd_unwedge_up"] = 0
            res["metrics"]["rke2_etcd_unwedge_state"] = 3
        write_metrics(cfg["metrics"], res["metrics"])
    return res["exit"]

if __name__ == "__main__":
    sys.exit(main(sys.argv))
