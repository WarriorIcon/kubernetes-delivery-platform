#!/usr/bin/env bash
# Exercise the live recipes in an empty directory, with no kubeconfig or cloud clients.
set -euo pipefail
root=$PWD
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
mkdir scripts
touch deploy.yaml promote.yaml rollback.yaml
echo '[[ $1 == verify && ${fail:-} != namespace ]]' >scripts/namespaces.sh
export trace="$tmp/trace"
cat >scripts/cluster.sh <<'EOF'
[[ ${fail:-} != target ]] || return 1
workload=orders storage=${store:-stateless} app=applications.argoproj.io/orders argo=.
wait_network() { [[ ${fail:-} != network ]]; }
wait_release() { echo "wait $1" >>"$trace"; [[ ${fail:-} != "$1" ]]; }
python3() { [[ $* == 'scripts/database.py verify' && ${fail:-} != migration ]]; }
kdev() {
  case "$*" in
    '-n app-dev get deployment/orders service/orders hpa/orders --ignore-not-found -o name')
      if [[ ${fail:-} == occupied ]]; then echo service/orders; fi ;;
    '-n argocd get applications.argoproj.io/orders -o jsonpath={.operation}')
      if [[ ${fail:-} == busy ]]; then echo sync; fi ;;
    '-n argocd get applications.argoproj.io/orders --ignore-not-found -o name')
      if [[ ${fail:-} == child ]]; then echo existing; fi ;;
    '-n argocd get applications.argoproj.io/kdp-root -o jsonpath={.operation}')
      if [[ ${fail:-} == parent ]]; then echo sync; fi ;;
    '-n argocd patch applications.argoproj.io/kdp-root --type=json --patch-file ./deploy.yaml') echo create >>"$trace" ;;
    '-n argocd patch applications.argoproj.io/kdp-root --type=json --patch-file ./promote.yaml') echo promote >>"$trace" ;;
    '-n argocd patch applications.argoproj.io/kdp-root --type=json --patch-file ./rollback.yaml') echo rollback >>"$trace" ;;
    *) echo "Unexpected kubectl arguments: $*" >&2; return 1 ;;
  esac
}
EOF

run() {
  : >"$trace"
  make -s -f "$root/Makefile" WORKLOAD=orders "$@"
}
refuse() {
  if run "$@" 2>/dev/null || grep -Eq '^(create|promote|rollback)$' "$trace"; then
    echo "Unexpected live operation: $* (${fail:-})" >&2
    exit 1
  fi
}
run deploy
[[ $(cat "$trace") == $'create\nwait a' ]]
store=postgres run deploy
[[ $(cat "$trace") == $'create\nwait a' ]]
run promote
[[ $(cat "$trace") == $'wait a\npromote\nwait b' ]]
run rollback
[[ $(cat "$trace") == $'rollback\nwait a' ]]
for target in deploy promote rollback; do
  fail=target refuse "$target"
  fail=namespace refuse "$target"
  fail=parent refuse "$target"
  refuse "$target" WORKLOAD=another
done
fail=occupied refuse deploy
fail=child refuse deploy
fail=network refuse deploy
store=postgres fail=migration refuse deploy
fail=a refuse promote
fail=busy refuse promote
fail=busy refuse rollback
refuse deploy promote
