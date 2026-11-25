#!/bin/sh
# Print what the settle wait needs from one load balancer, in a fixed, parseable shape: time,
# service states, the IPv4 addresses, and the lines of keepalived.conf that decide who is master.
# Each section ends with its own exit status, and an end marker proves the output is not cut off.
conf="${1:-/etc/keepalived/keepalived.conf}"

# The node's own clock: the decider uses it to check that two reads are really spaced apart.
echo "epoch=$(date +%s)"
echo "keepalived=$(systemctl is-active keepalived 2>/dev/null)"
echo "haproxy=$(systemctl is-active haproxy 2>/dev/null)"
echo "--- ip"
ip -o -4 addr show
echo "ip-rc=$?"
echo "--- conf"
grep -E '^[[:space:]]*(state|priority|nopreempt|preempt|preempt_delay)([[:space:]]|$)' "$conf"
echo "conf-rc=$?"
echo "--- end"
