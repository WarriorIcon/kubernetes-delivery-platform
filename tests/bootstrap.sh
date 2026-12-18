#!/usr/bin/env bash
# Real bootstrap control flow and JSON checks. Stub every cloud and Terraform call.
set -euo pipefail
if [[ $# == 0 ]]; then
  tmp=$(mktemp -d)
  trap 'rm -rf -- "$tmp"' EXIT
  for fault in ok reuse unattended checkout state backend plan credentials identity wrong-action wrong-address \
    cancelled changed billing occupied wrong-bucket migration object missing drift; do
    dir="$tmp/$fault"
    mkdir -p "$dir/infra/boot" "$dir/private/gcloud"
    if bash tests/bootstrap.sh "$fault" "$dir" >/dev/null 2>&1; then
      [[ $fault == ok || $fault == reuse ]] || { echo "Unexpected success: $fault"; exit 1; }
    else
      [[ $fault != ok && $fault != reuse ]] || { echo "Bootstrap failed: $fault"; exit 1; }
    fi
    case $fault in
      ok|reuse) grep -q '^verified' "$dir/trace"; cmp "$dir/infra/boot/terraform.tfstate" "$dir"/private/*.tfstate ;;
      unattended|checkout|state|backend|plan|credentials) [[ ! -e $dir/trace ]] ;;
      billing|occupied|wrong-bucket) grep -q '^applied' "$dir/trace"; [[ ! -e $dir/infra/boot/backend.gcs.tf ]] ;;
      migration|object|missing|drift) grep -q '^migrate' "$dir/trace"; ! grep -q '^verified' "$dir/trace" || exit 1 ;;
      *) [[ ! -e $dir/infra/boot/terraform.tfstate ]] ;;
    esac
  done
  exit 0
fi

source scripts/bootstrap.sh
fault=$1
cd "$2"
run=$PWD/infra boot=$PWD/infra/boot dev=$PWD/private
CLOUDSDK_CONFIG=$dev/gcloud
GOOGLE_APPLICATION_CREDENTIALS=$CLOUDSDK_CONFIG/application_default_credentials.json
source() { [[ $1 == scripts/session.sh ]]; }
require_terminal() { [[ $fault != unattended ]]; }
confirm() {
  [[ $fault != cancelled ]] || exit 1
  if [[ $fault == changed ]]; then echo modified >"$boot/bootstrap.tfplan"; fi
}
python3() {
  case "$*" in
    *check_environment*) [[ $fault != checkout ]] ;;
    '-m scripts.dev preflight') [[ $fault != identity && -s $GOOGLE_APPLICATION_CREDENTIALS ]] ;;
    *) command "${PYTHON:-python3}" "$@" | tr -d '\r' ;;
  esac
}
terraform() {
  [[ $1 == "-chdir=$boot" ]] || exit 1
  case "$2 $*" in
    init*'-migrate-state'*) echo migrate >>trace; [[ $fault != migration ]] ;;
    init*|validate*) ;;
    workspace*) echo default ;;
    plan*'-out='*) echo original >"$boot/bootstrap.tfplan" ;;
    plan*'-detailed-exitcode'*) [[ $fault != drift ]] || exit 2; echo verified >>trace ;;
    show*)
      printf '%s\n' "$expected" | command "${PYTHON:-python3}" -c 'import json, sys
items = [{"address": a.strip(), "change": {"actions": ["create"]}} for a in sys.stdin]
if sys.argv[1] == "wrong-action": items[1]["change"]["actions"] = ["delete"]
if sys.argv[1] == "wrong-address": items[1]["address"] = "unexpected"
print(json.dumps({"resource_changes": items}))' "$fault" ;;
    apply*) echo applied >>trace; echo synthetic >"$boot/terraform.tfstate" ;;
    state*) if [[ $fault == missing && -e $boot/backend.gcs.tf ]]; then echo partial; else echo "$expected"; fi ;;
    output*project_id) echo example-dev ;;
    output*state_bucket) echo tfstate-dev-0123456789abcdef01234567 ;;
    *) exit 1 ;;
  esac
}
gcloud() {
  case "$*" in
    'auth login '*) [[ $fault != reuse && -z ${GOOGLE_APPLICATION_CREDENTIALS:-} ]] || exit 1
      echo login >>trace; echo mock >"$CLOUDSDK_CONFIG/application_default_credentials.json" ;;
    'config set project example-dev') ;;
    'projects describe '*) echo 123 ;;
    'billing projects describe '*) if [[ $fault == billing ]]; then echo False; else echo True; fi ;;
    'storage buckets describe '*)
      number=123
      if [[ $fault == wrong-bucket ]]; then number=321; fi
      printf '{"projectNumber":%s,"versioning":{"enabled":true},"iamConfiguration":{"uniformBucketLevelAccess":{"enabled":true},"publicAccessPrevention":"enforced"}}' "$number" ;;
    'storage ls '*) if [[ $fault == occupied ]]; then echo object; fi ;;
    'storage objects describe '*) [[ $fault != object ]] || return 1; echo dev/bootstrap/default.tfstate ;;
    *) exit 1 ;;
  esac
}
touch "$boot/backend.tf.example"
case $fault in
  reuse) echo mock >"$GOOGLE_APPLICATION_CREDENTIALS" ;;
  credentials) touch "$CLOUDSDK_CONFIG/credentials.db" ;;
  state) touch "$boot/terraform.tfstate.backup" ;;
  backend) touch "$boot/backend.gcs.tf" ;;
  plan) touch "$boot/bootstrap.tfplan" ;;
esac
bootstrap
