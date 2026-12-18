#!/usr/bin/env bash
# Reconnect a private checkout to an existing GKE deployment. Never apply or migrate state.
set -euo pipefail
source scripts/bootstrap.sh

recover() {
  local project number digest bucket layer object configured location actual
  require_terminal
  source scripts/session.sh
  check_profile
  read -r -p 'Existing dev project ID to reconnect: ' project
  [[ $project =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]] || stop 'Check the project ID.'
  for layer in "$boot" "$foundation" "$cluster"; do
    if [[ ! -f $layer/.terraform/terraform.tfstate && ( -e $layer/terraform.tfstate || -e $layer/terraform.tfstate.backup ) ]]; then
      stop "Resolve existing local state in $layer before reconnecting."
    fi
  done
  private_login

  # Use the same project-number hash as infra/bootstrap/dev/state_bucket.tf.
  number=$(gcloud projects describe "$project" --format='value(projectNumber)')
  [[ $number =~ ^[0-9]+$ ]] || stop 'Check the project number.'
  digest=$(printf %s "$number" | sha256sum)
  bucket="tfstate-dev-${digest:0:24}"
  check_bucket "$bucket" "$number"
  for layer in bootstrap foundation cluster; do
    object="dev/$layer/default.tfstate"
    actual=$(gcloud storage objects describe "gs://$bucket/$object" --format='value(name)')
    [[ $actual == "$object" ]] ||
      stop "Missing remote $layer state. Check the project or interrupted apply."
  done

  if [[ ! -f $boot/backend.gcs.tf ]]; then
    (set -C; cat "$boot/backend.tf.example" >"$boot/backend.gcs.tf")
  fi
  tf init -input=false -lockfile=readonly -backend-config="bucket=$bucket"
  configured=$(tf console -no-color <<< 'var.project_id')
  actual=$(tf output -raw project_id)
  [[ $configured == "\"$project\"" && $actual == "$project" ]] || stop 'Check the local inputs and bootstrap project.'
  actual=$(tf output -raw state_bucket)
  [[ $actual == "$bucket" ]] || stop 'Check the bootstrap state bucket.'

  python3 -m scripts.dev init foundation
  python3 -m scripts.dev init cluster
  python3 -m scripts.dev preflight cluster
  location=$(terraform -chdir="$cluster" output -raw location)
  [[ $location =~ ^[a-z]+-[a-z]+[0-9]+(-[a-z])?$ ]] || stop 'Check the cluster location.'
  gcloud container clusters get-credentials kdp-dev --dns-endpoint --project="$project" --location="$location"
  python3 -m scripts.dev init platform
  bash scripts/namespaces.sh recover
  echo 'Reconnected. Inspect make dev-status before resuming or running make dev-down.'
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then recover; fi
