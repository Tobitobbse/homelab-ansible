#!/usr/bin/env python3
# prom.py: run a PromQL query from the command line; exit status 3 means no series came back.
# --self-test runs the built-in test cases.
import datetime
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

# Prometheus is reached through the Kubernetes API server's service proxy, so no port-forward, ingress
# or credential of its own is needed: whoever can run kubectl can ask. PROM_NAMESPACE and
# PROM_SERVICE (name:port) point it at your installation.
PROXY = ("/api/v1/namespaces/" + os.environ.get("PROM_NAMESPACE", "prometheus") + "/services/"
         "http:" + os.environ.get("PROM_SERVICE", "prometheus:9090") + "/proxy/api/v1/")

# Guard rails. A query is refused before it is sent when it would make the server read a lot of
# stored data: a range longer than a day, a step below a minute, a selector window or offset beyond a
# day. Raise them on purpose, in code, not by accident on the command line.
MAX_RANGE_S = 24 * 3600
MIN_STEP_S = 60
MAX_WINDOW_S = 24 * 3600
# The API server's URL limit; longer query text fails in a confusing way, so it is refused early.
MAX_URL = 6000

# PromQL duration units, in seconds.
_UNIT = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 7 * 86400, "y": 365 * 86400}
_DUR = re.compile(r"^(?:\d+(?:ms|s|m|h|d|w|y))+$")
_PART = re.compile(r"(\d+)(ms|s|m|h|d|w|y)")

# Parses plain seconds or PromQL durations such as 1h30m. A string that is not a duration raises, so the caller refuses rather than guesses.
def duration(text):
    t = str(text).strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", t):
        return float(t)
    if not _DUR.match(t):
        raise ValueError(f"not a duration: {text!r}")
    return sum(int(n) * _UNIT[u] for n, u in _PART.findall(t))

# Replaces the content of string literals with empty ones, so a label value that looks like a window is not
# mistaken for a window by the scan below.
def strip_literals(q):
    out, i, n = [], 0, len(q)
    while i < n:
        c = q[i]
        if c in "\"'`":
            j = i + 1
            while j < n and q[j] != c:
                j += 2 if (q[j] == "\\" and c != "`") else 1
            out.append(c + c)
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)

# Returns every reason the query is too expensive, as sentences. Empty means fine. A window or offset the
# tool cannot read is a problem too: refusing is cheaper than guessing wrong.
def load_problems(query, range_s=None, step_s=None):
    problems = []
    if range_s is not None:
        if range_s > MAX_RANGE_S:
            problems.append(f"range {range_s / 3600:g} h is over the limit of {MAX_RANGE_S // 3600} h — "
                            "ask an instant query, or a shorter range")
        if step_s is None or step_s < MIN_STEP_S:
            problems.append(f"step {'missing' if step_s is None else f'{step_s:g} s'} is under the minimum of "
                            f"{MIN_STEP_S} s")
    q = strip_literals(query)
    for m in re.finditer(r"\[([^\]]*)\]", q):
        inner = m.group(1).strip()
        parts = inner.split(":")
        if len(parts) > 2 or not parts[0].strip():
            problems.append(f"window [{inner}] is not one this tool can read — refused rather than guessed")
            continue
        sub = len(parts) == 2
        for k, part in enumerate(parts):
            part = part.strip()
            if not part:
                continue
            try:
                s = duration(part)
            except ValueError:
                problems.append(f"window [{inner}] is not one this tool can read — refused rather than guessed")
                break
            if k == 0 and s > MAX_WINDOW_S:
                problems.append(f"{'subquery' if sub else 'selector'} window [{inner}] is {s / 3600:g} h — over "
                                f"{MAX_WINDOW_S // 3600} h reads days of chunks off the Prometheus disk")
    for m in re.finditer(r"\boffset\s+(-?)([0-9a-z]+)", q):
        try:
            s = duration(m.group(2))
        except ValueError:
            problems.append(f"offset {m.group(2)!r} is not one this tool can read — refused rather than guessed")
            continue
        if s > MAX_WINDOW_S and not m.group(1):
            problems.append(f"offset {m.group(2)} reaches {s / 3600:g} h back — over {MAX_WINDOW_S // 3600} h")
    # An `@ <timestamp>` modifier pins evaluation to a fixed time, outside what this check can bound.
    if re.search(r"@\s*-?\d", q):
        problems.append("`@ <timestamp>` pins the evaluation to a fixed time and is not checked — "
                        "use --end for a range, or @ start()/end()")
    if len(query) > MAX_URL:
        problems.append("query text too long for the API server's URL limit")
    return problems

