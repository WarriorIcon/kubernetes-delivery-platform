#!/usr/bin/env bash
# Exercise the namespace lifecycle with a fake target and no cluster access.
set -euo pipefail
root=$PWD
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
mkdir scripts
cat >scripts/cluster.sh <<'EOF'
[[ ${fail:-} != target ]] || return 1
dev=$PWD project=example storage=${store:-stateless} workload=url-shortener
id=01234567-89ab-cdef-0123-456789abcdef
python3() { [[ $* == '-m scripts.dev preflight platform --retired' && ${fail:-} != retired ]]; }
check_baseline() { echo checked >>trace; }
kdev() {
  echo "$*" >>trace
  case "$*" in
    'get namespaces '*)
      if [[ ${fail:-} == exists ]]; then echo namespace/data-dev; fi ;;
    'create -k '*'=namespace -o jsonpath={.metadata.uid}') echo "$id" ;;
    'create -k '*'notin '*|'apply --server-side '*|'wait --for=delete '*) ;;
    '-n '*' wait --for=create serviceaccount/default '*) ;;
    '-n '*' wait --for=jsonpath={.automountServiceAccountToken}=false '*) [[ ${fail:-} != token ]] ;;
    'api-resources '*)
      [[ ${fail:-} != discovery ]] || return 1
      printf '%s\n' secrets configmaps serviceaccounts
      if [[ ${fail:-} != incomplete ]]; then printf '%s\n' pods services deployments.apps persistentvolumeclaims; fi ;;
    'get namespace/'*)
      [[ ${fail:-} != lookup ]] || return 1
      if [[ ${fail:-} == absent ]]; then return 0; fi
      if [[ ${fail:-} == partial && $2 == namespace/data-dev ]]; then return 0; fi
      if [[ ${fail:-} == uid ]]; then echo other/kdp-bootstrap
      elif [[ ${fail:-} == owner ]]; then echo "$id/terraform"
      elif [[ ${fail:-} == deleting ]]; then echo "$id/kdp-bootstrap2026-01-01T00:00:00Z"
      else echo "$id/kdp-bootstrap"; fi ;;
    '-n '*' get secrets,configmaps,serviceaccounts,pods,services,deployments.apps,persistentvolumeclaims -o custom-columns='*' --no-headers')
      [[ ${fail:-} != inventory ]] || return 1
      echo 'v1 ServiceAccount default default-uid kdp-bootstrap - - -'
      if [[ $2 == data-dev && ${fail:-} == foreign ]]; then echo 'v1 Secret unmanaged secret2 - - - -'; fi
      if [[ $2 == app-dev && ${fail:-} == orphan ]]; then echo 'v1 Pod url-shortener-old-001 pod - missing true -'; fi
      if [[ $2 == app-dev && ${fail:-} == custom ]]; then echo 'custom/v1 Deployment url-shortener custom-uid argocd - - -'; fi
      if [[ $2 == app-dev && ${fail:-} == imposter ]]; then echo 'apps/v1 Deployment url-shortener stolen user - - -'; fi
      if [[ ${phase_fixture:-} == live && $2 == app-dev ]]; then
        cat <<'ROWS'
v1 Pod url-shortener-hash-1234 web-pod - rs true -
apps/v1 ReplicaSet url-shortener-hash rs - api true -
apps/v1 Deployment url-shortener api argocd - - -
v1 Service url-shortener svc argocd - - -
v1 Endpoints url-shortener endpoints - - - endpoint-controller
discovery.k8s.io/v1 EndpointSlice url-shortener-a1 slice - svc true -
autoscaling/v2 HorizontalPodAutoscaler url-shortener hpa argocd - - -
v1 Pod probe probe-uid kdp-bootstrap - - -
v1 ConfigMap probe-client config-uid kdp-bootstrap - - -
ROWS
      elif [[ ${phase_fixture:-} == live && $2 == data-dev ]]; then
        cat <<'ROWS'
apps/v1 StatefulSet postgres sts kdp-bootstrap - - -
apps/v1 ControllerRevision postgres-xyz cr - sts true -
v1 Pod postgres-0 pod - sts true -
batch/v1 Job migrate job kdp-bootstrap - - -
v1 Pod migrate-a123 job-pod - job true -
ROWS
      fi
      if [[ -n ${phase_fixture:-} ]]; then
        echo 'v1 Secret application-db secret kdp-bootstrap - - -'
        if [[ $2 == data-dev ]]; then
          echo 'v1 Secret postgres-server key kdp-bootstrap - - -'
          echo 'v1 PersistentVolumeClaim data-postgres-0 pvc kdp-bootstrap - - -'
        fi
      fi ;;
    'delete --raw /api/v1/namespaces/'*' -f -')
      grep -Fq "\"uid\":\"$id\"" ;;
    *) echo "Unexpected arguments: $*" >&2; return 1 ;;
  esac
}
EOF
run() {
  : >trace
  bash "$root/scripts/namespaces.sh" "$@"
}
refuse() {
  if run "$@" 2>/dev/null || grep -Eq '^(create|apply|delete) ' trace; then
    echo "Unexpected namespace write: $* (${fail:-})" >&2
    exit 1
  fi
}
fail=target refuse install
store=postgres fail=exists refuse install
refuse verify
run install
grep -q '^checked' trace
if grep -q data-dev trace; then exit 1; fi
run verify
store=postgres refuse verify
if fail=token run install; then exit 1; fi
store=postgres run install
grep -q 'data-dev .*default-account' trace
store=postgres run verify
[[ $(grep -c '^get namespace/' trace) == 2 && $(wc -l <trace) == 2 ]]
store=postgres fail=partial refuse verify
store=postgres fail=partial run verify --allow-missing
for reason in target lookup uid owner deleting; do
  store=postgres fail=$reason refuse verify --allow-missing
done
store=postgres phase_fixture=live run inspect
if grep -Eq '^(create|apply|delete) ' trace; then exit 1; fi
store=postgres phase_fixture=live refuse inspect --before-pvc
store=postgres phase_fixture=storage run inspect --before-pvc
store=postgres phase_fixture=storage refuse remove example
store=postgres fail=partial run inspect
for reason in discovery incomplete inventory lookup owner uid foreign custom orphan imposter; do
  store=postgres fail=$reason phase_fixture=live refuse inspect
  store=postgres fail=$reason phase_fixture=storage refuse inspect --before-pvc
done
store=postgres refuse remove wrong
for reason in target retired uid owner inventory foreign; do
  store=postgres fail=$reason refuse remove example
done
store=postgres run remove example
[[ $(grep -c '^delete --raw ' trace) == 2 ]]
fail=absent run remove example
if grep -q '^delete ' trace; then exit 1; fi
