#!/usr/bin/env bash
# First project only. Preserve partial state for manual recovery on any failure.
set -euo pipefail
source scripts/dev.sh
tf() { terraform -chdir="$boot" "$@"; }

expected='google_billing_budget.dev
google_storage_bucket.state
module.project.google_project.this
module.project.google_project_service.required["billingbudgets.googleapis.com"]
module.project.google_project_service.required["iam.googleapis.com"]
module.project.google_project_service.required["storage.googleapis.com"]'

check_profile() {
  python3 -c 'from scripts.dev import PRIVATE, check_environment, check_checkout
from pathlib import Path
check_environment(PRIVATE, require_adc=False)
check_checkout(Path("infra").resolve())'
}

private_login() {
  local existing
  if [[ ! -e ${GOOGLE_APPLICATION_CREDENTIALS:?} ]]; then
    existing=$(find "${CLOUDSDK_CONFIG:?}" -mindepth 1 -print -quit)
    [[ -z $existing ]] || stop 'Restore the dedicated login and ADC in the existing profile.'
    (unset GOOGLE_APPLICATION_CREDENTIALS; gcloud auth login --no-launch-browser --update-adc)
  fi

  python3 -m scripts.dev preflight
}

check_bucket() {
  local bucket=$1 number=$2
  gcloud storage buckets describe "gs://$bucket" --raw --format=json | python3 -c 'import json, sys
b = json.load(sys.stdin)
iam = b["iamConfiguration"]
if (str(b["projectNumber"]) != sys.argv[1] or b["versioning"]["enabled"] is not True
        or iam["uniformBucketLevelAccess"]["enabled"] is not True or iam["publicAccessPrevention"] != "enforced"):
    sys.exit("Check bucket ownership, versioning and access controls.")' "$number"
}

bootstrap() {
  local existing creates checksum backup project number bucket enabled objects remote addresses
  require_terminal
  source scripts/session.sh
  check_profile
  existing=$(find "$run" \( -name '*.tfstate*' -o -name '*.tfplan*' -o -name '*.plan' \
    -o -name 'tfplan*' -o -name 'backend.gcs.tf*' -o -name '*.tfbackend' -o -name '*backend.hcl' \) -print -quit)
  [[ -z $existing ]] || stop 'Existing state, plan or backend detected. Follow the resume guide.'
  private_login
  tf init -input=false -lockfile=readonly
  tf validate
  [[ $(tf workspace show) == default ]] || stop 'Expected the default workspace.'
  tf plan -input=false -out=bootstrap.tfplan
  # Inspect the saved plan in memory. Never write JSON containing billing details.
  checksum=$(sha256sum "$boot/bootstrap.tfplan")
  creates=$(tf show -json bootstrap.tfplan | python3 -c 'import json, sys
for item in json.load(sys.stdin)["resource_changes"]:
    if item["change"]["actions"] != ["create"]:
        sys.exit("Bootstrap must contain only creates.")
    print(item["address"])' | LC_ALL=C sort)
  [[ $creates == "$expected" ]] || stop 'Expected exactly the six bootstrap resources.'
  confirm 'Create this project, enable billing, and provision the budget and bucket?'
  python3 -m scripts.dev preflight
  printf '%s\n' "$checksum" | sha256sum --check --status -
  tf apply -input=false bootstrap.tfplan

  backup=$(mktemp "$dev/bootstrap.XXXXXXXX.tfstate")
  cp "$boot/terraform.tfstate" "$backup"
  echo "Private state backup: $backup"
  addresses=$(tf state list | LC_ALL=C sort)
  [[ $addresses == "$expected" ]] || stop 'Review local bootstrap state.'
  project=$(tf output -raw project_id)
  bucket=$(tf output -raw state_bucket)
  [[ $project =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ && $bucket =~ ^tfstate-dev-[a-f0-9]{24}$ ]] || stop 'Check bootstrap outputs.'
  gcloud config set project "$project"
  number=$(gcloud projects describe "$project" --format='value(projectNumber)')
  enabled=$(gcloud billing projects describe "$project" --format='value(billingEnabled)')
  [[ $number =~ ^[0-9]+$ && ${enabled,,} == true ]] || stop 'Check the project and billing link.'
  check_bucket "$bucket" "$number"
  objects=$(gcloud storage ls --all-versions "gs://$bucket/")
  [[ -z $objects ]] || stop 'State bucket is not empty. Review before migration.'

  # Terraform prompts before copying local state. Never force migration.
  python3 -m scripts.dev preflight
  (set -C; cat "$boot/backend.tf.example" >"$boot/backend.gcs.tf")
  tf init -input=true -migrate-state -lockfile=readonly -backend-config="bucket=$bucket"
  remote=$(gcloud storage objects describe "gs://$bucket/dev/bootstrap/default.tfstate" --format='value(name)')
  [[ $remote == dev/bootstrap/default.tfstate ]] || stop 'Verify the remote bootstrap object.'
  python3 -m scripts.dev preflight
  addresses=$(tf state list | LC_ALL=C sort)
  [[ $addresses == "$expected" ]] || stop 'Remote bootstrap state differs from the expected six resources.'
  # Refresh all six resources, including the scoped billing budget. Require zero changes.
  tf plan -input=false -detailed-exitcode
  echo 'Verified the bootstrap project, budget and remote state.'
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then bootstrap; fi
