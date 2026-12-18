#!/usr/bin/env bash
# The operator owns the namespace boundary. Use exclusive access throughout.
set -euo pipefail
stop() { echo "$*" >&2; exit 1; }
case "${1:-}" in
  install) [[ $# == 1 ]] || exit 2 ;;
  verify) [[ $# == 1 || ( $# == 2 && $2 == --allow-missing ) ]] || exit 2 ;;
  inspect) [[ $# == 1 || ( $# == 2 && $2 == --before-pvc ) ]] || exit 2 ;;
  remove) [[ $# -le 2 ]] || exit 2 ;;
  *) stop 'Expected install, verify, inspect or remove.' ;;
esac
source scripts/cluster.sh
namespaces=(app-dev)
if [[ $storage == postgres ]]; then namespaces+=(data-dev); fi
records="${dev:?}/namespaces"
[[ ! -L $records ]] || stop 'Review the namespace records directory.'

if [[ $1 == install ]]; then
  # Check all names before any writes. Never take over a Terraform-managed namespace.
  existing=$(kdev get namespaces "${namespaces[@]}" --ignore-not-found -o name)
  [[ -z $existing ]] || stop "Review existing namespaces before installation: $existing"
  mkdir -p "$records"
  for ns in "${namespaces[@]}"; do
    overlay="deploy/kubernetes-baseline/namespaces/$ns"
    component=app.kubernetes.io/component
    uid=$(kdev create -k "$overlay" -l "$component=namespace" -o jsonpath='{.metadata.uid}')
    [[ $uid =~ ^[a-f0-9-]{36}$ ]] || stop "Check the namespace creation result for $ns."
    # A values-only release can change the Git revision without replacing the namespace.
    record=$(mktemp "$records/$ns.XXXXXXXX")
    printf '%s\n' "$uid" > "$record"
    mv -T "$record" "$records/$ns.uid"
    # The namespace controller creates default. Claim only the declared fields, without force.
    kdev -n "$ns" wait --for=create serviceaccount/default --timeout=60s
    kdev apply --server-side --field-manager=kdp-bootstrap -k "$overlay" -l "$component=default-account"
    kdev create -k "$overlay" -l "$component notin (namespace,default-account)"
    kdev -n "$ns" wait --for='jsonpath={.automountServiceAccountToken}=false' \
      serviceaccount/default serviceaccount/runtime --timeout=30s
  done
  check_baseline
  exit 0
fi

# Only retirement retries may skip an already removed namespace.
declare -A pending=()
for ns in "${namespaces[@]}"; do
  owner=$(kdev get "namespace/$ns" --ignore-not-found \
    -o 'jsonpath={.metadata.uid}{"/"}{.metadata.labels.app\.kubernetes\.io/managed-by}{.metadata.deletionTimestamp}')
  if [[ -z $owner ]]; then
    [[ $1 != verify || ${2:-} == --allow-missing ]] || stop "Expected $ns to exist."
    continue
  fi
  file="$records/$ns.uid"
  [[ -f $file && ! -L $file ]] || stop "Missing namespace creation record for $ns."
  uid=$(<"$file")
  [[ $uid =~ ^[a-f0-9-]{36}$ && $owner == "$uid/kdp-bootstrap" ]] || stop "Review $ns owner, UID and deletion status."
  pending[$ns]=$uid
done
if [[ $1 == verify ]]; then exit 0; fi

phase=workload
if [[ $1 == remove ]]; then
  phase=baseline
  # The retirement command may pass the project ID it already confirmed interactively.
  confirm=${2:-}
  if [[ $# == 1 ]]; then
    [[ -t 0 ]] || stop 'Use an interactive terminal to confirm namespace deletion.'
    read -r -p "Type the project ID to delete ${namespaces[*]} in $project: " confirm
  fi
  [[ $confirm == "${project:?}" ]] || stop 'Project confirmation failed.'
  python3 -m scripts.dev preflight platform --retired
elif [[ ${2:-} == --before-pvc ]]; then
  phase=storage
fi

# Match generated dependents to the exact controller UID in this namespace.
# The retirement helper also checks Argo CD tracking annotations before any deletes.
check_workload_item() {
  local service=$workload controller=none
  if [[ $ns == data-dev ]]; then service=postgres; fi
  if [[ $parent =~ ^[a-zA-Z0-9-]+$ && $controlled == true ]]; then
    controller=${objects[$parent]:-none}
  fi
  [[ $phase != baseline ]] || return 1
  case "$ns/$item" in
    app-dev/v1/Secret/application-db|data-dev/v1/Secret/application-db|data-dev/v1/Secret/postgres-server|\
    data-dev/v1/PersistentVolumeClaim/data-postgres-0)
      [[ $storage == postgres && $manager == kdp-bootstrap ]]; return ;;
  esac
  [[ $phase == workload ]] || return 1
  case "$ns/$item" in
    app-dev/apps/v1/Deployment/"$workload"|app-dev/v1/Service/"$workload"|\
    app-dev/autoscaling/v2/HorizontalPodAutoscaler/"$workload"|\
    app-dev/networking.k8s.io/v1/NetworkPolicy/client-to-http|\
    data-dev/networking.k8s.io/v1/NetworkPolicy/api-to-database|data-dev/networking.k8s.io/v1/NetworkPolicy/migrate-to-database)
      [[ $manager == argocd ]] ;;
    app-dev/v1/Pod/probe|app-dev/v1/ConfigMap/probe-client)
      [[ $workload == url-shortener && $manager == kdp-bootstrap ]] ;;
    data-dev/v1/Service/postgres|data-dev/apps/v1/StatefulSet/postgres|data-dev/batch/v1/Job/migrate)
      [[ $manager == kdp-bootstrap ]] ;;
    app-dev/apps/v1/ReplicaSet/"$workload"-*) [[ $controller == "apps/v1/Deployment/$workload" ]] ;;
    app-dev/v1/Pod/"$workload"-*) [[ $controller == apps/v1/ReplicaSet/"$workload"-* ]] ;;
    data-dev/v1/Pod/migrate-*) [[ $controller == batch/v1/Job/migrate ]] ;;
    data-dev/v1/Pod/postgres-0|data-dev/apps/v1/ControllerRevision/postgres-*)
      [[ $controller == apps/v1/StatefulSet/postgres ]] ;;
    */discovery.k8s.io/v1/EndpointSlice/"$service"-*) [[ $controller == "v1/Service/$service" ]] ;;
    */v1/Endpoints/"$service") [[ $endpoints == endpoint-controller && -n ${objects[service]:-} ]] ;;
    *) return 1 ;;
  esac
}

