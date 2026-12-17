# Source after the platform apply. Bind every kubectl call to the verified GKE target.
source scripts/session.sh || return 1

check_target() {
  python3 -m scripts.dev preflight platform &&
    workload=$(python3 scripts/release.py --check) &&
    [[ $workload == url-shortener || $workload == http-service ]] &&
    app="applications.argoproj.io/$workload" &&
    project=$(terraform -chdir="$boot" output -raw project_id) &&
    location=$(terraform -chdir="$run/live/dev/cluster" output -raw location) &&
    ctx="gke_${project:?}_${location:?}_kdp-dev" &&
    server=$(kubectl --kubeconfig="$KUBECONFIG" --context="$ctx" config view --minify -o jsonpath='{.clusters[0].cluster.server}') &&
    printf '%s %s\n' "$ctx" "${server:?}"
}
check_target || return 1

kdev() {
  kubectl --kubeconfig="${KUBECONFIG:?}" --context="${ctx:?}" --server="${server:?}" "$@"
}

# On first install, never adopt another controller's rules.
check_baseline() {
  local ns existing
  local namespaces=(lab-dev)
  if [[ $workload == url-shortener ]]; then namespaces+=(lab-dev-db); fi
  for ns in "${namespaces[@]}"; do
    # Exactly one policy, selecting every pod with no ingress exceptions.
    existing=$(kdev -n "$ns" get networkpolicies \
      -o jsonpath='{range .items[*]}{.metadata.name}{"|"}{.spec.podSelector}{"|"}{.spec.policyTypes[*]}{"|"}{.spec.ingress[*]}{end}') || return 1
    if [[ $existing != 'default-deny-ingress|{}|Ingress|' ]]; then
      echo "Expected only default-deny-ingress in $ns. Review the live policies." >&2
      return 1
    fi
  done
}

# The policy Application stays on one commit and one file during both rollouts.
wait_network() {
  local sha
  sha=$(git rev-parse HEAD) || return 1
  kdev -n argocd wait applications.argoproj.io/network-policy --timeout=10m \
    --for="jsonpath={.status.sync.comparedTo.source.directory.include}=$workload.yaml" \
    --for="jsonpath={.status.sync.revision}=$sha" \
    --for='jsonpath={.status.sync.status}=Synced' --for='jsonpath={.status.health.status}=Healthy' || return 1
  kdev get -f "deploy/platform/network-policies/$workload.yaml" -o name
}

# A and B share a commit. Check the actual release selector, HPA and ready replicas.
wait_release() {
  local selector expected sha row available
  [[ ${1:-} == a || ${1:-} == b ]] || return 1
  if [[ $workload == http-service ]]; then
    selector='helm.valueFiles[0]'
    expected=values.yaml
    if [[ $1 == b ]]; then expected=release-b.yaml; fi
  else
    selector=path
    expected="deploy/shortener/$1"
  fi
  sha=$(git rev-parse HEAD) || return 1
  kdev -n argocd wait "$app" --timeout=10m \
    --for="jsonpath={.status.sync.comparedTo.source.$selector}=$expected" \
    --for="jsonpath={.status.sync.revision}=$sha" \
    --for='jsonpath={.status.sync.status}=Synced' --for='jsonpath={.status.health.status}=Healthy' || return 1
  kdev -n lab-dev wait "hpa/$workload" --for=condition=ScalingActive --timeout=4m || return 1
  kdev -n lab-dev rollout status "deployment/$workload" --timeout=10m || return 1
  available=$(kdev -n lab-dev get "deployment/$workload" -o jsonpath='{.status.availableReplicas}') || return 1
  [[ "$available" =~ ^[0-9]+$ && $available -ge 2 ]] || { echo 'Wait for at least two available replicas.' >&2; return 1; }
  row=$(kdev -n argocd get "$app" -o "jsonpath={.spec.source.$selector} {.status.sync.comparedTo.source.$selector} {.status.sync.revision} {.status.sync.status} {.status.health.status}{.operation.sync}") || return 1
  echo "$row"
  [[ "$row" == "$expected $expected $sha Synced Healthy" ]] || return 1
  kdev -n lab-dev get pods -l "app.kubernetes.io/name=$workload" \
    -o custom-columns='POD:.metadata.name,READY:.status.containerStatuses[0].ready,IMAGE:.spec.containers[0].image'
}

check_link() {
  [[ $workload == url-shortener ]] || return 1
  local uid
  [[ ${1:-} == a || ${1:-} == b ]] || return 1
  uid=$(kdev -n lab-dev-db get pvc data-postgres-0 -o jsonpath='{.metadata.uid}') || return 1
  [[ "$uid" == "${claim:?}" ]] || return 1
  kdev -n lab-dev exec probe -- python3 /probe/client.py check "${original:?}" "$1"
}
