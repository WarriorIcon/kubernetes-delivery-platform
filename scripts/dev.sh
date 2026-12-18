#!/usr/bin/env bash
# Run from the checkout root. Keep Terraform plans visible and approve each apply separately.
set -euo pipefail

stop() { echo "$*" >&2; exit 1; }
require_terminal() { [[ -t 0 ]] || stop 'Use an interactive terminal to review and approve changes.'; }

confirm() {
  local reply
  read -r -p "$1 [type yes] " reply
  [[ $reply == yes ]] || stop 'Cancelled.'
}

plan() {
  python3 -m scripts.dev init "$1"
  terraform -chdir="$run/live/dev/$1" plan -input=false -out="$1.tfplan"
}

apply_plan() {
  local root="$run/live/dev/$1" file="${2:-$1.tfplan}" reviewed current
  reviewed=$(sha256sum -- "$root/$file")
  if [[ ${3:-} == show ]]; then terraform -chdir="$root" show "$file"; fi
  confirm "Apply $1/$file?"
  local -a flags=()
  if [[ ${3:-} == network-only ]]; then flags+=(--network-only); fi
  python3 -m scripts.dev preflight "$1" --plan "$file" "${flags[@]}"
  current=$(sha256sum -- "$root/$file")
  [[ $current == "$reviewed" ]] || stop 'The saved plan changed during review. Plan again.'
  terraform -chdir="$root" apply -input=false "$file"
}

check_workload() {
  [[ $workload == "${WORKLOAD:-http-service}" ]] || stop 'WORKLOAD differs from the prepared release.'
}

provision() {
  local selected layer
  # A release lock can be prepared in advance. Namespace receipts indicate an installation.
  [[ ! -e $dev/namespaces && ! -L $dev/namespaces ]] ||
    stop 'An installation is already recorded. Use make dev-status and review it before rebuilding.'
  make release-ready WORKLOAD="${WORKLOAD:-http-service}"
  selected=$(python3 scripts/release.py --check)
  read -r workload storage extras <<< "$selected"
  check_workload
  for layer in foundation cluster; do
    plan "$layer"
    apply_plan "$layer"
  done
  python3 -m scripts.dev preflight cluster
  project=$(terraform -chdir="$boot" output -raw project_id)
  location=$(terraform -chdir="$cluster" output -raw location)
  gcloud container clusters get-credentials kdp-dev --dns-endpoint --project="${project:?}" --location="${location:?}"
  make argo-install WORKLOAD="$workload"
  if [[ $storage == postgres ]]; then
    confirm "Initialize PostgreSQL and run the approved migration in $project?"
    python3 scripts/database.py bootstrap
  fi
  make deploy WORKLOAD="$workload"
}

cloud_inventory() {
  local resource
  echo "Google Cloud project $project"
  gcloud container clusters list --project="$project"
  for resource in instances disks addresses forwarding-rules routers networks; do
    gcloud compute "$resource" list --project="$project"
  done
}

workload_inventory() {
  local crd
  crd=$(kdev get crd/applications.argoproj.io --ignore-not-found -o name)
  if [[ -n $crd ]]; then kdev -n argocd get applications.argoproj.io; fi
  kdev -n app-dev get deployments,services,hpa,pods
  if [[ $storage == postgres ]]; then kdev -n data-dev get sts,job,pvc; fi
  kdev get pv
}

remove_probe() {
  local pod config
  pod=$(kdev -n app-dev get pod/probe --ignore-not-found -o jsonpath='{.metadata.uid}')
  config=$(kdev -n app-dev get configmap/probe-client --ignore-not-found -o jsonpath='{.metadata.uid}')
  [[ -n $pod || -n $config ]] || return 0
  [[ -n $pod && -n $config && $pod == "${probe_uid:-}" && $config == "${config_uid:-}" ]] ||
    stop 'Supply the original probe_uid and config_uid or inspect and remove the probe first.'
  kdev -n app-dev delete pod/probe configmap/probe-client
}

