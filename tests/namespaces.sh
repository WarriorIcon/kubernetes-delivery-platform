#!/usr/bin/env bash
# Exercise the namespace lifecycle with a fake target and no cluster access.
set -euo pipefail
root=$PWD
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
mkdir scripts remote
echo release >release.json
cat >scripts/cluster.sh <<'EOF'
[[ ${fail:-} != target ]] || return 1
fingerprint=$(sha256sum <release.json)
fingerprint=${fingerprint%% *}
dev=$PWD project=example storage=${store:-stateless} workload=url-shortener boot=boot extras=${apps:-}
git() { [[ $* == 'rev-parse HEAD' ]] && printf '%040d' 1; }
terraform() { [[ $* == '-chdir=boot output -raw state_bucket' ]] && echo tfstate-dev-0123456789abcdef01234567; }
gcloud() {
  case "$*" in
    "storage cp --if-generation-match=0 - gs://tfstate-dev-0123456789abcdef01234567/dev/receipts/$id/"*)
      [[ ${fail:-} != receipt ]] && cat >"remote/${5##*/}" ;;
    "storage cat gs://tfstate-dev-0123456789abcdef01234567/dev/receipts/$id/"*)
      [[ ${fail:-} != receipt ]] && cat "remote/${3##*/}" ;;
    *) echo "Unexpected storage arguments: $*" >&2; return 1 ;;
  esac
}
id=01234567-89ab-cdef-0123-456789abcdef
python3() {
  if [[ $* == "scripts/release.py --restore-bare $fingerprint" ]]; then echo "$storage" >bare.json; return; fi
  if [[ $* == "scripts/release.py --restore $fingerprint" ]]; then echo "$fingerprint" >recovery.json; return; fi
  [[ $* == '-m scripts.dev preflight platform --retired' && ${fail:-} != retired ]]; }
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
    'get namespace/kube-system -o jsonpath={.metadata.uid}') echo "$id" ;;
    'get namespace/'*)
      [[ ${fail:-} != lookup ]] || return 1
      if [[ ${fail:-} == absent ]]; then return 0; fi
      if [[ ${fail:-} == partial && $2 == namespace/data-dev ]]; then return 0; fi
      if [[ ${fail:-} == uid ]]; then echo bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb/kdp-bootstrap
      elif [[ ${fail:-} == owner ]]; then echo "$id/terraform"
      elif [[ ${fail:-} == deleting ]]; then echo "$id/kdp-bootstrap2026-01-01T00:00:00Z"
      else echo "$id/kdp-bootstrap"; fi ;;
    '-n '*' get secrets,configmaps,serviceaccounts,pods,services,deployments.apps,persistentvolumeclaims -o custom-columns='*' --no-headers')
      [[ ${fail:-} != inventory ]] || return 1
      if [[ ${fail:-} == early ]]; then
        echo 'v1 ServiceAccount default default-uid <none> - - -'
      else
        echo 'v1 ServiceAccount default default-uid kdp-bootstrap - - -'
      fi
      if [[ ${phase_fixture:-} == multi && $2 == app-dev ]]; then
        cat <<'ROWS'
apps/v1 Deployment orders orders-uid argocd - - -
apps/v1 ReplicaSet orders-hash rs - orders-uid true -
v1 Pod orders-hash-1234 pod - rs true -
v1 Service orders svc argocd - - -
v1 Service url-shortener svc-short argocd - - -
v1 Endpoints orders ep - - - endpoint-controller
discovery.k8s.io/v1 EndpointSlice orders-abc eps - svc true -
autoscaling/v2 HorizontalPodAutoscaler orders hpa argocd - - -
networking.k8s.io/v1 NetworkPolicy orders-client-to-http net argocd - - -
ROWS
      fi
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
if fail=receipt run install; then exit 1; fi
[[ -s namespaces/app-dev.uid && ! -e remote/app-dev ]]
fail=early run inspect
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

# A fresh operator gets no UID files or original credentials. An interruption
# before namespace creation needs no receipts. Unknown identities never qualify.
mv namespaces original
fail=absent run recover
[[ ! -e namespaces && ! -e recovery.json && $(<bare.json) == stateless ]]
store=postgres fail=absent run recover
[[ ! -e namespaces && ! -e recovery.json && $(<bare.json) == postgres ]]
mv remote/data-dev missing
store=postgres refuse recover
[[ ! -e namespaces ]]
mv missing remote/data-dev
for reason in lookup owner uid deleting foreign receipt custom; do
  store=postgres fail=$reason refuse recover
  [[ ! -e namespaces ]]
done
echo another-release >release.json
store=postgres refuse recover
echo release >release.json
store=postgres apps=unexpected refuse recover
[[ ! -e namespaces && ! -e recovery.json ]]
store=postgres fail=early run recover
[[ -f recovery.json ]]
cmp namespaces/app-dev.uid original/app-dev.uid
cmp namespaces/data-dev.uid original/data-dev.uid
store=postgres fail=early run remove example
store=postgres phase_fixture=multi refuse inspect
store=postgres apps=orders,inventory phase_fixture=multi run inspect
store=postgres apps=orders,inventory phase_fixture=multi refuse remove example
echo wrong >namespaces/data-dev.uid
store=postgres refuse recover
grep -q '^wrong$' namespaces/data-dev.uid
