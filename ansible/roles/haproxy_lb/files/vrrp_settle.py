#!/usr/bin/env python3
# Decide whether a VRRP pair of load balancers has settled. A pure function of its input: JSON on
# stdin (the VIP, the hosts with priority and address, the reads taken so far, the clock), a JSON
# verdict on stdout. Exit 0 settled, 1 not (yet), 2 refused input or internal error.
# Settled means: keepalived and HAProxy active on both nodes, the VIP on exactly the node with the
# highest priority, and the same answer on N consecutive reads that were really spaced apart.
# Anything unreadable, inconsistent or unexpected counts as "not settled": it fails closed.
import ipaddress
import json
import re
import sys
import time

# The kinds of verdict one round can have.
OK, BROKEN, CONFIG, INACTIVE, HAPROXY, NONE, BOTH, WRONG = (
    "ok", "broken", "config", "inactive", "haproxy_down", "none", "both", "wrong_host")

# Raised for input that is not a valid question; the caller gets exit 2 and the reason.
class Refuse(Exception):
    pass

# bool is an int in Python; a priority of True must not pass.
def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)

def short(v, n=160):
    s = " ".join(str(v if v is not None else "").split())
    return s if len(s) <= n else s[:n] + "..."

def ipv4(v, what):
    try:
        return ipaddress.IPv4Address(v)
    except (ValueError, TypeError):
        raise Refuse("%s is not an IPv4 address: %r" % (what, v))

# Every number is checked before anything is decided. A window shorter than the reads it needs,
# or a cap below the window, could never prove anything and is refused rather than quietly
# accepted.
def validate(p):
    if not isinstance(p, dict):
        raise Refuse("the payload is not a JSON object")
    ipv4(p.get("vip"), "vip")
    hosts = p.get("hosts")
    if not isinstance(hosts, list) or not hosts:
        raise Refuse("hosts must be a non-empty list")
    names = set()
    for h in hosts:
        if not isinstance(h, dict) or not isinstance(h.get("name"), str) or not h["name"]:
            raise Refuse("every host needs a name")
        if h["name"] in names:
            raise Refuse("host %s listed twice" % h["name"])
        names.add(h["name"])
        if not is_int(h.get("priority")) or not 1 <= h["priority"] <= 255:
            raise Refuse("host %s: priority must be a whole number 1..255, got %r" % (h["name"], h.get("priority")))
        ipv4(h.get("node_ip"), "node_ip of %s" % h["name"])
    for key, low in (("reads", 2), ("interval_s", 1), ("deadline_s", 1)):
        if not is_int(p.get(key)) or p[key] < low:
            raise Refuse("%s must be a whole number >= %d, got %r (one read is not 'consecutive reads')"
                         % (key, low, p.get(key)))
    if p["deadline_s"] < p["reads"] * p["interval_s"]:
        raise Refuse("deadline_s %d is shorter than %d reads %d s apart need (%d s) — a wait that cannot even "
                     "take its window can never prove anything" % (p["deadline_s"], p["reads"], p["interval_s"],
                                                                   p["reads"] * p["interval_s"]))
    if not is_int(p.get("max_rounds")) or p["max_rounds"] < p["reads"]:
        raise Refuse("max_rounds must be a whole number >= reads (%d), got %r — a cap below the window can never "
                     "prove anything" % (p["reads"], p.get("max_rounds")))
    if not is_int(p.get("t0")):
        raise Refuse("t0 must be an epoch")
    if "now" in p and (isinstance(p["now"], bool) or not isinstance(p["now"], (int, float))):
        raise Refuse("now must be a number")
    if not isinstance(p.get("rounds"), list) or not all(isinstance(r, list) for r in p["rounds"]):
        raise Refuse("rounds must be a list of lists")
    return p

# The probe's output format: key=value lines, then `--- ip` and `--- conf` sections, then
# `--- end`.
KEY = re.compile(r"^(epoch|keepalived|haproxy|ip-rc|conf-rc)=(.*)$")
INET = re.compile(r"\binet (\d{1,3}(?:\.\d{1,3}){3})/\d+")

