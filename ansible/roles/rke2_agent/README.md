# rke2_agent

RKE2 worker nodes. Writes the agent configuration, installs the same pinned `rke2_version` as the
servers, joins through the registration address (`k8s_api_host`, port 9345) and waits until the node
reports Ready in the cluster.
