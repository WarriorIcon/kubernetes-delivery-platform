#!/usr/bin/env bash
set -eu
# No external commands or real session setup in this test.
PATH=/nonexistent
source() { [[ $1 == scripts/session.sh ]]; }
boot=test run=test KUBECONFIG=test
python3() { :; }
terraform() { echo test; }
kubectl() { echo https://test.invalid; }
git() { echo abc; }
builtin source scripts/cluster.sh >/dev/null

claim=original-volume original=/r/example
kdev() {
  case "$3 $4" in
    "get $app") echo "deploy/shortener/a deploy/shortener/a abc Synced Healthy${active:-}" ;;
    "get pvc") echo "${volume:-$claim}" ;;
  esac
  [[ $failure != "$3" && $failure != "$4" ]]
}

# In the documented && chain, errexit alone cannot stop a failed check.
failure=none
wait_release a >/dev/null
check_link a
for failure in wait rollout "$app" pods pvc exec active replaced; do
  active='' volume=$claim
  if [[ $failure == active ]]; then active=syncing; fi
  if [[ $failure == replaced ]]; then volume=new-volume; fi
  if wait_release a >/dev/null && check_link a && true; then
    echo "Unexpected success after $failure" >&2
    exit 1
  fi
done
