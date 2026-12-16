# Source after the platform apply. Bind every kubectl call to the verified GKE target.
source scripts/session.sh || return 1
app=applications.argoproj.io/url-shortener

check_target() {
  python3 -m scripts.dev preflight platform &&
    python3 scripts/release.py --check &&
    project=$(terraform -chdir="$boot" output -raw project_id) &&
    zone=$(terraform -chdir="$run/live/dev/cluster" output -raw location) &&
    ctx="gke_${project:?}_${zone:?}_kdp-dev" &&
    server=$(kubectl --kubeconfig="$KUBECONFIG" --context="$ctx" config view --minify -o jsonpath='{.clusters[0].cluster.server}') &&
    printf '%s %s\n' "$ctx" "${server:?}"
}
check_target || return 1

kdev() {
  kubectl --kubeconfig="${KUBECONFIG:?}" --context="${ctx:?}" --server="${server:?}" "$@"
}

# Both releases use the same SHA. Check the compared path as well as sync and health.
wait_release() {
  local path sha row
  [[ ${1:-} == a || ${1:-} == b ]] || return 1
  path="deploy/shortener/$1"
  sha=$(git rev-parse HEAD) || return 1
  kdev -n argocd wait "$app" --timeout=6m \
    --for="jsonpath={.status.sync.comparedTo.source.path}=$path" \
    --for="jsonpath={.status.sync.revision}=$sha" \
    --for='jsonpath={.status.sync.status}=Synced' --for='jsonpath={.status.health.status}=Healthy' || return 1
  kdev -n lab-dev rollout status deployment/url-shortener --timeout=3m || return 1
  row=$(kdev -n argocd get "$app" -o jsonpath='{.spec.source.path} {.status.sync.comparedTo.source.path} {.status.sync.revision} {.status.sync.status} {.status.health.status}{.operation.sync}') || return 1
  echo "$row"
  [[ "$row" == "$path $path $sha Synced Healthy" ]] || return 1
  kdev -n lab-dev get pods -l app.kubernetes.io/name=url-shortener \
    -o custom-columns='POD:.metadata.name,READY:.status.containerStatuses[0].ready,RELEASE:.metadata.labels.app\.kubernetes\.io/version,IMAGE:.spec.containers[0].image'
}

check_link() {
  local uid
  [[ ${1:-} == a || ${1:-} == b ]] || return 1
  uid=$(kdev -n lab-dev-db get pvc data-postgres-0 -o jsonpath='{.metadata.uid}') || return 1
  [[ "$uid" == "${claim:?}" ]] || return 1
  kdev -n lab-dev exec probe -- python3 /probe/client.py check "${original:?}" "$1"
}
