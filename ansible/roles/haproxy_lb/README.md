# haproxy_lb

A pair of load balancers in front of a Kubernetes cluster: HAProxy passes TCP through to the API
(6443), the RKE2 supervisor (9345) and the ingress (80/443); keepalived moves one virtual address
(`k8s_vip`) between the two.

- HAProxy checks each backend on its real port; the configuration is validated with
  `haproxy -c` before it is installed.
- keepalived lowers a node's priority when its HAProxy is not running, so the address moves to the
  healthy node.
- The role asserts that exactly one load balancer holds the virtual address. Address the pair as a
  whole: a run limited to one load balancer cannot know.
- **Settle before a reboot:** `tasks/settle.yml` waits, bounded in time, until both nodes run
  keepalived and HAProxy, the address sits on exactly the node with the highest priority, and
  several reads in a row agree. Use it before taking one of the pair down for maintenance; it
  fails closed.
