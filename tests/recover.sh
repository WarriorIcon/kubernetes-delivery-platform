#!/usr/bin/env bash
# Replay an operator handoff without touching credentials, a registry or a cluster.
set -euo pipefail
if [[ $# == 0 ]]; then
  tmp=$(mktemp -d)
  trap 'rm -rf -- "$tmp"' EXIT
  for fault in ok existing local identity wrong-bucket missing-state wrong-input wrong-output mismatch receipt; do
    dir="$tmp/$fault"
    mkdir -p "$dir/boot"
    if bash tests/recover.sh "$fault" "$dir" >/dev/null 2>&1; then
      [[ $fault == ok || $fault == existing ]] || { echo "Unexpected recovery: $fault"; exit 1; }
      grep -q '^verified$' "$dir/trace"
    else
      [[ $fault != ok && $fault != existing ]] || { echo "Recovery failed: $fault"; exit 1; }
      [[ ! -e $dir/trace ]] || ! grep -q '^verified$' "$dir/trace" || exit 1
    fi
    case $fault in
      local|identity|wrong-bucket|missing-state) [[ ! -f $dir/boot/backend.gcs.tf ]] ;;
      wrong-input|wrong-output) [[ ! -e $dir/trace ]] ;;
      mismatch) [[ $(cat "$dir/trace") == credentials ]] ;;
      receipt) [[ $(tail -1 "$dir/trace") == credentials ]] ;;
    esac
  done
  exit 0
fi

source scripts/recover.sh
fault=$1
cd "$2"
boot=$PWD/boot foundation=$PWD/foundation cluster=$PWD/cluster
source() { [[ $1 == scripts/session.sh ]]; }
require_terminal() { :; }
check_profile() { :; }
private_login() { [[ $fault != identity ]]; }
# SHA-256 of the mock project number 123, matching the bootstrap naming rule.
expected_bucket=tfstate-dev-a665a45920422f9d417e4867
check_bucket() { [[ $1 == "$expected_bucket" && $2 == 123 && $fault != wrong-bucket ]]; }
gcloud() {
  case "$*" in
    'projects describe example-dev '*) echo 123 ;;
    "storage objects describe gs://$expected_bucket/dev/"*)
      if [[ $fault != missing-state || $4 != */cluster/* ]]; then echo "${4#gs://*/}"; fi ;;
    'container clusters get-credentials kdp-dev --dns-endpoint --project=example-dev --location=us-central1')
      echo credentials >>trace ;;
    *) exit 1 ;;
  esac
}
terraform() {
  case "$*" in
    "-chdir=$boot init -input=false -lockfile=readonly -backend-config=bucket=$expected_bucket") ;;
    "-chdir=$boot console -no-color")
      grep -qx 'var.project_id'
      if [[ $fault == wrong-input ]]; then echo '"other-dev"'; else echo '"example-dev"'; fi ;;
    "-chdir=$boot output -raw project_id") echo example-dev ;;
    "-chdir=$boot output -raw state_bucket") [[ $fault != wrong-output ]] && echo "$expected_bucket" ;;
    "-chdir=$cluster output -raw location") echo us-central1 ;;
    *) exit 1 ;;
  esac
}
python3() {
  case "$*" in
    '-m scripts.dev init foundation'|'-m scripts.dev init cluster'|'-m scripts.dev preflight cluster') ;;
    '-m scripts.dev init platform') [[ $fault != mismatch ]] ;;
    *) exit 1 ;;
  esac
}
make() { echo "Recovery must not contact a registry" >&2; exit 1; }
bash() { [[ $* == 'scripts/namespaces.sh recover' && $fault != receipt ]] && echo verified >>trace; }
touch "$boot/backend.tf.example"
if [[ $fault == local ]]; then touch "$boot/terraform.tfstate"; fi
if [[ $fault == existing ]]; then touch "$boot/backend.gcs.tf"; fi
recover <<< example-dev
