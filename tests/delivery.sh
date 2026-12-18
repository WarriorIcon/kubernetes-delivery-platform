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
unset fail store conflict
cat >scripts/cluster.sh <<'EOF'
[[ ${fail:-} != target ]] || return 1
workload=orders storage=${store:-stateless} app=applications.argoproj.io/orders argo=. extras=$EXTRA_APPS
wait_network() { [[ ${fail:-} != network ]]; }
wait_release() {
  echo "wait $1" >>"$trace"
  [[ $(<desired) == "$1" ]] || return 1
  if [[ ${fail:-} == "$1" ]]; then echo degraded >healthy; return 1; fi
  echo "$1" >healthy
}
patch_root() {
  echo "$3" >>"$trace"
  [[ $(<desired) == "$1" ]] || return 1
  echo "$2" >desired
}
python3() { [[ $* == 'scripts/database.py verify' && ${fail:-} != migration ]]; }
kdev() {
  local name=${4#*/}
  case "$*" in
    "-n app-dev get deployment/$name service/$name hpa/$name --ignore-not-found -o name")
      if [[ ${fail:-} == occupied && $name == "${conflict:-orders}" ]]; then echo "service/$name"; fi ;;
    '-n argocd get applications.argoproj.io/orders -o jsonpath={.operation}')
      if [[ ${fail:-} == busy ]]; then echo sync; fi ;;
    "-n argocd get applications.argoproj.io/$name --ignore-not-found -o name")
      if [[ ${fail:-} == child && $name == "${conflict:-orders}" ]]; then echo existing; fi ;;
    '-n argocd get applicationsets.argoproj.io/dev-image --ignore-not-found -o name')
      if [[ ${fail:-} == generator ]]; then echo existing; fi ;;
    '-n argocd get applications.argoproj.io/kdp-root -o jsonpath={.operation}')
      if [[ ${fail:-} == parent ]]; then echo sync; fi ;;
    '-n argocd patch applications.argoproj.io/kdp-root --type=json --patch-file ./deploy.yaml') patch_root network a create ;;
    '-n argocd patch applications.argoproj.io/kdp-root --type=json --patch-file ./promote.yaml') patch_root a b promote ;;
    '-n argocd patch applications.argoproj.io/kdp-root --type=json --patch-file ./rollback.yaml') patch_root b a rollback ;;
    *) echo "Unexpected kubectl arguments: $*" >&2; return 1 ;;
  esac
}
EOF

recipe() { make -s -f "$root/Makefile" WORKLOAD=orders EXTRA_APPS="$extras" "$@"; }
run() {
  : >"$trace"
  case $1 in
    deploy) echo network >desired ;;
    promote) echo a >desired ;;
    rollback) echo b >desired ;;
  esac
  recipe "$@"
}
refuse() {
  if run "$@" 2>/dev/null || grep -Eq '^(create|promote|rollback)$' "$trace"; then
    echo "Unexpected live operation: $* (${fail:-})" >&2
    exit 1
  fi
}

# Keep the same simulated parent across commands. B reached the cluster but
# never became healthy, so rollback must accept the failed state and verify A.
extras=catalog,inventory
run deploy
if fail=b recipe promote 2>/dev/null; then echo 'An unhealthy release passed.' >&2; exit 1; fi
[[ $(<desired) == b && $(<healthy) == degraded ]]
recipe rollback
[[ $(<desired) == a && $(<healthy) == a ]]
[[ $(<"$trace") == $'create\nwait a\nwait a\npromote\nwait b\nrollback\nwait a' ]]

for service in orders catalog inventory; do
  conflict=$service fail=occupied refuse deploy
  conflict=$service fail=child refuse deploy
done
extras=
# Fixed-image releases do not depend on the ApplicationSet API.
fail=generator run deploy
touch child-dev-image.yaml
fail=generator refuse deploy
run deploy
rm child-dev-image.yaml

store=postgres run deploy
[[ $(<"$trace") == $'create\nwait a' ]]
run promote
[[ $(<"$trace") == $'wait a\npromote\nwait b' ]]
recipe rollback
[[ $(<healthy) == a && $(<desired) == a ]]
for target in deploy promote rollback; do
  fail=target refuse "$target"
  fail=namespace refuse "$target"
  fail=parent refuse "$target"
  refuse "$target" WORKLOAD=another
done
fail=network refuse deploy
store=postgres fail=migration refuse deploy
fail=a refuse promote
fail=busy refuse promote
fail=busy refuse rollback
refuse deploy promote
