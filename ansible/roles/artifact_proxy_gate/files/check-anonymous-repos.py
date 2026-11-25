#!/usr/bin/env python3
# roles/artifact_proxy_gate: lets a host pull through a caching proxy only after an anonymous client proved the proxy serves every declared repository. See the role's README.md.
import argparse
import json
import socket
import ssl
import sys
import urllib.error
import urllib.request

# Exit codes: 0 the proxy serves every declared repository, 1 it does not, 2 the check could not measure.
# A tool failure is never reported as "fine".
EXIT_OK = 0
EXIT_REFUSE = 1
EXIT_TOOL = 2

DEFAULT_BASE = "https://proxy.home.arpa/artifactory"
DEFAULT_TIMEOUT = 15

class Answer:

    def __init__(self, status, headers=None, body=b""):
        self.status = status
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.body = body if isinstance(body, bytes) else body.encode()

    def text(self, limit=200):
        return self.body.decode("utf-8", "replace")[:limit]

class Unreachable(Exception):
    pass

# One GET, returning an Answer; connection problems raise Unreachable.
def http_get(url, timeout=DEFAULT_TIMEOUT, insecure=False, auth=None):
    ctx = ssl.create_default_context()
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    headers = {"User-Agent": "check-anonymous-repos"}
    if auth:
        import base64
        headers["Authorization"] = "Basic " + base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return Answer(r.status, dict(r.headers.items()), r.read())
    except urllib.error.HTTPError as e:
        return Answer(e.code, dict(e.headers.items()) if e.headers else {}, e.read())
    except ssl.SSLCertVerificationError as e:
        raise Unreachable(
            f"the TLS certificate of {url} is not trusted on this host ({e.reason}). "
            "The proxy's CA has to be installed first: "
            "install your CA into the system trust store of this host") from e
    except socket.timeout as e:
        raise Unreachable(f"{url} did not answer within {timeout}s") from e
    except urllib.error.URLError as e:
        raise Unreachable(f"{url} cannot be reached: {e.reason}") from e
    except OSError as e:
        raise Unreachable(f"{url} cannot be reached: {e}") from e

def _eula(answer):
    return answer.status == 503 and "EULA" in answer.text(4000)

# The decision, separated from the network: `fetch` is injected so the self-test cases below can drive it.
def check(base, declared, fetch, probe=False):
    out = []
    base = base.rstrip("/")

    if not declared:
        return EXIT_TOOL, ["REFUSE: nothing was declared to check for. An empty "
                           "list would pass trivially, which is the one answer "
                           "this must never give."]

    try:
        ping = fetch(f"{base}/api/system/ping")
    except Unreachable as e:
        return EXIT_REFUSE, [f"REFUSE: {e}",
                             "apt has no fallback — with the switch on, every "
                             "apt run on this host would fail the same way."]
    if _eula(ping):
        return EXIT_REFUSE, [
            "REFUSE: Artifactory answers 503 \"accept the EULA first\". Nothing "
            "can be fetched through any repository until an admin accepts "
            f"JFrog's terms at {base.rsplit('/', 1)[0]}/ui/ ."]
    if ping.status != 200:
        return EXIT_REFUSE, [f"REFUSE: {base}/api/system/ping answered "
                             f"{ping.status}, not 200 — Artifactory is not "
                             f"healthy here: {ping.text()!r}"]

    try:
        listing = fetch(f"{base}/api/repositories")
    except Unreachable as e:
        return EXIT_REFUSE, [f"REFUSE: {e}"]

    if _eula(listing):
        return EXIT_REFUSE, ["REFUSE: the repository listing answers 503 "
                             "\"accept the EULA first\" — see above."]
    if listing.status in (401, 403):
        return EXIT_REFUSE, [
            f"REFUSE: an anonymous GET of {base}/api/repositories answered "
            f"{listing.status}. Anonymous read is switched off entirely "
            "for this proxy. containerd and apt send no credentials, so "
            "with the switch on they would get exactly this."]
    if listing.status != 200:
        return EXIT_REFUSE, [f"REFUSE: {base}/api/repositories answered "
                             f"{listing.status}: {listing.text()!r}"]
    if "x-artifactory-id" not in listing.headers:
        return EXIT_REFUSE, [
            f"REFUSE: {base}/api/repositories answered 200 but without an "
            "X-Artifactory-Id header — something OTHER than Artifactory is "
            "answering that address on this host. Check DNS and /etc/hosts "
            "before believing anything else on this page."]

    try:
        body = json.loads(listing.body or b"")
    except ValueError as e:
        return EXIT_REFUSE, [
            f"REFUSE: the repository listing is not JSON ({e}); it starts with "
            f"{listing.text(80)!r}. A login or error page with a 200 on it "
            "would otherwise be read as \"zero repositories\"."]
    if not isinstance(body, list):
        return EXIT_REFUSE, [f"REFUSE: the repository listing is {type(body).__name__}, "
                             "not a list of repositories."]

    visible = [e["key"] for e in body if isinstance(e, dict) and "key" in e]
    missing = [k for k in declared if k not in visible]
    if missing:
        return EXIT_REFUSE, [
            f"REFUSE: {len(missing)} of {len(declared)} declared repositories are "
            "invisible to an anonymous client: " + ", ".join(missing),
            "containerd and apt fetch anonymously, so what they cannot see they "
            "cannot use. Either the repository does not exist, or anonymous read "
            "is not granted on it.",
            "Do not set artifact_proxy_enabled: true until this line is gone."]

    out.append(f"all {len(declared)} declared repositories are visible anonymously")
    extra = [k for k in visible if k not in declared]
    if extra:
        out.append(f"(ignored, not declared in artifact_remotes: {', '.join(sorted(extra))})")

    if probe:
        denied = []
        for key in declared:
            try:
                a = fetch(f"{base}/{key}/")
            except Unreachable as e:
                denied.append(f"{key}: {e}")
                continue
            if a.status in (401, 403) or _eula(a):
                denied.append(f"{key}: HTTP {a.status}")
        if denied:
            return EXIT_REFUSE, out + [
                "REFUSE: these repositories are listed but refuse an anonymous "
                "read: " + "; ".join(denied),
                "A permission that grants listing without read is the "
                "shape this catches — the listing check alone would pass."]
        out.append(f"and all {len(declared)} answer an anonymous read")

    return EXIT_OK, out

