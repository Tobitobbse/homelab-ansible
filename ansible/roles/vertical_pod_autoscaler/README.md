# vertical_pod_autoscaler

The Vertical Pod Autoscaler **recommender**, installed through `helm_release`, and nothing else.

- The updater and the admission controller are off: the VPA only writes recommendations into the
  `VerticalPodAutoscaler` objects you create, and never evicts or changes a pod.
- Before the install the role checks that the metrics API is served (the recommender reads usage
  from it); after the install it waits for the Deployment and for the CRD to be established, then
  reports how many objects carry a recommendation and fails on an object the recommender refuses
  (`ConfigUnsupported`), typically a target owned by an operator.
- The VPA objects themselves are yours to apply afterwards.

## Inputs

`vertical_pod_autoscaler_chart_version` and `vertical_pod_autoscaler_namespace` (inventory), plus
the play variables `target_cluster` and `target_kubeconfig`, the cluster map `cluster_kubeconfigs`
and `helm_values_dir`.

## Needs

A cluster with a metrics server (RKE2 ships one), `kubectl_bin` and the `helm_release` role.
