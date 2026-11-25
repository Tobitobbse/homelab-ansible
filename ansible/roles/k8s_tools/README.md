# k8s_tools

Client tools on the control node, installed into `~/.local/bin` without sudo: kubectl, helm, k9s,
kompose and promtool. Each download is checked against the checksum the project publishes; a
version without a published checksum is refused. Also writes kubectl shell completion.
