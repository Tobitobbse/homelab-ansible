#!/usr/bin/env python3
# Check that chronyd on THIS host reaches, believes and watches the given NTP servers.
# "chrony is active" proves nothing, and neither does a line in a sources file: a server that drops
# requests from networks outside its `allow` list never answers, and a client that lists it looks
# perfectly configured. Usage: chrony_sources_check.py [--max-offset SEC] [--max-stratum N] <address>...
# Exit 0 when every server answers sanely, 1 with a PROBLEM line per fault, 2 on usage errors.
# It deliberately does not demand that a local server steers the clock: next to authenticated
# sources chronyd may rate a plain server '?' or 'T' and still be right (see the role's defaults).
import argparse
import os
import subprocess
import sys

# What the state characters of `chronyc sources` and the selection letters of `chronyc
# selectdata` mean, for the messages below.
SOURCES_STATE_TEXT = {
    "*": "current best source",
    "+": "combined into the clock",
    "-": "selectable, not combined",
    "?": "not selectable (chronyc sources cannot say why -- see selectdata)",
    "x": "FALSETICKER - disagrees with the other sources",
    "~": "too variable",
}

SELECT_STATE_TEXT = {
    "N": "noselect option set",
    "M": "not enough measurements yet",
    "s": "the source is not synchronised",
    "d": "root distance larger than maxdistance",
    "~": "jitter larger than maxjitter",
    "w": "waiting for other sources to get measurements",
    "S": "stale - only samples older than the other sources",
    "O": "stratum at or above the orphan stratum",
    "T": "not trusted: outside the interval of the authenticated sources",
    "x": "FALSETICKER - disagrees with the other sources",
    "W": "selectable, waiting for other sources",
    "P": "selectable, but another source has the prefer option",
    "U": "selectable, waiting for a new measurement",
    "D": "selectable, too distant to be combined",
    "+": "combined into the clock",
    "*": "current best source",
}

# Selection states that mean the source is unusable. 'T' and 'P' are not in the set: they are
# expected next to authenticated sources.
SELECT_FATAL = {"N", "M", "s", "d", "~", "w", "S", "O", "x"}
SOURCES_FATAL = {"x", "~"}

# -c prints CSV, -n keeps addresses numeric. None means chronyc failed or chronyd refused the
# command (a 501 answer), which callers must treat differently from an empty list.
def chronyc(*args):
    out = subprocess.run(
        [os.environ.get("CHRONYC", "chronyc"), "-c", "-n", *args],
        capture_output=True,
        text=True,
    )
    rows = [line.split(",") for line in out.stdout.splitlines() if line.strip()]
    if out.returncode != 0 or any(r[0].startswith("501") for r in rows):
        return None
    return rows

def main():
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--max-offset", type=float, default=0.5,
                        help="largest tolerated offset to a local server, seconds")
    parser.add_argument("--max-stratum", type=int, default=12,
                        help="the servers' `local stratum` fallback; at or above "
                             "it a server has lost its own upstream")
    parser.add_argument("addresses", nargs="*")
    args = parser.parse_args()

    expected = args.addresses
    if not expected:
        print("usage: chrony_sources_check.py [--max-offset SEC] "
              "[--max-stratum N] <address> [<address> ...]", file=sys.stderr)
        return 2

    source_rows = chronyc("sources")
    tracking_rows = chronyc("tracking")
    if source_rows is None or not tracking_rows:
        print("PROBLEM chronyc could not be asked for sources/tracking - is "
              "chronyd running?")
        return 1
    sources = {row[2]: row for row in source_rows if len(row) >= 10}

    select_rows = chronyc("selectdata")
    select = ({row[1]: row[0] for row in select_rows if len(row) >= 3}
              if select_rows else {})

    tracking = tracking_rows[0]
    leap = tracking[-1]

    problems = []
    for addr in expected:
        row = sources.get(addr)
        if row is None:
            problems.append(
                f"{addr}: not a source of chronyd at all. The sources file was not "
                "read - check that chrony.conf has `sourcedir /etc/chrony/sources.d` "
                "and that `chronyc reload sources` ran."
            )
            continue
        state, stratum, reach = row[1], int(row[3]), row[5]
        offset_ms = float(row[8]) * 1000
        error_ms = float(row[9]) * 1000
        sel = select.get(addr)
        sel_text = (f", selection {sel} ({SELECT_STATE_TEXT.get(sel, 'unknown')})"
                    if sel else "")
        print(
            f"{addr}: state {state} ({SOURCES_STATE_TEXT.get(state, 'unknown')}), "
            f"stratum {stratum}, reach {reach}, "
            f"offset {offset_ms:+.1f} ms +/- {error_ms:.1f} ms{sel_text}"
        )

        # The reach register is octal; zero means the server never answered.
        if int(reach, 8) == 0:
            problems.append(
                f"{addr}: configured but has NEVER answered this host. chrony on the "
                "server drops requests from networks missing in its `allow` lines "
                "without a reply (ntp_server_allow_networks), or UDP 123 is blocked "
                "on the way. Ask it directly: "
                f"ansible/roles/ntp_server/files/ntp_probe.py {addr}"
            )
            continue

        if stratum >= args.max_stratum:
            problems.append(
                f"{addr}: answers at stratum {stratum}. That is its `local stratum "
                f"{args.max_stratum}` fallback - the server has lost its own upstream "
                "and is serving its own guess. Check chronyc sources ON THAT SERVER; "
                "roles/ntp_server points it at ntp_server_upstream_servers."
            )
        if abs(offset_ms) > args.max_offset * 1000:
            problems.append(
                f"{addr}: answers, but its time is {offset_ms:+.1f} ms from this "
                f"clock - more than the {args.max_offset * 1000:.0f} ms allowed. "
                "One of the two is wrong; compare `chronyc tracking` here and there."
            )

        if sel is not None:
            if sel in SELECT_FATAL:
                problems.append(
                    f"{addr}: chronyd rates it '{sel}' "
                    f"({SELECT_STATE_TEXT.get(sel, 'unknown')}). Right after a reload "
                    "'M' and 'w' are normal for a minute; anything else here means "
                    "the source is unusable, not merely outvoted."
                )
            elif sel in ("T", "P"):
                print(
                    f"    -> '{sel}' is expected on this host and not a fault: the "
                    "distribution's NTS sources are authenticated, so chronyd's "
                    "default `authselectmode mix` gives them `trust`+`require` and "
                    "`prefer`. An unauthenticated LAN server can then be watched but "
                    "not used to steer the clock. See the header of this script."
                )
        elif state in SOURCES_FATAL:
            problems.append(
                f"{addr}: chronyd rates it '{state}' "
                f"({SOURCES_STATE_TEXT[state]}) - its time disagrees with the other "
                "sources. Check whether the server lost its upstream and runs on "
                "`local stratum`."
            )
        elif state == "?":
            print(
                f"    -> state '?' could not be explained: `chronyc selectdata` needs "
                "root (it answers only over chronyd's unix socket). Reach, stratum and "
                "offset above were checked instead; run this as root for the reason."
            )

    print(
        f"tracking: reference {tracking[1]}, stratum {tracking[2]}, "
        f"system clock {float(tracking[4]) * 1000:+.3f} ms from NTP time, leap {leap}"
    )
    if leap == "Not synchronised":
        problems.append("chronyd reports the system clock as NOT synchronised.")

    for p in problems:
        print("PROBLEM " + p)
    return 1 if problems else 0

if __name__ == "__main__":
    sys.exit(main())
