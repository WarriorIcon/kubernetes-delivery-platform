# Network isolation results

A local run on 2 December 2026 used the three-node kind configuration in
[this repository](../local/kind/cluster.yaml), Calico and the pinned BusyBox
[fixture](../local/network-policy/baseline.yaml). The requests went from the
second worker to a Service backed by a single Pod on the first worker.

| Server ingress configuration | allowed-client | blocked-client |
| --- | --- | --- |
| No policy selects the server | HTTP body received | HTTP body received |
| Empty ingress rule list | Timed out | Timed out |
| Empty list plus the allow policy | HTTP body received | Timed out, exit 1 |

The successful response was `network-policy server reached`. During isolation,
the server still served that response on loopback. After restoring traffic to
one client, the other remained blocked. The test namespace was removed.

**What this establishes.** The baseline verifies Service discovery and
cross-worker reachability for both clients. The loopback check distinguishes
an ingress failure from a stopped HTTP process. Allowing only one of the
original clients narrows the result to the policy selector.

**Limits.** This was a functional test on a single Docker host. It did not
measure policy convergence time, test egress restrictions, authenticate
workload identity or exercise a managed cloud network. The observation
predates this repository's first public snapshot. The offline checks verify
the manifests, while [the live procedure](network-policy.md) reproduces the
three traffic states.
