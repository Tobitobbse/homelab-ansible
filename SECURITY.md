# Security

Please report a vulnerability privately through GitHub's "Report a vulnerability" button
(Security tab of this repository) rather than in a public issue. You will get an answer within
two weeks.

This repository contains no credentials. The example inventory uses `home.arpa` names (RFC 8375)
and addresses from the documentation ranges of RFC 5737 (192.0.2.0/24, 198.51.100.0/24), which
reach no real machine; secrets such as the RKE2 join token belong in an ansible-vault file you
create yourself.