retire_workload() {
  local pv handle disk disks name remaining
  source scripts/cluster.sh
  [[ -z ${WORKLOAD:-} ]] || check_workload
  python3 -m scripts.dev preflight platform --dedicated
  bash scripts/namespaces.sh inspect
  workload_inventory
  remove_probe
  disk=''
  if [[ $storage == postgres ]]; then
    pv=$(kdev -n data-dev get pvc/data-postgres-0 --ignore-not-found -o jsonpath='{.spec.volumeName}')
    if [[ -n $pv ]]; then
      handle=$(kdev get "pv/$pv" -o jsonpath='{.spec.csi.volumeHandle}')
      [[ $handle == projects/"$project"/*/disks/?* ]] || stop 'Inspect the backing disk and project before retirement.'
      disk=${handle##*/}
    fi
  fi
  # The retirement command requires the operator to type the project ID.
  python3 scripts/retire.py
  remaining=$(kdev get pv -o name)
  [[ -z $remaining ]] || stop 'Persistent volumes remain. Review them before removing namespaces.'
  # A retry can arrive after the claim is gone. Check standard CSI disk names too.
  disks=$(gcloud compute disks list --project="$project" --format='value(name)')
  while read -r name; do
    [[ -z $name || ( $name != "$disk" && $name != pvc-* ) ]] || stop "Disk $name remains. Retry after deletion."
  done <<< "$disks"
  bash scripts/namespaces.sh remove "$project"
}

retire() {
  local clusters selected remaining mode=full
  python3 -m scripts.dev preflight cluster
  project=$(terraform -chdir="$boot" output -raw project_id)
  clusters=$(gcloud container clusters list --project="${project:?}" --format='value(name)')
  if [[ -n $clusters ]]; then
    retire_workload
  else
    # An interrupted destroy may have removed the API server before its VPC.
    echo "Checking for remaining network resources in $project."
    python3 -m scripts.dev preflight cluster --network-only
    selected=$(python3 scripts/release.py --check)
    read -r workload storage extras <<< "$selected"
    [[ -z ${WORKLOAD:-} ]] || check_workload
    mode=network-only
  fi
  remaining=$(terraform -chdir="$cluster" state list)
  if [[ $mode == full || -n $remaining ]]; then
    python3 -m scripts.dev preflight cluster
    terraform -chdir="$cluster" plan -destroy -input=false -out=retire.tfplan
    apply_plan cluster retire.tfplan "$mode"
  fi
  remaining=$(terraform -chdir="$cluster" state list)
  [[ -z $remaining ]] || stop 'Cluster state still contains resources.'
  cloud_inventory
  archive_release
}

# Preserve the retired manifests and credentials without pinning the next build to this commit.
archive_release() {
  local retained item archive
  local -a private_files=()
  if [[ -f $dev/bare.json ]]; then private_files+=("$dev/bare.json"); fi
  if [[ -f $dev/recovery.json ]]; then private_files+=("$dev/recovery.json"); fi
  if [[ -e $dev/release.json ]]; then private_files+=("$dev/release.json" "$argo"); fi
  (( ${#private_files[@]} )) || stop 'Missing both release and recovery records.'
  retained=$(gcloud container clusters list --project="$project" --filter='name=kdp-dev' --format='value(name)') ||
    stop 'Cluster inventory unavailable. Keep the current release lock.'
  [[ -z $retained ]] || stop 'Cluster still present. Keep the current release lock.'
  retained=$(gcloud compute networks list --project="$project" --filter='name=kdp-dev-vpc' --format='value(name)')
  [[ -z $retained ]] || stop 'VPC still present. Keep the current release lock and check cluster state.'
  if [[ -d $dev/namespaces ]]; then private_files+=("$dev/namespaces"); fi
  if [[ $storage == postgres && -d $dev/database/$project/identity ]]; then
    private_files+=("$dev/database/$project/identity")
  fi
  for item in "${private_files[@]}"; do
    [[ -e $item && $(realpath -e "$item") == "$item" ]] || stop 'Check the private release paths.'
  done
  archive=$(mktemp -d "$dev/retired.XXXXXXXX")
  mv -- "${private_files[@]}" "$archive/"
  echo "Retired release archived privately in $archive"
}

main() {
  [[ $# == 1 ]] || stop 'Choose plan, apply, up, down or status.'
  local action=$1 layer=${LAYER:-cluster} clusters
  case $action in apply|up|down) require_terminal ;; esac
  source scripts/session.sh
  case $action in
    plan|apply)
      [[ $layer == foundation || $layer == cluster ]] || stop 'LAYER must be foundation or cluster.'
      if [[ $action == plan ]]; then
        plan "$layer"
      else
        # Display the saved plan again when approval happens in a separate session.
        python3 -m scripts.dev preflight "$layer" --plan "$layer.tfplan"
        apply_plan "$layer" "$layer.tfplan" show
      fi ;;
    up) provision ;;
    down) retire ;;
    status)
      python3 -m scripts.dev preflight
      project=$(terraform -chdir="$boot" output -raw project_id)
      cloud_inventory
      clusters=$(gcloud container clusters list --project="$project" --filter='name=kdp-dev' --format='value(name)')
      if [[ -n $clusters ]]; then
        source scripts/cluster.sh
        workload_inventory
        tracked_status
      fi ;;
    *) stop 'Choose plan, apply, up, down or status.' ;;
  esac
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