# The one place that talks to the cluster. Tests replace it with a function that returns a canned answer.
def _real_runner(args):
    base = os.environ.get("PROM_URL")
    if base:
        try:
            with urllib.request.urlopen(base.rstrip("/") + "/api/v1/" + args[0][len(PROXY):], timeout=30) as resp:
                return 0, resp.read().decode("utf-8"), ""
        except (OSError, ValueError) as e:
            return 1, "", f"{base}: {e}"
    r = subprocess.run(["kubectl", "get", "--raw", *args], capture_output=True, text=True, timeout=90)
    return r.returncode, r.stdout, r.stderr

# Every failure mode becomes a RuntimeError with its cause: kubectl missing or failing, an answer that
# is not JSON, a status other than success.
def _ask(path, params, runner):
    url = PROXY + path + ("?" + urllib.parse.urlencode(params, safe="") if params else "")
    try:
        rc, out, err = runner([url])
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"kubectl failed: {e}") from e
    if rc != 0:
        raise RuntimeError(f"kubectl get --raw failed (rc {rc}): {err.strip()[:300]}")
    try:
        body = json.loads(out)
    except ValueError as e:
        raise RuntimeError(f"Prometheus answered something that is not JSON: {out[:160]!r}") from e
    if not isinstance(body, dict) or body.get("status") != "success" or "data" not in body:
        raise RuntimeError(f"Prometheus answered {body.get('status') if isinstance(body, dict) else '?'!r}: "
                           f"{str(body)[:240]}")
    return body["data"]

# The query is checked first; a refused query is never sent.
def query_instant(query, runner=_real_runner):
    p = load_problems(query)
    if p:
        raise RuntimeError("; ".join(p))
    data = _ask("query", {"query": query}, runner)
    if data.get("resultType") not in ("vector", "scalar", "string", "matrix"):
        raise RuntimeError(f"unexpected resultType {data.get('resultType')!r}")
    res = data.get("result")
    return res if isinstance(res, list) else [{"metric": {}, "value": res}]

def query_range(query, start, end, step, runner=_real_runner):
    p = load_problems(query, end - start, step)
    if p:
        raise RuntimeError("; ".join(p))
    data = _ask("query_range", {"query": query, "start": f"{start:.0f}", "end": f"{end:.0f}",
                                "step": f"{step:g}"}, runner)
    if data.get("resultType") != "matrix":
        raise RuntimeError(f"unexpected resultType {data.get('resultType')!r} for a range query")
    return data["result"]

def get_api(path, params, runner=_real_runner):
    return _ask(path, params, runner)

def _labels(m):
    name = m.get("__name__", "")
    rest = ",".join(f'{k}="{v}"' for k, v in sorted(m.items()) if k != "__name__")
    return f"{name}{{{rest}}}" if rest or name else "{}"

def render_instant(res):
    lines = []
    for s in sorted(res, key=lambda s: _labels(s.get("metric", {}))):
        v = s.get("value", [None, "?"])
        lines.append(f"{_labels(s.get('metric', {}))}  {v[1]}")
    return lines

