#!/usr/bin/env bash
# The operator owns the namespace boundary. Use exclusive access throughout.
set -euo pipefail
stop() { echo "$*" >&2; exit 1; }
case "${1:-}" in
  install|recover) [[ $# == 1 ]] || exit 2 ;;
  verify) [[ $# == 1 || ( $# == 2 && $2 == --allow-missing ) ]] || exit 2 ;;
  inspect) [[ $# == 1 || ( $# == 2 && $2 == --before-pvc ) ]] || exit 2 ;;
  remove) [[ $# -le 2 ]] || exit 2 ;;
  *) stop 'Expected install, recover, verify, inspect or remove.' ;;
esac
if [[ $1 == recover ]]; then
  source scripts/cluster.sh --describe
else
  source scripts/cluster.sh
fi
namespaces=(app-dev)
if [[ $storage == postgres ]]; then namespaces+=(data-dev); fi
records="${dev:?}/namespaces"
[[ ! -L $records ]] || stop 'Review the namespace records directory.'

# Bind each nonsecret receipt to the original cluster, selected release and
# namespace. Store no kubeconfig, Terraform state or personal login in a receipt.
if [[ $1 == install || $1 == recover ]]; then
  bucket=$(terraform -chdir="$boot" output -raw state_bucket)
  cluster_uid=$(kdev get namespace/kube-system -o jsonpath='{.metadata.uid}')
  [[ $bucket =~ ^tfstate-dev-[a-f0-9]{24}$ && $cluster_uid =~ ^[a-f0-9-]{36}$ ]] || stop 'Check receipt target.'
  receipts="gs://$bucket/dev/receipts/$cluster_uid"
  if [[ $1 == recover ]]; then
    digest=${fingerprint:?}
  else
    digest=$(sha256sum <"$dev/release.json")
  fi
  revision=$(git rev-parse HEAD)
  lock="${digest%% *} $revision $workload $storage ${extras:--}"
fi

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
    # Retain the UID locally first, even if the recovery upload fails.
    record=$(mktemp "$records/$ns.XXXXXXXX")
    printf '%s\n' "$uid" > "$record"
    mv -T "$record" "$records/$ns.uid"
    # Require a new object to preserve the first recorded creation.
    printf '%s %s\n' "$lock" "$uid" | gcloud storage cp --if-generation-match=0 - "$receipts/$ns"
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

# Recovery and retirement may encounter partially created or removed namespaces.
declare -A pending=()
for ns in "${namespaces[@]}"; do
  owner=$(kdev get "namespace/$ns" --ignore-not-found \
    -o 'jsonpath={.metadata.uid}{"/"}{.metadata.labels.app\.kubernetes\.io/managed-by}{.metadata.deletionTimestamp}')
  if [[ -z $owner ]]; then
    [[ $1 != verify || ${2:-} == --allow-missing ]] || stop "Expected $ns to exist."
    continue
  fi
  file="$records/$ns.uid"
  if [[ $1 == recover ]]; then
    receipt=$(gcloud storage cat "$receipts/$ns")
    uid=${owner%%/*}
    [[ $uid =~ ^[a-f0-9-]{36}$ && $owner == "$uid/kdp-bootstrap" && $receipt == "$lock $uid" ]] ||
      stop "Review the original commit, workload selection and UID receipt for $ns."
    if [[ ! -e $file && ! -L $file ]]; then
      pending[$ns]=$uid
      continue
    fi
  fi
  [[ -f $file && ! -L $file ]] || stop "Missing namespace creation record for $ns."
  uid=$(<"$file")
  [[ $uid =~ ^[a-f0-9-]{36}$ && $owner == "$uid/kdp-bootstrap" ]] || stop "Review $ns owner, UID and deletion status."
  pending[$ns]=$uid
done
if [[ $1 == verify ]]; then exit 0; fi
if [[ $1 == recover && $storage != postgres ]]; then
  other=$(kdev get namespace/data-dev --ignore-not-found -o name)
  [[ -z $other ]] || stop 'Unexpected data-dev namespace for this release.'
fi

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
IFS=',' read -ra additional <<< "${extras:-}"
check_workload_item() {
  local service controller=none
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
  local services=(postgres)
  if [[ $ns == app-dev ]]; then services=("$workload" "${additional[@]}"); fi
  for service in "${services[@]}"; do
    case "$ns/$item" in
      app-dev/apps/v1/Deployment/"$service"|app-dev/v1/Service/"$service"|\
      app-dev/autoscaling/v2/HorizontalPodAutoscaler/"$service")
        [[ $manager == argocd ]]; return ;;
      app-dev/apps/v1/ReplicaSet/"$service"-*)
        if [[ $controller == "apps/v1/Deployment/$service" ]]; then return 0; fi ;;
      app-dev/v1/Pod/"$service"-*)
        if [[ $controller == apps/v1/ReplicaSet/"$service"-* ]]; then return 0; fi ;;
      */discovery.k8s.io/v1/EndpointSlice/"$service"-*)
        if [[ $controller == "v1/Service/$service" ]]; then return 0; fi ;;
      */v1/Endpoints/"$service")
        [[ $endpoints == endpoint-controller && -n ${objects[service/$service]:-} ]]; return ;;
    esac
  done
  for service in "${additional[@]}"; do
    if [[ $ns/$item == "app-dev/networking.k8s.io/v1/NetworkPolicy/$service-client-to-http" ]]; then
      [[ $manager == argocd ]]; return
    fi
  done
  case "$ns/$item" in
    app-dev/networking.k8s.io/v1/NetworkPolicy/client-to-http|\
    data-dev/networking.k8s.io/v1/NetworkPolicy/api-to-database|data-dev/networking.k8s.io/v1/NetworkPolicy/migrate-to-database)
      [[ $manager == argocd ]] ;;
    app-dev/v1/Pod/probe|app-dev/v1/ConfigMap/probe-client)
      [[ $workload == url-shortener && $manager == kdp-bootstrap ]] ;;
    data-dev/v1/Service/postgres|data-dev/apps/v1/StatefulSet/postgres|data-dev/batch/v1/Job/migrate)
      [[ $manager == kdp-bootstrap ]] ;;
    data-dev/v1/Pod/migrate-*) [[ $controller == batch/v1/Job/migrate ]] ;;
    data-dev/v1/Pod/postgres-0|data-dev/apps/v1/ControllerRevision/postgres-*)
      [[ $controller == apps/v1/StatefulSet/postgres ]] ;;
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
    if [[ $api/$kind == v1/Service ]]; then objects[service/$name]=$name; fi
  done <<< "$inventory"
  while read -r api kind name uid manager parent controlled endpoints extra; do
    [[ -n $api ]] || continue
    [[ -n $endpoints && -z $extra ]] || stop "Malformed inventory in $ns."
    item="$api/$kind/$name"
    case "$item" in
      v1/Event/*|events.k8s.io/v1/Event/*|v1/ConfigMap/kube-root-ca.crt) ;;
      # The namespace controller creates default before bootstrap can label it.
      v1/ServiceAccount/default)
        [[ $manager == kdp-bootstrap || $manager == '<none>' ]] || stop "Review $ns/$item ownership." ;;
      v1/ServiceAccount/runtime|v1/ResourceQuota/workload|\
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
if [[ $1 == recover ]]; then
  # Only commit the candidate after every live owner, receipt and inventory matches.
  restore=--restore
  if (( ${#pending[@]} == 0 )) && [[ ! -e $records ]]; then
    controller=$(kdev get namespace/argocd --ignore-not-found -o name)
    if [[ -z $controller ]]; then restore=--restore-bare; fi
  fi
  python3 scripts/release.py "$restore" "$fingerprint"
  for ns in "${!pending[@]}"; do
    file="$records/$ns.uid"
    if [[ ! -e $file ]]; then
      mkdir -p "$records"
      (set -C; printf '%s\n' "${pending[$ns]}" >"$file")
    fi
  done
  exit 0
fi

# The API checks the original UID atomically, even if the name was reused during review.
for ns in "${namespaces[@]}"; do
  [[ -n ${pending[$ns]:-} ]] || continue
  printf '{"apiVersion":"v1","kind":"DeleteOptions","preconditions":{"uid":"%s"}}' "${pending[$ns]}" |
    kdev delete --raw "/api/v1/namespaces/$ns" -f - >/dev/null
  kdev wait --for=delete "namespace/$ns" --timeout=3m
done
