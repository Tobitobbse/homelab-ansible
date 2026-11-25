# ntp_server

chrony that also serves time to the local network.

- Adds upstream servers to whatever the distribution's `chrony.conf` brings, through a drop-in,
  and checks first that the shipped configuration really reads that drop-in.
- `allow` lists the networks that may ask (`ntp_server_allow_networks`). chrony drops requests from
  other addresses without an answer and without a log line, so a missing entry looks like a broken
  server.
- A local stratum keeps the server answering while the upstream is unreachable.
- At the end a probe asks the server over the network like a client would, and the run fails if it
  does not answer with a usable time.