# One node's read, strictly. Returns (info, None) or (None, reason). A read that timed out,
# is cut off (no end marker), is missing a line, or does not contain the node's own address
# (so it describes another host) is rejected with its reason.
def parse_read(rec, node_ip):
    if not isinstance(rec, dict):
        return None, "no result recorded"
    if rec.get("unreachable"):
        return None, "host unreachable (%s)" % short(rec.get("msg"))
    if rec.get("timedout") or "timed out" in str(rec.get("msg") or "").lower():
        return None, "the read timed out (%s)" % short(rec.get("msg"))
    rc = rec.get("rc")
    if not is_int(rc):
        return None, "no exit code (%s)" % short(rec.get("msg") or rec.get("stderr"))
    if rc != 0:
        return None, "the probe exited %d (%s)" % (rc, short(rec.get("stderr") or rec.get("msg")))
    out = rec.get("stdout")
    if not isinstance(out, str) or not out.strip():
        return None, "the probe printed nothing"
    keys, ip_lines, conf_lines, section, ended = {}, [], [], None, False
    for line in out.splitlines():
        if ended and line.strip():
            return None, "text after the end marker"
        s = line.rstrip()
        if s.startswith("--- "):
            if s == "--- end":
                ended = True
            elif s in ("--- ip", "--- conf"):
                section = s[4:]
            else:
                return None, "unknown section %r" % s
            continue
        m = KEY.match(s)
        if m:
            keys[m.group(1)] = m.group(2)
        elif section == "ip":
            ip_lines.append(s)
        elif section == "conf":
            conf_lines.append(s)
        elif s:
            return None, "unexpected line %r before the first section" % s[:60]
    if not ended:
        return None, "the output is cut off (no end marker)"
    for k in ("epoch", "keepalived", "haproxy", "ip-rc", "conf-rc"):
        if k not in keys:
            return None, "the output has no %s line" % k
    if not re.fullmatch(r"\d{9,12}", keys["epoch"]):
        return None, "epoch is not a time: %r" % keys["epoch"]
    if keys["ip-rc"] != "0":
        return None, "`ip addr` exited %s" % keys["ip-rc"]
    if keys["conf-rc"] != "0":
        return None, ("keepalived.conf could not be read or has no priority line (grep exit %s)"
                      % keys["conf-rc"])
    word = keys["keepalived"].strip()
    if not word or " " in word:
        return None, "no keepalived state word (systemctl printed %r)" % keys["keepalived"]
    addrs = set()
    for line in ip_lines:
        for m in INET.finditer(line):
            addrs.add(m.group(1))
    if not addrs:
        return None, "no IPv4 address in the `ip addr` output"
    if node_ip not in addrs:
        return None, ("the node's own address %s is not in the `ip addr` output — this read does not "
                      "describe this host" % node_ip)
    prios, flags, state = [], [], None
    for line in conf_lines:
        t = line.split()
        if not t or t[0][0] in "#!":
            continue
        if t[0] == "priority":
            if len(t) != 2 or not t[1].isdigit():
                return None, "unreadable priority line %r" % line.strip()
            prios.append(int(t[1]))
        elif t[0] == "state":
            state = t[1] if len(t) > 1 else None
        elif t[0] in ("nopreempt", "preempt_delay"):
            flags.append(t[0])
    if len(prios) != 1:
        return None, "keepalived.conf has %d priority lines, expected exactly 1" % len(prios)
    return {"epoch": int(keys["epoch"]), "keepalived": word, "haproxy": keys["haproxy"].strip() or "unknown",
            "addrs": addrs, "priority": prios[0], "flags": flags, "state": state}, None

def has_vip(addrs, vip):
    return vip in addrs