def _answer(status=200, body=b"", artifactory=True):
    h = {"X-Artifactory-Id": "art-1", "Content-Type": "application/json"} if artifactory else {}
    return Answer(status, h, body)

def _listing(keys, types=None):
    types = types or {}
    return json.dumps([{"key": k, "type": types.get(k, "REMOTE"), "url": "https://x"}
                       for k in keys]).encode()

def _fake(ping=None, listing=None, per_repo=None, raise_on=None):
    def fetch(url):
        if raise_on and raise_on in url:
            raise Unreachable(f"{url} cannot be reached: "
                              "[Errno 111] Connection refused (fixture)")
        if url.endswith("/api/system/ping"):
            return ping or _answer(200, b"OK")
        if url.endswith("/api/repositories"):
            return listing if listing is not None else _answer(200, _listing([]))
        key = url.rstrip("/").rsplit("/", 1)[-1]
        return (per_repo or {}).get(key, _answer(200, b"<html>index</html>"))
    return fetch

# Built-in test cases; the checker runs them before every measurement and gives no verdict if one fails.
def self_test():
    base = "https://proxy.home.arpa/artifactory"
    declared = ["example-docker", "example-ghcr", "example-apt"]
    eula_body = b'{"errors":[{"status":503,"message":"In order to use the artifact proxy ' \
                b'you must accept the EULA first"}]}'

    cases = [
        ("A  every declared repository visible, plus an undeclared LOCAL one",
         declared, _fake(listing=_answer(200, _listing(declared + ["example-repo-local"],
                                                       {"example-repo-local": "LOCAL"}))),
         False, EXIT_OK, "example-repo-local"),

        ("B  one declared repository invisible to anonymous — MUST FAIL",
         declared, _fake(listing=_answer(200, _listing(["example-docker", "example-ghcr"]))),
         False, EXIT_REFUSE, "example-apt"),

        ("C  anonymous sees nothing at all (no anonymous permission) — MUST FAIL",
         declared, _fake(listing=_answer(200, _listing([]))),
         False, EXIT_REFUSE, "invisible"),

        ("D  anonymous read switched off entirely (403) — MUST FAIL, own cause",
         declared, _fake(listing=_answer(403, b"forbidden")),
         False, EXIT_REFUSE, "Anonymous read is switched off"),

        ("E  the EULA still blocks (503) — MUST FAIL naming the EULA, not the repos",
         declared, _fake(ping=_answer(503, eula_body)),
         False, EXIT_REFUSE, "EULA"),

        ("F  Artifactory unreachable — MUST FAIL, never a quiet pass",
         declared, _fake(raise_on="/api/system/ping"),
         False, EXIT_REFUSE, "cannot be reached"),

        ("G  200 with an HTML login page instead of JSON — MUST FAIL, not \"0 repos\"",
         declared, _fake(listing=_answer(200, b"<html><body>Log in</body></html>")),
         False, EXIT_REFUSE, "not JSON"),

        ("H  200 from something that is not Artifactory (no X-Artifactory-Id) — MUST FAIL",
         declared, _fake(listing=Answer(200, {}, _listing(declared))),
         False, EXIT_REFUSE, "X-Artifactory-Id"),

        ("I  an empty declaration — MUST refuse to measure, exit 2, never pass",
         [], _fake(listing=_answer(200, _listing([]))),
         False, EXIT_TOOL, "never give"),

        ("J  --probe: listed, but the read is denied — MUST FAIL where the "
         "listing check alone would pass",
         declared, _fake(listing=_answer(200, _listing(declared)),
                         per_repo={"example-ghcr": _answer(403, b"forbidden")}),
         True, EXIT_REFUSE, "listed but refuse"),

        ("K  --probe: everything readable",
         declared, _fake(listing=_answer(200, _listing(declared))),
         True, EXIT_OK, "anonymous read"),
    ]

    failures = 0
    for name, decl, fetch, probe, want_code, needle in cases:
        code, lines = check(base, decl, fetch, probe=probe)
        text = " ".join(lines)
        if code != want_code:
            print(f"FAIL {name}: exit {code}, expected {want_code} — {text}")
            failures += 1
        elif needle not in text:
            print(f"FAIL {name}: exit {code} as expected, but the output does "
                  f"not name {needle!r} — {text}")
            failures += 1
        else:
            print(f"  ok   {name}")

    print(f"{'FAIL' if failures else 'OK'}   {len(cases)} cases, "
          f"{sum(1 for c in cases if c[4] != EXIT_OK)} of them must-fail, "
          f"{failures} unexpected")
    return EXIT_REFUSE if failures else EXIT_OK