# Include custom resources. Only print metadata to this script, never Secret data.
kinds=$(kdev api-resources --namespaced --verbs=list,delete -o name | paste -sd, -)
for kind in secrets configmaps pods services deployments.apps persistentvolumeclaims; do
  [[ ,$kinds, == *,"$kind",* ]] || stop 'Incomplete API discovery.'
done
columns='A:.apiVersion,K:.kind,N:.metadata.name,U:.metadata.uid,M:.metadata.labels.app\.kubernetes\.io/managed-by'
columns+=',P:.metadata.ownerReferences[*].uid,C:.metadata.ownerReferences[*].controller,E:.metadata.labels.endpoints\.kubernetes\.io/managed-by'
declare -A objects
for ns in "${namespaces[@]}"; do
  [[ -n ${pending[$ns]:-} ]] || continue
  inventory=$(kdev -n "$ns" get "$kinds" -o "custom-columns=$columns" --no-headers)
  objects=()
  while read -r api kind name uid rest; do
    [[ -n $api ]] || continue
    [[ $uid =~ ^[a-zA-Z0-9-]+$ && -n $rest ]] || stop "Incomplete resource metadata in $ns."
    objects[$uid]="$api/$kind/$name"
    if [[ $api/$kind == v1/Service ]]; then objects[service]=$name; fi
  done <<< "$inventory"
  while read -r api kind name uid manager parent controlled endpoints extra; do
    [[ -n $api ]] || continue
    [[ -n $endpoints && -z $extra ]] || stop "Malformed inventory in $ns."
    item="$api/$kind/$name"
    case "$item" in
      v1/Event/*|events.k8s.io/v1/Event/*|v1/ConfigMap/kube-root-ca.crt) ;;
      v1/ServiceAccount/default|v1/ServiceAccount/runtime|v1/ResourceQuota/workload|\
      networking.k8s.io/v1/NetworkPolicy/default-deny-ingress|rbac.authorization.k8s.io/v1/Role/workload-observer)
        [[ $manager == kdp-bootstrap ]] || stop "Review $ns/$item ownership." ;;
      rbac.authorization.k8s.io/v1/Role/network-policy-reader|rbac.authorization.k8s.io/v1/Role/network-policy-reconciler|\
      rbac.authorization.k8s.io/v1/RoleBinding/network-policy-reader|rbac.authorization.k8s.io/v1/RoleBinding/network-policy-reconciler) ;;
      rbac.authorization.k8s.io/v1/Role/dashboard-events|rbac.authorization.k8s.io/v1/RoleBinding/dashboard-events)
        [[ $ns == data-dev ]] || stop "Review $ns/$item." ;;
      rbac.authorization.k8s.io/v1/Role/workload-reader|rbac.authorization.k8s.io/v1/Role/workload-reconciler|\
      rbac.authorization.k8s.io/v1/RoleBinding/workload-reader|rbac.authorization.k8s.io/v1/RoleBinding/workload-reconciler)
        [[ $ns == app-dev ]] || stop "Review $ns/$item." ;;
      *) check_workload_item || stop "Review unexpected resource $ns/$item before retirement." ;;
    esac
  done <<< "$inventory"
done
if [[ $1 == inspect ]]; then exit 0; fi

# The API checks the original UID atomically, even if the name was reused during review.
for ns in "${namespaces[@]}"; do
  [[ -n ${pending[$ns]:-} ]] || continue
  printf '{"apiVersion":"v1","kind":"DeleteOptions","preconditions":{"uid":"%s"}}' "${pending[$ns]}" |
    kdev delete --raw "/api/v1/namespaces/$ns" -f - >/dev/null
  kdev wait --for=delete "namespace/$ns" --timeout=3m
done
