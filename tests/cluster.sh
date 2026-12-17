#!/usr/bin/env bash
set -eu
# No external commands or real session setup in this test.
PATH=/nonexistent
source() { [[ $1 == scripts/session.sh ]]; }
boot=test run=test KUBECONFIG=test
python3() { if [[ $1 == scripts/release.py ]]; then echo "${test_workload:-orders postgres}"; fi; }
terraform() { echo test; }
kubectl() { echo https://test.invalid; }
git() { echo abc; }
builtin source scripts/cluster.sh >/dev/null

kdev() {
  if [[ $1 == get && $2 == -k ]]; then
    [[ $3 == "deploy/platform/overlays/$workload" && $failure != file ]]
    return
  fi
  case "$3 $4" in
    "get networkpolicies") echo "${baseline-${closed}}" ;;
    "get $app") echo "${selected:-../../applications/orders/values.yaml} ${selected:-../../applications/orders/values.yaml} abc Synced Healthy${active:-}" ;;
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
if failure=wait wait_network || failure=file wait_network; then exit 1; fi
wait_release a >/dev/null
for failure in wait hpa/orders rollout "$app" pods active unavailable; do
  active='' fake_ready=2
  if [[ $failure == unavailable ]]; then fake_ready=1; fi
  if [[ $failure == active ]]; then active=syncing; fi
  if wait_release a >/dev/null && true; then
    echo "Unexpected success after $failure" >&2
    exit 1
  fi
done

failure=none fake_ready=2 test_workload='sample stateless'
check_target >/dev/null
wait_network
selected=../../applications/sample/values.yaml
wait_release a >/dev/null
if wait_release b >/dev/null; then exit 1; fi
selected=../../applications/sample/release-b.yaml
wait_release b >/dev/null
[[ $storage == stateless && $workload == sample ]]