# One summary line per series: sample count, min, average, max with the time of the maximum, last value.
# NaN and infinities are left out of the numbers.
def render_range(res):
    lines = []
    for s in sorted(res, key=lambda s: _labels(s.get("metric", {}))):
        pts = [(float(t), float(v)) for t, v in s.get("values", []) if v not in ("NaN", "+Inf", "-Inf")]
        if not pts:
            lines.append(f"{_labels(s['metric'])}  no numeric samples")
            continue
        vals = [v for _, v in pts]
        tmax = max(pts, key=lambda p: p[1])[0]
        hhmm = datetime.datetime.fromtimestamp(tmax, datetime.timezone.utc).strftime("%m-%d %H:%M")
        lines.append(f"{_labels(s['metric'])}  n={len(pts)} min={min(vals):.6g} avg={sum(vals) / len(vals):.6g} "
                     f"max={max(vals):.6g} (at {hhmm} UTC) last={vals[-1]:.6g}")
    return lines

def _when(text, now):
    try:
        return float(text)
    except ValueError:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()

# Exit codes: 0 an answer with series, 1 refused or failed, 2 usage error, 3 the query worked and
# matched nothing. A caller that only checks for 0 therefore notices a typo in a label or a metric
# that nobody collects.
def main(argv, runner=_real_runner, now=None, out=sys.stdout, err=sys.stderr):
    import time
    now = time.time() if now is None else now
    rng = step = end = None
    raw = False
    args = list(argv)
    query = None
    try:
        while args:
            a = args.pop(0)
            if a == "--range":
                rng = duration(args.pop(0))
            elif a == "--step":
                step = duration(args.pop(0))
            elif a == "--end":
                end = _when(args.pop(0), now)
            elif a == "--json":
                raw = True
            elif a.startswith("--"):
                raise ValueError(f"unknown option {a}")
            elif query is None:
                query = a
            else:
                raise ValueError("more than one query")
        if query is None:
            raise ValueError("no query")
        if (step is not None or end is not None) and rng is None:
            raise ValueError("--step and --end belong to --range")
    except (ValueError, IndexError) as e:
        print(f"prom.py: {e}\nusage: prom.py [--range DUR --step DUR [--end T]] [--json] QUERY | --self-test",
              file=err)
        return 2
    try:
        if rng is None:
            res = query_instant(query, runner)
            lines = render_instant(res)
        else:
            end = now if end is None else end
            res = query_range(query, end - rng, end, 60 if step is None else step, runner)
            lines = render_range(res)
    except RuntimeError as e:
        print(f"REFUSED: {e}", file=err)
        return 1
    if raw:
        print(json.dumps(res), file=out)
    else:
        for ln in lines:
            print(ln, file=out)
    if not res:
        print("prom.py: the query succeeded and matched NO series — that is not the same as 'fine'", file=err)
        return 3
    return 0

