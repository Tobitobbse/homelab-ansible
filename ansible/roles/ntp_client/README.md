# ntp_client

Points chrony at the local time servers (the hosts in the `time_servers` group) in addition to the
distribution's sources, then asks chronyd whether those servers really answer, have an upstream and
agree with this clock (`ntp_client_max_offset`, `ntp_client_max_stratum`). A unit that runs is not
the same as a clock that is synchronised; this role checks the latter.
