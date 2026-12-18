#!/usr/bin/env bash
# Render the optional strategies without touching a cluster or installing CRDs.
set -euo pipefail

for mode in canary blue-green; do
  echo "Checking the $mode Rollout"
  manifests=$(kubectl kustomize --enable-helm "examples/rollouts/$mode")
  [[ $(grep -c '^kind: Rollout$' <<<"$manifests") == 1 ]]
  [[ $(grep -c '^kind: HorizontalPodAutoscaler$' <<<"$manifests") == 1 ]]
  [[ $manifests != *'kind: Deployment'* && $manifests != *'RollingUpdate'* ]]
  [[ $manifests == *$'scaleTargetRef:\n    apiVersion: argoproj.io/v1alpha1\n    kind: Rollout\n    name: http-service'* ]]
  if [[ $mode == canary ]]; then
    [[ $(grep -c '^kind: Service$' <<<"$manifests") == 1 ]]
    [[ $manifests == *'canary:'*'setWeight: 50'*'pause: {}'* ]]
  else
    [[ $(grep -c '^kind: Service$' <<<"$manifests") == 2 ]]
    [[ $manifests == *'name: http-service-preview'* ]]
    [[ $manifests == *'blueGreen:'*'activeService: http-service'*'autoPromotionEnabled: false'*'previewService: http-service-preview'* ]]
  fi
done
