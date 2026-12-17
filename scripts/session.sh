# Source from the platform root in Bash. Keep personal profiles separate.
if [[ ! -f infra/bootstrap/dev/terraform.tfvars.example || $PWD != "$(git rev-parse --show-toplevel)" ]]; then
  echo 'Run source scripts/session.sh from the platform repository root.' >&2
  return 1
fi
umask 077
run="$PWD/infra"
boot="$run/bootstrap/dev"
foundation="$run/live/dev/foundation"
cluster="$run/live/dev/cluster"
platform="$run/live/dev/platform"
# Python and Bash select the same per-checkout profile outside Git.
dev=$(python3 -c 'from scripts.identity import private_dir; print(private_dir())') || return 1
argo="$dev/argo-install"
if [[ $(realpath -m "$dev") != "$dev" || -L $dev/gcloud || -L $dev/kubeconfig ||
      -L $dev/gcloud/application_default_credentials.json || -L $dev/argo-install ]]; then
  echo 'Check for symlinks in the dev profile.' >&2
  return 1
fi
mkdir -p "$dev/gcloud" || return 1
if [[ $(stat -c %a "$dev") != 700 || ! -O $dev ]]; then
  echo 'The dev profile must be owned by you with permissions 0700.' >&2
  return 1
fi
export CLOUDSDK_CONFIG="$dev/gcloud"
export GOOGLE_APPLICATION_CREDENTIALS="$CLOUDSDK_CONFIG/application_default_credentials.json"
export KUBECONFIG="$dev/kubeconfig"
