# Run a local Kubernetes cluster

This configuration runs one control plane and two workers as Docker containers.
All three share the host kernel and resources. The reference setup uses
Linux or Ubuntu under WSL 2, Docker with Linux containers, standalone kind
v0.33.0, kubectl v1.36.1, Kubernetes v1.36.4 and Calico v3.33.0.

## Before creating the cluster

Run from the repository root. The [kind configuration](../local/kind/cluster.yaml)
mounts the audit policy and log directory using relative paths. Under WSL,
keep the clone on the Linux filesystem.

```bash
docker version
kind version
kubectl version --client
kind get clusters
```

- Use a fresh cluster name slot. If `devops-lab` already exists, inspect
  its context and configuration before deciding whether to reuse it.
- Check your LAN, VPN, WSL and Docker routes for overlap with the Pod range
  `10.244.0.0/16` and Service range `10.96.0.0/16`. A change to the Pod range
  also needs a matching change to the [Calico pool](../local/kind/calico-installation.yaml).
- The API binds to loopback on a free port. Keep host TCP port 8443 free.
  The first worker maps it to NodePort 30443 for a future gateway.
- The audit log contains actor names and request URIs. Keep `.local/audit`
  private. The Git ignore rules exclude the directory.

## Create the cluster

```bash
mkdir -p .local/audit
chmod 700 .local/audit
kind create cluster --name devops-lab --config local/kind/cluster.yaml
kubectl --context kind-devops-lab get nodes -o wide
```

kind updates the local kubeconfig. All subsequent commands explicitly select
the context. Nodes may be `NotReady` and CoreDNS may be pending because the
default CNI is disabled. A failed API server bootstrap requires separate
investigation.

## Install Calico

Follow the [Calico installation sequence](https://docs.tigera.io/calico/latest/getting-started/kubernetes/kind)
using the pinned version below. Run each command once on the fresh cluster,
stopping on any error. The CRD bundle is large, so use `create` to avoid a
client-side apply annotation. Inspect partially installed resources before
retrying a failed step.

```bash
manifests=https://raw.githubusercontent.com/projectcalico/calico/v3.33.0/manifests
kubectl --context kind-devops-lab create -f "$manifests/v3_projectcalico_org.yaml"
kubectl --context kind-devops-lab wait --for=condition=Established \
  crd/installations.operator.tigera.io crd/apiservers.operator.tigera.io \
  crd/tigerastatuses.operator.tigera.io --timeout=120s
kubectl --context kind-devops-lab create -f "$manifests/tigera-operator.yaml"
kubectl --context kind-devops-lab -n tigera-operator rollout status deployment/tigera-operator --timeout=180s
kubectl --context kind-devops-lab create -f local/kind/calico-installation.yaml
```

The operator configures the iptables dataplane and VXLAN for cross-node Pod
traffic. The Calico APIServer resource supplies validation and defaulting
webhooks in native v3 mode.

```bash
kubectl --context kind-devops-lab wait --for=create --for=condition=Available \
  tigerastatus/calico tigerastatus/apiserver --timeout=300s
kubectl --context kind-devops-lab wait --for=condition=Ready nodes --all --timeout=180s
kubectl --context kind-devops-lab -n kube-system rollout status deployment/coredns --timeout=180s
kubectl --context kind-devops-lab get nodes -o wide
kubectl --context kind-devops-lab get tigerastatus
```

Expect three Ready nodes, CoreDNS available, and both Calico components
available with no degraded condition. On timeout, inspect `get pods -A` and
`get events -A --sort-by=.metadata.creationTimestamp` in the same context.

## Verify auditing

The control-plane node mounts the host files, then its API server mounts the
same paths using the embedded [kubeadm v1beta4 patch](https://kubernetes.io/docs/reference/config-api/kubeadm-config.v1beta4/).
The [policy](../local/kind/audit-policy.yaml) records metadata without request
or response bodies. Request a known object, then look for the matching
completed event.

```bash
kubectl --context kind-devops-lab get namespace kube-system
sudo grep -F '"/api/v1/namespaces/kube-system"' .local/audit/audit.log | tail -n 3
```

Match `stage=ResponseComplete`, the requesting user, `verb=get`,
the object reference and a response code of 200. Concurrent controllers can
request the same object, so check the identity and timestamp. Keep raw audit
events local. The files rotate at 25 MiB, with up to three backups. The
seven-day retention rule is applied during log cleanup.

Continue with the [cross-worker HTTP test](network-policy.md).

## Retire the environment

Only delete a disposable cluster you created. Verify its name and consider
any other workloads first. The host audit directory remains after deletion.

```bash
kind get clusters
kind delete cluster --name devops-lab
kind get clusters
```

The node image digest comes from the [kind v0.33.0 release](https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0).
The audit configuration follows [kind's audit guide](https://kind.sigs.k8s.io/docs/user/auditing/)
with the newer kubeadm argument list and bounded retention.
