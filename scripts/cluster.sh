# Source after the platform apply. Bind every kubectl call to the verified GKE target.
source scripts/session.sh || return 1

check_target() {
  local selected
  python3 -m scripts.dev preflight platform &&
    selected=$(python3 scripts/release.py --check) &&
    read -r workload storage <<< "$selected" &&
    [[ -n $workload && ( $storage == postgres || $storage == stateless ) ]] &&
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
  local namespaces=(app-dev)
  if [[ $storage == postgres ]]; then namespaces+=(data-dev); fi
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

# The policy Application stays on one commit and one overlay during both rollouts.
wait_network() {
  local sha
  sha=$(git rev-parse HEAD) || return 1
  kdev -n argocd wait applications.argoproj.io/network-policy --timeout=10m \
    --for="jsonpath={.status.sync.comparedTo.source.path}=deploy/platform/overlays/$workload" \
    --for="jsonpath={.status.sync.revision}=$sha" \
    --for='jsonpath={.status.sync.status}=Synced' --for='jsonpath={.status.health.status}=Healthy' || return 1
  kdev get -k "deploy/platform/overlays/$workload" -o name
}

# A and B share a commit. Check the actual release selector, HPA and ready replicas.
wait_release() {
  local selector expected sha row available
  [[ ${1:-} == a || ${1:-} == b ]] || return 1
  selector='helm.valueFiles[-1]'
  expected="../../applications/$workload/values.yaml"
  if [[ $1 == b ]]; then expected="../../applications/$workload/release-b.yaml"; fi
  sha=$(git rev-parse HEAD) || return 1
  kdev -n argocd wait "$app" --timeout=10m \
    --for="jsonpath={.status.sync.comparedTo.source.$selector}=$expected" \
    --for="jsonpath={.status.sync.revision}=$sha" \
    --for='jsonpath={.status.sync.status}=Synced' --for='jsonpath={.status.health.status}=Healthy' || return 1
  kdev -n app-dev wait "hpa/$workload" --for=condition=ScalingActive --timeout=4m || return 1
  kdev -n app-dev rollout status "deployment/$workload" --timeout=10m || return 1
  available=$(kdev -n app-dev get "deployment/$workload" -o jsonpath='{.status.availableReplicas}') || return 1
  [[ "$available" =~ ^[0-9]+$ && $available -ge 2 ]] || { echo 'Wait for at least two available replicas.' >&2; return 1; }
  row=$(kdev -n argocd get "$app" -o "jsonpath={.spec.source.$selector} {.status.sync.comparedTo.source.$selector} {.status.sync.revision} {.status.sync.status} {.status.health.status}{.operation.sync}") || return 1
  echo "$row"
  [[ "$row" == "$expected $expected $sha Synced Healthy" ]] || return 1
  kdev -n app-dev get pods -l "app.kubernetes.io/name=$workload" \
    -o custom-columns='POD:.metadata.name,READY:.status.containerStatuses[0].ready,IMAGE:.spec.containers[0].image'
}
