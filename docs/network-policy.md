# Verify cross-worker ingress filtering

Start with the [local cluster](local-cluster.md). The example runs an HTTP
server on `devops-lab-worker` and two client Pods on `devops-lab-worker2`.
The clients share a namespace and network path. Only their `access` labels
differ for the policy decision.

Run these Bash blocks from the repository root in one terminal. Check that
`network-policy-lab` is unused before starting. Stop if it belongs to another
workload. `make render` shows the final state, so applying its output here
would skip the two controls.

## Establish reachability

```bash
kubectl --context kind-devops-lab get namespaces
kubectl --context kind-devops-lab apply -f local/network-policy/baseline.yaml
kubectl --context kind-devops-lab -n network-policy-lab rollout status deployment/server --timeout=180s
kubectl --context kind-devops-lab -n network-policy-lab wait --for=condition=Ready pod/allowed-client pod/blocked-client --timeout=180s
kubectl --context kind-devops-lab -n network-policy-lab get pods -o wide

request_from() {
  kubectl --context kind-devops-lab -n network-policy-lab exec "$1" -- \
    wget -T 3 -O - http://server.network-policy-lab.svc.cluster.local:8080/
}
request_from allowed-client
request_from blocked-client
```

Check the node names and confirm both requests print
`network-policy server reached`. Each client uses the same DNS name and a
three-second network timeout. Resolve any baseline failure before adding
policies.

## Isolate server ingress

```bash
kubectl --context kind-devops-lab apply -f local/network-policy/deny-ingress.yaml
request_from allowed-client
request_from blocked-client
kubectl --context kind-devops-lab -n network-policy-lab exec deployment/server -- \
  wget -T 3 -O - http://127.0.0.1:8080/
```

The first two commands that send traffic should time out with a nonzero exit.
The final request should return the original response. If enforcement is
still converging, repeat the two client calls after a few seconds. An HTTP
error, a failed DNS lookup or a kubectl authorization failure is a different
outcome. Inspect the server, Service endpoints and policies if results differ.

```bash
kubectl --context kind-devops-lab -n network-policy-lab get pods --show-labels
kubectl --context kind-devops-lab -n network-policy-lab get endpointslices -l kubernetes.io/service-name=server
kubectl --context kind-devops-lab -n network-policy-lab describe networkpolicy
```

## Allow a single client

```bash
kubectl --context kind-devops-lab apply -f local/network-policy/allow-client.yaml
request_from allowed-client
request_from blocked-client
kubectl --context kind-devops-lab -n network-policy-lab get networkpolicy
```

Expect the first request to succeed and the second to time out. Both
[NetworkPolicies](https://kubernetes.io/docs/concepts/services-networking/network-policies/)
still select the server. The empty policy isolates server ingress. The
additional rule allows TCP port 8080 from Pods labeled `access=allowed`
in the server's namespace. Kubernetes combines the allowed traffic from
all policies that select the Pod. Client egress stays open for DNS.

The test controls the labels. In a shared cluster, permission to create or
relabel Pods changes who can match this rule.

## Clean up

The following command removes every object in the dedicated test namespace.
Verify the context and namespace before running it. Reapplying the baseline
alone would leave the policies in place.

```bash
kubectl --context kind-devops-lab delete namespace network-policy-lab --timeout=120s
```