# Highest priority wins; the higher address breaks a tie, as VRRP does.
def expected_holder(hosts):
    return max(hosts, key=lambda h: (h["priority"], int(ipaddress.IPv4Address(h["node_ip"]))))

# One round of reads for the whole pair. Checks run from the cheapest explanation to the last:
# unreadable, configuration disagrees with the inventory (a hard fault, not worth waiting on),
# a service inactive, the VIP on none, on both, or on the wrong node. "hard" ends the wait at
# once.
def judge_round(p, rnd):
    by_host = {}
    for rec in rnd:
        if isinstance(rec, dict) and isinstance(rec.get("item"), str):
            by_host.setdefault(rec["item"], []).append(rec)
    infos, problems = {}, []
    for h in p["hosts"]:
        recs = by_host.get(h["name"], [])
        if len(recs) != 1:
            problems.append("%s: %s" % (h["name"], "no read in this round" if not recs
                                        else "%d reads in one round" % len(recs)))
            continue
        info, why = parse_read(recs[0], h["node_ip"])
        if why:
            problems.append("%s: %s" % (h["name"], why))
        else:
            infos[h["name"]] = info
    if problems:
        return {"kind": BROKEN, "detail": "cannot read the pair: " + "; ".join(problems), "hard": False,
                "infos": infos}
    cfg = []
    for h in p["hosts"]:
        i = infos[h["name"]]
        if i["flags"]:
            cfg.append("keepalived.conf on %s sets %s — with it the holder after a restart is whoever "
                       "held the VIP before, and this check only knows the preempt case; extend "
                       "vrrp_settle.py before relying on it" % (h["name"], ", ".join(i["flags"])))
        if i["priority"] != h["priority"]:
            cfg.append("keepalived.conf on %s has priority %d, the inventory says %d — the file on the "
                       "host is not what roles/haproxy_lb renders" % (h["name"], i["priority"], h["priority"]))
    if cfg:
        return {"kind": CONFIG, "detail": "; ".join(cfg), "hard": True, "infos": infos}
    inactive = [h["name"] + " is '" + infos[h["name"]]["keepalived"] + "'" for h in p["hosts"]
                if infos[h["name"]]["keepalived"] != "active"]
    if inactive:
        return {"kind": INACTIVE, "detail": "keepalived is not active: " + ", ".join(inactive), "hard": False,
                "infos": infos}
    no_haproxy = [h["name"] + " is '" + infos[h["name"]]["haproxy"] + "'" for h in p["hosts"]
                  if infos[h["name"]]["haproxy"] != "active"]
    if no_haproxy:
        return {"kind": HAPROXY, "detail": "HAProxy is not active: " + ", ".join(no_haproxy) + " — the holder "
                "of the VIP must be able to serve, the other one must be able to take over", "hard": False,
                "infos": infos}
    holders = [h["name"] for h in p["hosts"] if has_vip(infos[h["name"]]["addrs"], p["vip"])]
    if not holders:
        return {"kind": NONE, "detail": "the VIP %s is on none of the load balancers" % p["vip"], "hard": False,
                "infos": infos}
    if len(holders) > 1:
        return {"kind": BOTH, "detail": "the VIP %s is on BOTH %s (split brain, or a read taken in the "
                "middle of a switch)" % (p["vip"], " and ".join(holders)), "hard": False, "infos": infos}
    want = expected_holder(p["hosts"])
    if holders[0] != want["name"]:
        i = infos[want["name"]]
        return {"kind": WRONG, "detail": "the VIP is on %s, but the configuration says %s should hold it "
                "(priority %d, preempt; keepalived %s, haproxy %s there — a stopped HAProxy lowers the "
                "priority by the check weight)" % (holders[0], want["name"], want["priority"], i["keepalived"], i["haproxy"]),
                "hard": False, "infos": infos}
    return {"kind": OK, "detail": "the VIP is on %s" % holders[0], "hard": False, "infos": infos}

