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
args=(argocd "$chart" --namespace argocd --values deploy/argocd/bootstrap/argo-cd-values.yaml)
# Follow dev only when the prepared release explicitly enables its generator.
tracked=${TRACK_DEV:-false}
if [[ $mode == --install ]]; then
  source scripts/cluster.sh
  [[ -f $dev/release.json ]] || { echo 'Run make release-ready with the original options before installing.' >&2; exit 1; }
  tracked=false
  if [[ -f $argo/child-dev-image.yaml ]]; then tracked=true; fi
fi
if [[ $tracked == true ]]; then
  args+=(--set applicationSet.replicas=1 --set-string 'applicationSet.extraArgs[0]=--policy=create-update')
fi
if [[ $mode == --template ]]; then
  helm template "${args[@]}" --kube-version 1.36.0
  exit
fi
helm template "${args[@]}" --kube-version 1.36.0 | "${PYTHON:-python3}" tests/helm.py "$tracked"
echo "Verified Argo CD chart $version and its namespace restrictions."
[[ $mode == --install ]] || exit 0

# Install on a clean baseline. The workload is a separate operator decision.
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
kdev create -f deploy/argocd/rbac/app-dev-workloads.yaml
kdev create -f "$argo/app-dev-network.yaml"
if [[ $storage == postgres ]]; then kdev create -f deploy/argocd/rbac/data-dev-network.yaml; fi
kdev create -f deploy/argocd/rbac/argocd-cache.yaml
kdev create -f "$argo/cluster.yaml"
helm install "${args[@]}" --wait --timeout 12m \
  --kubeconfig "$KUBECONFIG" --kube-context "$ctx" --kube-apiserver "$server"
kdev create -f "$argo/delivery.yaml" -f "$argo/platform-network.yaml" -f "$argo/platform-root.yaml"
check_baseline
kdev create -f "$argo/root.yaml"
wait_network