# Command line entry; --self-test runs only the built-in test cases.
def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", default=DEFAULT_BASE)
    p.add_argument("--declared", default="",
                   help="comma-separated repository keys, from artifact_remotes")
    p.add_argument("--probe", action="store_true",
                   help="also read every declared repository, not just the listing")
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    p.add_argument("--insecure", action="store_true",
                   help="skip TLS verification (a measurement, not a mode)")
    p.add_argument("--netrc", default="",
                   help="send the login this netrc file holds for the host of --base")
    p.add_argument("--self-test", action="store_true", dest="self_test")
    p.add_argument("--no-self-test", action="store_true", dest="no_self_test",
                   help="do not run the self-test cases before measuring")
    args = p.parse_args(argv)

    if args.self_test:
        return self_test()

    if not args.no_self_test:
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self_test()
        if rc != EXIT_OK:
            print("REFUSE: this checker fails its own self-test cases, so its "
                  "verdict about Artifactory means nothing:")
            print(buf.getvalue().rstrip())
            return EXIT_TOOL

    declared = [k.strip() for k in args.declared.split(",") if k.strip()]

    auth = None
    if args.netrc:
        import netrc
        from urllib.parse import urlparse
        try:
            entry = netrc.netrc(args.netrc).authenticators(urlparse(args.base).hostname)
        except (OSError, netrc.NetrcParseError) as e:
            print(f"REFUSE: --netrc {args.netrc} cannot be read: {e}")
            return EXIT_TOOL
        if not entry:
            print(f"REFUSE: --netrc {args.netrc} has no login for {urlparse(args.base).hostname}")
            return EXIT_TOOL
        auth = (entry[0], entry[2])

    def fetch(url):
        return http_get(url, timeout=args.timeout, insecure=args.insecure, auth=auth)

    code, lines = check(args.base, declared, fetch, probe=args.probe)
    for line in lines:
        print(line)
    return code

if __name__ == "__main__":
    sys.exit(main())