# N reads only count as N samples if they were taken apart. A missing or broken pause would make
# them one read, and agreement of one read proves nothing.
def spacing_problem(p, window):
    need_gap = max(1, p["interval_s"] - 1)
    for h in p["hosts"]:
        ts = [j["infos"][h["name"]]["epoch"] for j in window]
        for a, b in zip(ts, ts[1:]):
            if b - a < need_gap:
                return ("the reads on %s are not spaced out: %d s between two rounds, at least %d expected "
                        "(a broken or missing pause makes N reads one read)" % (h["name"], b - a, need_gap))
    return None

# Settled needs `reads` consecutive good rounds at the end of the history. A hard fault, the
# deadline and the round cap all end the wait with a final verdict whose reason says what was
# seen last.
def decide(payload):
    p = validate(payload)
    now = p["now"] if "now" in p else time.time()
    elapsed = now - p["t0"]
    if elapsed < -5:
        raise Refuse("t0 is %d s in the future — the controller clock and t0 disagree" % -elapsed)
    want = expected_holder(p["hosts"])
    judged = [judge_round(p, r) for r in p["rounds"]]
    kinds = [j["kind"] for j in judged]
    need = p["reads"]
    stable = 0
    for j in reversed(judged):
        if j["kind"] != OK:
            break
        stable += 1
    verdict = {"settled": False, "final": False, "expected": want["name"], "holder": None, "need": need,
               "stable": stable, "reads": len(judged), "elapsed_s": int(elapsed), "history": kinds[-8:],
               "reason": ""}
    window = judged[-need:]
    spaced = None
    if stable >= need:
        spaced = spacing_problem(p, window)
        if spaced is None:
            verdict.update(settled=True, holder=want["name"],
                           reason="the VIP stayed on %s for %d consecutive reads, keepalived active on %s"
                           % (want["name"], need, " and ".join(h["name"] for h in p["hosts"])))
            return 0, verdict
    if spaced:
        verdict.update(final=True, reason=spaced)
    elif judged and judged[-1]["hard"]:
        verdict.update(final=True, reason=judged[-1]["detail"])
    elif len(judged) < need:
        verdict["reason"] = "only %d of %d reads taken so far" % (len(judged), need)
        trouble = [j for j in judged if j["kind"] != OK]
        if trouble:
            verdict["reason"] += "; the latest problem: " + trouble[-1]["detail"]
    else:
        bad = [j for j in judged if j["kind"] != OK]
        last = bad[-1]
        verdict["reason"] = last["detail"]
        mixed = len(set(kinds[-need:])) > 1
        if mixed:
            verdict["reason"] += " (the answer changed between reads: %s)" % ", ".join(kinds[-need:])
        elif stable:
            verdict["reason"] += " (%d of %d agreeing reads since)" % (stable, need)
    if not verdict["final"] and len(judged) >= p["max_rounds"]:
        verdict["final"] = True
        verdict["reason"] = ("not settled after the round cap of %d rounds (%d s of %d s on the clock): %s"
                             % (p["max_rounds"], int(elapsed), p["deadline_s"], verdict["reason"] or "no verdict"))
    if not verdict["final"] and elapsed >= p["deadline_s"]:
        verdict["final"] = True
        verdict["reason"] = ("not settled after %d s: %s" % (int(elapsed), verdict["reason"] or "no verdict"))
    return 1, verdict

# Exit codes: 0 settled, 1 not settled, 2 refused or internal error. An internal error prints
# no verdict, so the caller can never mistake it for one.
def main(argv):
    try:
        try:
            payload = json.loads(sys.stdin.read())
        except ValueError as e:
            print("vrrp_settle: refused: stdin is not JSON (%s)" % e, file=sys.stderr)
            return 2
        code, verdict = decide(payload)
        line = json.dumps(verdict, sort_keys=True)
    except Refuse as e:
        print("vrrp_settle: refused: %s" % e, file=sys.stderr)
        return 2
    except Exception as e:
        print("vrrp_settle: internal error, no verdict: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 2
    print(line)
    return code

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
