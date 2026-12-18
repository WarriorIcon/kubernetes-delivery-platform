#!/usr/bin/env bash
set -eu
# No external commands or real session setup in this test.
PATH=/nonexistent
source() { [[ $1 == scripts/session.sh ]]; }
boot=test run=test KUBECONFIG=test
python3() {
  if [[ $1 == scripts/release.py && $2 == --verify-sync ]]; then
    local phase
    read -r phase || return 1
    [[ $failure != mismatch && ( $3 == current || $3 == "$phase" ) ]]
  elif [[ $1 == scripts/release.py ]]; then
    echo "${test_workload:-orders postgres}"
  fi
}
terraform() { echo test; }
kubectl() { echo https://test.invalid; }
git() { echo abc; }
builtin source scripts/cluster.sh >/dev/null

sleep() { [[ $1 == 2 ]]; }
kdev() {
  if [[ $* == *'jsonpath={.operation}' ]]; then
    if [[ $failure == active || ( $failure == parent && $4 == */kdp-root ) ]]; then echo syncing; fi
    return 0
  fi
  if [[ $1 == get && $2 == -k ]]; then
    [[ $3 == "kubernetes-baseline/network-policies/overlays/$workload" && $failure != file ]]
    return
  fi
  if [[ $3 == wait && $* == *'.helm.valueFiles['* ]]; then
    local file="applications/$workload/dev/image.yaml"
    if [[ ${selected:-a} == b ]]; then file="examples/release-a-b/$workload/release-b.yaml"; fi
    [[ $* == *"=../../../$file "* ]] || return 1
  fi
  case "$3 $4" in
    "get networkpolicies") echo "${baseline-${closed}}" ;;
    "get applications.argoproj.io") echo "${selected:-a}" ;;
    "get deployment/$workload") echo "${fake_ready:-2}" ;;
  esac
  [[ $failure != "$3" && $failure != "$4" ]]
}

# In the documented && chain, errexit alone cannot stop a failed check.
failure=none
closed='default-deny-ingress|{}|Ingress|'
check_baseline
for current in '' "$closed$closed" "${closed}{}" 'default-deny-ingress|{"matchLabels":{"app":"a"}}|Ingress|'; do
  if baseline=$current check_baseline 2>/dev/null; then exit 1; fi
done
wait_network
if failure=wait wait_network || failure=file wait_network || failure=mismatch wait_network; then exit 1; fi
wait_release a >/dev/null
for failure in wait hpa/orders rollout "$app" pods active parent unavailable mismatch applications.argoproj.io; do
  fake_ready=2
  if [[ $failure == unavailable ]]; then fake_ready=1; fi
  if wait_release a >/dev/null && true; then
    echo "Unexpected success after $failure" >&2
    exit 1
  fi
done

failure=none fake_ready=2 test_workload='sample stateless'
check_target >/dev/null
wait_network
selected=a
wait_release a >/dev/null
if wait_release b >/dev/null; then exit 1; fi
selected=b
wait_release b >/dev/null
[[ $storage == stateless && $workload == sample ]]

# TRACK_DEV may be different when reconnecting. Read the actual ApplicationSet.
argo=/nonexistent TRACK_DEV=false
digest=ghcr.io/demo/sample@sha256:$(printf '%064d' 1)
other=ghcr.io/demo/sample@sha256:$(printf '%064d' 2)
kdev() {
  case "$*" in
    'get crd/applicationsets.argoproj.io --ignore-not-found -o name')
      if [[ $failure != uninstalled ]]; then echo installed; fi ;;
    '-n argocd get applications.argoproj.io/kdp-root --ignore-not-found '*)
      if [[ $failure == missing ]]; then echo ghcr.io/demo/sample; fi ;;
    '-n argocd get applicationsets.argoproj.io/dev-image --ignore-not-found -o jsonpath='*)
      case $failure in
        absent|missing) ;;
        error) echo 'dev-image ErrorOccurred=True ParametersGenerated=False ResourcesUpToDate=False' ;;
        stale) echo 'dev-image ErrorOccurred=False ResourcesUpToDate=False ParametersGenerated=True' ;;
        *) echo 'dev-image ParametersGenerated=True ResourcesUpToDate=True ErrorOccurred=False' ;;
      esac ;;
    '-n argocd get deployment/argocd-applicationset-controller '*)
      if [[ $failure == stopped ]]; then echo 0/1; else echo 1/1; fi ;;
    '-n argocd get applications.argoproj.io/sample '*)
      if [[ $failure == invalid ]]; then echo 'image:latest'; else echo "$digest"; fi ;;
    '-n app-dev get deployment/sample '*)
      if [[ $failure == lag ]]; then echo "$other"; else echo "$digest"; fi ;;
    '-n app-dev get pods -l app.kubernetes.io/name=sample '*)
      case $failure in
        partial) echo "$other $digest" ;;
        empty) ;;
        unavailable) return 1 ;;
        *) echo "$digest $digest" ;;
      esac ;;
    *) return 1 ;;
  esac
}
status=$(tracked_status)
[[ $status == *"ErrorOccurred=False"*"Application image  $digest"*"Deployment image   $digest"* ]]
for failure in absent uninstalled; do
  status=$(TRACK_DEV=true tracked_status)
  [[ -z $status ]]
done
for failure in missing stopped error stale lag partial empty invalid unavailable; do
  if tracked_status >/dev/null 2>&1; then echo "Missed tracking failure $failure" >&2; exit 1; fi
done