# Built-in test cases, run with --self-test: the guard rails, the exit codes, and a fake runner
# that plays good, empty, broken and non-JSON answers. Run it after any change to this file.
def self_test():
    import io
    fails = total = 0

    def load(label, query, expect_ok, needle="", rng=None, step=None):
        nonlocal fails, total
        total += 1
        p = load_problems(query, rng, step)
        ok = (not p) if expect_ok else any(needle in x for x in p)
        print(("OK   " if ok else "FAIL ") + label + ("" if ok else f" — problems: {p}"))
        fails += not ok

    H = 3600
    load("A an instant query passes", 'up{job="node-exporter"} == 0', True)
    load("B a 24 h / 60 s range passes",
         'rate(node_disk_written_bytes_total{instance="node-01",device=~"[a-z]+"}[2m])', True, rng=24 * H, step=60)
    load("C a 24 h selector window is the boundary and passes", "sum_over_time(x[24h])", True)
    load("D [7d] inside a string literal is a label value, not a window", 'x{a="[7d]",b=~`[3d]`}', True)
    load("E an offset of 1 h passes", "x offset 1h", True)
    load("F a subquery inside 24 h passes", "max_over_time(rate(x[5m])[6h:1m])", True)
    load("G a 25 h range is refused", "up", False, "over the limit", rng=25 * H, step=60)
    load("H a 30 s step is refused", "up", False, "under the minimum", rng=H, step=30)
    load("I a range without a step is refused", "up", False, "missing", rng=H, step=None)
    load("J a 7 d selector window is refused", "avg_over_time(x[7d])", False, "selector window")
    load("K a subquery over days is refused", "max_over_time(rate(x[5m])[3d:5m])", False, "subquery window")
    load("L a 25 h window is refused", "increase(x[25h])", False, "selector window")
    load("M an offset of 3 d is refused", "x offset 3d", False, "offset")
    load("N an @ timestamp is refused", "x @ 1700000000", False, "@ <timestamp>")
    load("O an unreadable window is refused, not passed", "x[abc]", False, "not one this tool can read")
    load("P a compound duration is summed (1d1h is over 24 h)", "x[1d1h]", False, "selector window")
    import http.server
    import threading
    seen = []

    class Own(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            ok = self.path == "/api/v1/query?query=own_series"
            self.send_response(200 if ok else 503)
            self.end_headers()
            self.wfile.write(b'{"status":"success","data":{"resultType":"vector","result":[{"metric":{"own":"1"},"value":[0,"7"]}]}}' if ok else b"")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Own)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    before = os.environ.get("PROM_URL")
    os.environ["PROM_URL"] = f"http://127.0.0.1:{srv.server_port}/"
    try:
        got = query_instant("own_series")
        try:
            query_instant("other")
            refused = False
        except RuntimeError:
            refused = True
    finally:
        os.environ.pop("PROM_URL") if before is None else os.environ.update(PROM_URL=before)
        srv.shutdown()
        srv.server_close()
    for label, ok in (("Q1 PROM_URL asks that server, not kubectl", got == [{"metric": {"own": "1"}, "value": [0, "7"]}] and seen[0] == "/api/v1/query?query=own_series"),
                      ("Q2 an HTTP error there is a refusal, never an empty answer", refused)):
        total += 1
        print(("OK   " if ok else "FAIL ") + label)
        fails += not ok

    def run(argv, rc=0, out="", err_=""):
        nonlocal fails, total
        o, e = io.StringIO(), io.StringIO()
        code = main(argv, runner=lambda a: (rc, out, err_), now=1790000000, out=o, err=e)
        return code, o.getvalue(), e.getvalue()

    def check(label, got, want_code, needle=""):
        nonlocal fails, total
        total += 1
        code, o, e = got
        ok = code == want_code and needle in (o + e)
        print(("OK   " if ok else "FAIL ") + label + ("" if ok else f" — got {code}: {(o + e)[:160]!r}"))
        fails += not ok

    good = json.dumps({"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"__name__": "up", "instance": "a"}, "value": [1790000000, "1"]}]}})
    empty = json.dumps({"status": "success", "data": {"resultType": "vector", "result": []}})
    check("Q a good answer prints the series and exits 0", run(["up"], out=good), 0, 'up{instance="a"}  1')
    check("R an EMPTY answer exits 3, not 0", run(["up"], out=empty), 3, "NO series")
    check("S a broken tool — kubectl fails — exits 1", run(["up"], rc=1, err_="connection refused"), 1, "kubectl")
    check("T a broken tool — not JSON — exits 1", run(["up"], out="<html>502</html>"), 1, "not JSON")
    check("U Prometheus answering an error exits 1",
          run(["up"], out=json.dumps({"status": "error", "error": "parse"})), 1, "answered")
    check("V a refused query is never sent", run(["x[7d]"], rc=99, out=good), 1, "selector window")
    check("W --step without --range is a usage error", run(["--step", "60", "up"]), 2, "belong to --range")
    check("X a range answer reports min/avg/max",
          run(["--range", "1h", "--step", "60", "up"], out=json.dumps({"status": "success", "data": {
              "resultType": "matrix", "result": [{"metric": {"instance": "a"},
                                                  "values": [[1789996400, "1"], [1789996460, "3"]]}]}})),
          0, "min=1 avg=2 max=3")

    print(f"{'OK' if not fails else 'FAIL'}  self-test: {total - fails} of {total} cases as expected")
    return 1 if fails else 0

if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(self_test())
    sys.exit(main(sys.argv[1:]))
