#!/usr/bin/env python3
# Ask an NTP server the way a client does and print stratum, reference, time and offset.
# Needs only the standard library. Exit 0 on an answer, 1 on none (or on a fallback stratum with
# --max-stratum). A silent server looks exactly like a dead one, so the message names the usual
# cause: the client's network is not in the server's `allow` lines.
import argparse
import datetime
import os
import socket
import struct
import sys
import time

NTP_UNIX_DELTA = 2208988800

# An NTP timestamp is 32 bits of seconds since 1900 and 32 bits of fraction. Keep the fraction:
# reading only the seconds makes every offset look like minus the fraction of the current second.
def ntp_to_unix(raw):
    seconds, fraction = struct.unpack("!II", raw)
    return seconds - NTP_UNIX_DELTA + fraction / 2**32

def unix_to_ntp(value):
    seconds = int(value)
    fraction = int((value - seconds) * 2**32) & 0xFFFFFFFF
    return struct.pack("!II", seconds + NTP_UNIX_DELTA, fraction)

# One client-mode request. The random low bytes of the transmit timestamp are echoed by the
# server, so a reply that does not carry them is not an answer to this request.
def query(host, timeout=3.0):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        t1 = time.time()
        origin = unix_to_ntp(t1)[:6] + os.urandom(2)
        packet = b"\x23" + 39 * b"\0" + origin
        sock.sendto(packet, (host, 123))
        data, _ = sock.recvfrom(96)
        t4 = time.time()
    finally:
        sock.close()

    if len(data) < 48:
        raise ValueError(f"short reply, {len(data)} bytes")
    if data[24:32] != origin:
        raise ValueError("reply does not echo our transmit timestamp")

    li_vn_mode, stratum, _poll, _precision = struct.unpack("!BBBb", data[0:4])
    refid = data[12:16]
    t2 = ntp_to_unix(data[32:40])
    t3 = ntp_to_unix(data[40:48])

    if stratum <= 1:
        ref = refid.decode("ascii", "replace").rstrip("\0 ") or "-"
    else:
        ref = ".".join(str(b) for b in refid)

    return {
        "stratum": stratum,
        "leap": li_vn_mode >> 6,
        "ref": ref,
        "utc": datetime.datetime.fromtimestamp(t3, datetime.timezone.utc)
        .strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
        # The standard NTP offset and round-trip delay from the four timestamps.
        "offset_ms": ((t2 - t1) + (t3 - t4)) / 2 * 1000,
        "rtt_ms": ((t4 - t1) - (t3 - t2)) * 1000,
    }

def main():
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--max-stratum", type=int, default=0,
                        help="fail when the server answers at this stratum or "
                             "above (its `local stratum` fallback); 0 = report "
                             "only, the default for interactive use")
    parser.add_argument("address")
    args = parser.parse_args()

    host = args.address
    try:
        r = query(host)
    except Exception as exc:
        print(
            f"{host}: no answer on UDP 123 ({type(exc).__name__}: {exc}). "
            "Either chronyd is not serving there, or THIS machine's address is "
            "not covered by ntp_server_allow_networks — chrony drops a request "
            "from an unlisted network silently, which looks exactly like a dead "
            "server. Check the allow lines in "
            "/etc/chrony/conf.d/10-ntp-server.conf first.",
            file=sys.stderr,
        )
        return 1

    unsynced = " UNSYNCHRONISED (leap=3)" if r["leap"] == 3 else ""
    print(
        f"{host}: stratum {r['stratum']}, ref {r['ref']}, "
        f"utc {r['utc']}, offset {r['offset_ms']:+.1f} ms, "
        f"rtt {r['rtt_ms']:.1f} ms{unsynced}"
    )

    if args.max_stratum > 0:
        if r["stratum"] >= args.max_stratum:
            print(
                f"{host}: answers at stratum {r['stratum']} — that is its "
                f"`local stratum {args.max_stratum}` fallback, so it has no "
                "upstream of its own right now. Right after a restart this "
                "clears within seconds; if it persists, the server cannot "
                "reach ntp_server_upstream_servers. Look on the server: "
                "`chronyc sources`.",
                file=sys.stderr,
            )
            return 1
        if r["leap"] == 3:
            print(
                f"{host}: announces leap=3, 'clock not synchronised'. It is "
                "answering but tells every client not to use it.",
                file=sys.stderr,
            )
            return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
