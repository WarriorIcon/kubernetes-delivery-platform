# Kubernetes Delivery Platform

Two clients on the same Kubernetes worker call an HTTP service on another
worker. Both resolve the same Service name. After Calico applies the ingress
policies, one client gets a response and the other times out. The server stays
ready throughout.

[Cluster setup](docs/local-cluster.md) · [Reproduce the traffic test](docs/network-policy.md) · [Results and limits](docs/results.md)

```mermaid
flowchart LR
    subgraph Worker2["Worker 2"]
        A["allowed-client"]
        B["blocked-client"]
    end
    S["Service • TCP 8080"]
    subgraph Worker1["Worker 1"]
        H["HTTP server"]
    end
    A -->|allowed| S
    B -.->|blocked by server ingress policy| S
    S --> H
```

## Inspect the configuration locally

Use Linux or WSL with GNU Make and `kubectl`. The validation suite also uses
Python 3 and PyYAML (`python3-yaml` on Ubuntu). Run from the repository root.

```bash
make render
make validate
```

`make render` prints the final seven Kubernetes objects using the Kustomize
version built into `kubectl`. Neither command contacts a cluster, builds an
image or needs cloud credentials. The same tests run in GitHub Actions on
pull requests and pushes to `main`.

The tests check that the Calico pool matches the kind Pod CIDR and audit
mounts reach the API server. They verify that the Deployment and Service
select the server Pods, TCP port 8080 maps to the intended container port,
and the policy admits only the intended fixture client. To see actual enforcement,
[create the three-node kind cluster](docs/local-cluster.md) and
[run the requests](docs/network-policy.md). The live example needs Docker,
kind and network access to pull the pinned dependencies.

## Scope

This repository currently provides a repeatable Kubernetes environment and
an independent check of its network boundary. The [example](local/network-policy/)
uses a small, pinned BusyBox image so it can run before an application registry
or database exists.

The planned GitOps delivery path uses Terraform on Google Cloud (GCP), GitHub
Actions for validation and Argo CD to reconcile reviewed image digests on
GKE. This version deploys no cloud infrastructure. Application builds and
tests belong to the application repository.
