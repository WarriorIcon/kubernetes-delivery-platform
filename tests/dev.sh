#!/usr/bin/env bash
# The control flow uses stubbed clients and real plan files in a disposable directory.
set -euo pipefail
if [[ $# -eq 0 ]]; then
  unset WORKLOAD LAYER probe_uid config_uid storage expected sep active
  fixture=$(mktemp -d)
  trap 'rm -rf -- "$fixture"' EXIT
  fixture=$(realpath "$fixture")
  export fixture
  mkdir -p "$fixture/live/dev/"{foundation,cluster} "$fixture/active/namespaces"
  printf 'previously reviewed\n' >"$fixture/live/dev/foundation/foundation.tfplan"
  printf 'previously reviewed\n' >"$fixture/live/dev/cluster/cluster.tfplan"
  run() { bash tests/dev.sh "$@" 3>&1 >/dev/null; }
  expect() {
    local target=$1 result
    shift
    result=$(run "$@")
    [[ $result == "$target" ]] || { echo "Unexpected actions: $result" >&2; exit 1; }
  }
  refuse() {
    local result
    if result=$(run "$@" 2>/dev/null); then echo "Unexpected success: $*" >&2; exit 1; fi
    [[ $result == "${expected:-}" ]] || { echo "Unexpected actions: $result" >&2; exit 1; }
  }
  expect 'plan cluster' plan
  LAYER=foundation expect 'show foundation apply foundation' apply
  expect 'plan foundation apply foundation plan cluster apply cluster connect install migrate deploy' up
  storage=stateless expect 'plan foundation apply foundation plan cluster apply cluster connect install deploy' up
  expect 'retire remove destroy apply cluster' down
  probe_uid=p config_uid=c expect 'probe retire remove destroy apply cluster' down probe
  expect '' status
  expect '' status absent
  expect '' down absent
  expect 'destroy apply cluster' down interrupted
  refuse down incomplete
  refuse down unexpected
  expected=destroy refuse down unsafe-plan
  LAYER=bootstrap refuse plan
  WORKLOAD=wrong refuse up
  WORKLOAD=wrong refuse down
  for mode in apply up down; do refuse "$mode" unattended; done
  refuse apply invalid
  refuse up active
  expected='show cluster' refuse apply changed
  expected='show cluster' refuse apply changed-on-show
  expected='plan foundation' refuse up changed
  expected='retire remove destroy' refuse down changed
  expected='plan foundation' refuse up cancel
  expected='plan foundation apply foundation plan cluster apply cluster connect install' refuse up migration
  refuse down probe
  probe_uid=p config_uid=wrong refuse down probe
  refuse down replaced
  refuse down wrong-project
  refuse down cancelled-retirement
  for fault in disk extra-disk inventory pv; do expected=retire refuse down "$fault"; done
  expected='retire remove destroy' refuse down invalid
  expected='retire remove destroy apply cluster' refuse down state

  # Exercise the actual archive code, including its guard against a surviving cluster.
  source scripts/dev.sh
  project=demo storage=postgres dev=$fixture/profile
  argo=$dev/argo-install
  mkdir -p "$argo" "$dev/namespaces" "$dev/database/demo/identity" "$dev/gcloud"
  touch "$dev/release.json" "$argo/root.yaml" "$dev/namespaces/app-dev.uid" "$dev/database/demo/identity/marker"
  gcloud() {
    if [[ $* == 'compute networks list --project=demo --filter=name=kdp-dev-vpc --format=value(name)' ]]; then
      if [[ ${active:-} == network ]]; then echo kdp-dev-vpc; fi
      return 0
    fi
    [[ $* == 'container clusters list --project=demo --filter=name=kdp-dev --format=value(name)' ]] || return 1
    case ${active:-} in yes) echo kdp-dev ;; error) return 1 ;; esac
  }
  if (active=yes; archive_release) 2>/dev/null; then exit 1; fi
  if (active=network; archive_release) 2>/dev/null; then exit 1; fi
  if (active=error; archive_release) 2>/dev/null; then exit 1; fi
  [[ -f $dev/release.json && -f $argo/root.yaml && -d $dev/namespaces ]]
  archive_release >/dev/null
  retired=("$dev"/retired.*)
  [[ ${#retired[@]} == 1 && -f ${retired[0]}/release.json && -f ${retired[0]}/argo-install/root.yaml ]]
  [[ -f ${retired[0]}/namespaces/app-dev.uid && -f ${retired[0]}/identity/marker && -d $dev/gcloud ]]
  [[ ! -e $dev/release.json && ! -e $argo && ! -e $dev/namespaces && ! -e $dev/database/demo/identity ]]
  exit
fi

checksum=$(type -P sha256sum)
PATH=/nonexistent
source scripts/dev.sh
archive_release() { :; }
tracked_status() { :; }
sha256sum() { "$checksum" "$@"; }
fault=${2:-none}
WORKLOAD=${WORKLOAD:-orders}
action_log() { printf '%s%s' "${sep:-}" "$*" >&3; sep=' '; }
source() {
  case $1 in
    scripts/session.sh) boot=boot run=${fixture:?} cluster=$fixture/live/dev/cluster dev=$fixture/$fault ;;
    scripts/cluster.sh) [[ $fault != absent && $fault != interrupted && $fault != unsafe-plan ]]; project=demo workload=orders storage=postgres ;;
    *) exit 1 ;;
  esac
}
require_terminal() { [[ $fault != unattended ]]; }
confirm() {
  [[ $fault != cancel && !( $fault == migration && $1 == Initialize* ) ]]
  if [[ $fault == changed ]]; then printf 'unreviewed\n' >>"$root/$file"; fi
}
python3() {
  case "$*" in
    'scripts/release.py --check') echo "orders ${storage:-postgres}" ;;
    'scripts/retire.py') [[ $fault != cancelled-retirement ]]; action_log retire ;;
    'scripts/database.py bootstrap') action_log migrate ;;
    '-m scripts.dev preflight cluster --network-only') [[ $fault != incomplete ]] ;;
    '-m scripts.dev preflight cluster --plan retire.tfplan --network-only') [[ $fault != unsafe-plan ]] ;;
    '-m scripts.dev preflight '*--plan*) [[ $fault != invalid ]] ;;
    '-m scripts.dev '*) ;;
    *) exit 1 ;;
  esac
}
terraform() {
  case "$2" in
    plan)
      local output=${!#}
      printf 'fresh plan\n' >"${1#-chdir=}/${output#-out=}"
      if [[ $3 == -destroy ]]; then action_log destroy; else action_log plan "${1##*/}"; fi ;;
    apply|show)
      if [[ $2 == apply ]]; then applied=yes; fi
      action_log "$2" "${1##*/}"
      if [[ $2 == show && $fault == changed-on-show ]]; then printf 'replacement\n' >"$root/$file"; fi ;;
    output) echo demo ;;
    state)
      if [[ $fault == state || ( ${applied:-} != yes && ( $fault == interrupted || $fault == unsafe-plan ) ) ]]; then
        echo leftover
      fi ;;
    *) exit 1 ;;
  esac
}
gcloud() {
  case "$*" in
    'container clusters get-credentials '*) action_log connect ;;
    'container clusters list '*)
      case $fault in absent|interrupted|incomplete|unsafe-plan) ;; *) echo kdp-dev ;; esac ;;
    'compute disks list '*--format*)
      case $fault in
        disk) echo managed-db ;;
        extra-disk) echo pvc-123 ;;
        inventory) return 1 ;;
      esac ;;
    'compute '*' list '*) ;;
    *) exit 1 ;;
  esac
}
kdev() {
  case "$*" in
    *'get pod/probe '*) if [[ $fault == probe ]]; then echo p; fi ;;
    *'get configmap/probe-client '*) if [[ $fault == probe ]]; then echo c; fi ;;
    *'delete pod/probe configmap/probe-client') action_log probe ;;
    *'get pvc/data-postgres-0 '*) echo volume ;;
    'get pv/volume '*)
      if [[ $fault == wrong-project ]]; then echo projects/other/zones/z/disks/managed-db
      else echo projects/demo/zones/z/disks/managed-db; fi ;;
    'get pv -o name') if [[ $fault == pv ]]; then echo volume; fi ;;
    'get crd/applications.argoproj.io '*) echo crd ;;
    *get*) ;;
    *) exit 1 ;;
  esac
}
make() {
  if [[ $1 == release-ready ]]; then return 0; fi
  [[ $2 == WORKLOAD=orders ]]
  case $1 in
    argo-install) action_log install ;;
    deploy) action_log deploy ;;
    *) exit 1 ;;
  esac
}
bash() {
  if [[ $* == 'scripts/namespaces.sh inspect' ]]; then [[ $fault != replaced && $fault != unexpected ]]; return; fi
  [[ $* == 'scripts/namespaces.sh remove demo' ]]; action_log remove
}
main "$1"
