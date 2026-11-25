# artifact_proxy_gate

Called by other roles before a host is switched to pull packages, images or charts through a
caching proxy (for example an artifact repository with remote repositories). It asks the proxy as
an unauthenticated client (the way containerd and apt reach it) which of the declared repositories it can
see and refuses the switch on this
host when one is missing, instead of letting the host fail later in the middle of an install.
With `artifact_proxy_enabled: false` (the default in the example inventory) nothing is switched and
every download goes to the upstream project.

## Backends

The check is configurable: `artifact_proxy_gate_checkers` maps a flavor to a checker script in
`files/`, and `artifact_proxy_flavor` selects one; an unknown flavor stops the run. One checker is
shipped, for JFrog Artifactory (`artifactory`): it reads the repository listing of its REST API, the
server header and the licence state. Another proxy needs its own checker with the same exit codes
(0 complete, 1 repositories missing, 2 could not measure).
