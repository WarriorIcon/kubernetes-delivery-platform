#!/usr/bin/env bash
# The default action renders and checks the chart. Only --install contacts GKE.
set -euo pipefail
mode=${1:---check}
case "$mode" in
  --check|--template|--install) ;;
  *) echo 'Expected --check, --template or --install.' >&2; exit 2 ;;
esac
if [[ -n ${!HELM_KUBE@} || -n ${HELM_DRIVER:-} ]]; then
  echo 'Use a shell without Helm identity, endpoint or storage overrides.' >&2
  exit 1
fi

version=10.20.12
digest=f97db3ace770f5e137a21fe0faaa4b5b849276991c4062c1e88ace8b6c147d22
tmp=$(mktemp -d)
chart="$tmp/argo-cd-$version.tgz"
trap 'rm -f -- "$chart"; rmdir "$tmp"' EXIT
helm pull "https://github.com/argoproj/argo-helm/releases/download/argo-cd-$version/argo-cd-$version.tgz" --destination "$tmp"
echo "$digest  $chart" | sha256sum --check --status || { echo 'Argo CD chart checksum mismatch.' >&2; exit 1; }
args=(argocd "$chart" --namespace argocd --values deploy/argocd/values-dev.yaml)
if [[ $mode == --template ]]; then
  helm template "${args[@]}" --kube-version 1.36.0
  exit
fi
helm template "${args[@]}" --kube-version 1.36.0 | "${PYTHON:-python3}" tests/helm.py
echo "Verified Argo CD chart $version and its namespace restrictions."
[[ $mode == --install ]] || exit 0

# Install on a clean baseline. The workload is a separate operator decision.
source scripts/cluster.sh
# Only the operator creates deny rules, quotas and observer Roles. No application runs yet.
[[ -z ${WORKLOAD:-} || $workload == "$WORKLOAD" ]] || { echo 'WORKLOAD differs from the release lock.' >&2; exit 1; }
python3 -m scripts.dev init platform
bash scripts/namespaces.sh install
check_baseline
if [[ $storage == postgres ]]; then kdev get storageclass standard-rwo; fi
kdev create namespace argocd
kdev create -f "$argo/application-crd.yaml" \
  -f "$argo/applicationset-crd.yaml" -f "$argo/appproject-crd.yaml"
kdev wait --for=condition=Established --timeout=90s \
  crd/{applications,applicationsets,appprojects}.argoproj.io
kdev create -f deploy/argocd/access.yaml
kdev create -f deploy/argocd/network-access.yaml
if [[ $storage == postgres ]]; then kdev create -f deploy/argocd/network-db-access.yaml; fi
kdev create -f deploy/argocd/root-access.yaml
kdev create -f "$argo/cluster.yaml"
helm install "${args[@]}" --wait --timeout 12m \
  --kubeconfig "$KUBECONFIG" --kube-context "$ctx" --kube-apiserver "$server"
kdev create -f "$argo/project.yaml" -f "$argo/network-project.yaml" -f "$argo/root-project.yaml"
check_baseline
kdev create -f "$argo/root.yaml"
wait_network
