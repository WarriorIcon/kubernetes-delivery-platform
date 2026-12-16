#!/usr/bin/env bash
# One-time installation on a fresh, dedicated cluster. Never take over existing resources.
set -euo pipefail
source scripts/cluster.sh
kdev get storageclass standard-rwo
kdev create namespace argocd
kdev create -f "$argo/application-crd.yaml" \
  -f "$argo/applicationset-crd.yaml" -f "$argo/appproject-crd.yaml"
kdev wait --for=condition=Established --timeout=90s \
  crd/{applications,applicationsets,appprojects}.argoproj.io

# Register this cluster and grant access only to the application's namespace.
kdev create -f deploy/argocd/access.yaml
kdev create -f deploy/argocd/cluster.yaml
kdev -n argocd create -f "$argo/namespace-install.yaml"
kdev -n argocd patch configmap argocd-cm --type=merge \
  -p '{"data":{"resource.respectRBAC":"normal","application.resourceTrackingMethod":"annotation"}}'
kdev create -f "$argo/project.yaml"
for controller in deployment/argocd-{redis,repo-server,server} statefulset/argocd-application-controller; do
  kdev -n argocd rollout status "$controller" --timeout=4m
done
