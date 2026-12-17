#!/usr/bin/env bash
set -eu
# No external commands or real session setup in this test.
PATH=/nonexistent
source() { [[ $1 == scripts/session.sh ]]; }
boot=test run=test KUBECONFIG=test
python3() { if [[ $1 == scripts/release.py ]]; then echo "${test_workload:-url-shortener}"; fi; }
terraform() { echo test; }
kubectl() { echo https://test.invalid; }
git() { echo abc; }
builtin source scripts/cluster.sh >/dev/null

claim=original-volume original=/r/example
kdev() {
  case "$3 $4" in
    "get $app") echo "${selected:-deploy/shortener/a} ${selected:-deploy/shortener/a} abc Synced Healthy${active:-}" ;;
    "get deployment/$workload") echo "${fake_ready:-2}" ;;
    "get pvc") echo "${volume:-$claim}" ;;
  esac
  [[ $failure != "$3" && $failure != "$4" ]]
}

# In the documented && chain, errexit alone cannot stop a failed check.
failure=none
wait_release a >/dev/null
check_link a
for failure in wait hpa/url-shortener rollout "$app" pods pvc exec active replaced unavailable; do
  active='' volume=$claim fake_ready=2
  if [[ $failure == unavailable ]]; then fake_ready=1; fi
  if [[ $failure == active ]]; then active=syncing; fi
  if [[ $failure == replaced ]]; then volume=new-volume; fi
  if wait_release a >/dev/null && check_link a && true; then
    echo "Unexpected success after $failure" >&2
    exit 1
  fi
done

failure=none fake_ready=2 test_workload=http-service
check_target >/dev/null
selected=values.yaml
wait_release a >/dev/null
if wait_release b >/dev/null; then exit 1; fi
selected=release-b.yaml
wait_release b >/dev/null
if check_link a; then exit 1; fi
