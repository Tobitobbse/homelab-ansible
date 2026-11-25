# rke2_server

RKE2 control-plane nodes. The first host of `rke2_servers` bootstraps the cluster; further servers
join one at a time (several etcd members joining at once can cost the quorum). The role writes the
configuration, installs a pinned `rke2_version`, waits for the API and the node to be ready, and
writes a named kubeconfig to the control node. The API name (`k8s_api_host`) goes into the server
certificate through `rke2_tls_sans`.
