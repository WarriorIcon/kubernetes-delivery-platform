# Source after fetching GKE credentials. Bind every kubectl call to the verified GKE target.
source scripts/session.sh || return 1

check_target() {
  local selected mode=--check
  if [[ ${1:-} == --describe ]]; then mode=--describe; fi
  python3 -m scripts.dev preflight platform &&
    selected=$(python3 scripts/release.py "$mode") &&
    read -r workload storage extras fingerprint <<< "$selected" &&
    extras=${extras#-} &&
    [[ -n $workload && ( $storage == postgres || $storage == stateless ) ]] &&
    app="applications.argoproj.io/$workload" &&
    project=$(terraform -chdir="$boot" output -raw project_id) &&
    location=$(terraform -chdir="$run/live/dev/cluster" output -raw location) &&
    ctx="gke_${project:?}_${location:?}_kdp-dev" &&
    server=$(kubectl --kubeconfig="$KUBECONFIG" --context="$ctx" config view --minify -o jsonpath='{.clusters[0].cluster.server}') &&
    printf '%s %s\n' "$ctx" "${server:?}"
}
check_target "${1:-}" || return 1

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

# A controller may report Healthy just before it clears the sync operation.
wait_idle() {
  local item=$1 operation attempt
  for attempt in {1..30}; do
    operation=$(kdev -n argocd get "$item" -o jsonpath='{.operation}') || return 1
    [[ -n $operation ]] || return 0
    sleep 2 || return 1
  done
  echo "Sync still active for $item. Inspect the operation in Argo CD." >&2
  return 1
}

wait_parent() {
  local parent=applications.argoproj.io/kdp-root phase=$2
  local fields=("--for=jsonpath={.status.sync.revision}=$1" '--for=jsonpath={.status.sync.status}=Synced')
  if [[ $phase != current ]]; then
    fields+=("--for=jsonpath={.status.sync.comparedTo.source.helm.valuesObject.phase}=$phase")
  fi
  kdev -n argocd wait "$parent" --timeout=5m "${fields[@]}" || return 1
  wait_idle "$parent" || return 1
  # A matching phase only signals progress. Verify the complete parent and
  # child sources in a single snapshot before declaring the release successful.
  (set -o pipefail; kdev -n argocd get applications.argoproj.io -o json |
    python3 scripts/release.py --verify-sync "$phase")
}

# Each service gets a separate Kustomize overlay. Only the primary may use data-dev.
wait_network() {
  local sha name child
  local -a names
  IFS=, read -ra names <<< "$workload${extras:+,$extras}"
  sha=$(git rev-parse HEAD) || return 1
  for name in "${names[@]}"; do
    child="applications.argoproj.io/net-$name"
    if [[ $name == "$workload" ]]; then child=applications.argoproj.io/network-policy; fi
    kdev -n argocd wait "$child" --for=create --timeout=5m || return 1
    kdev -n argocd wait "$child" --timeout=10m \
      --for="jsonpath={.status.sync.comparedTo.source.path}=deploy/kubernetes-baseline/network-policies/overlays/$name" \
      --for="jsonpath={.status.sync.revision}=$sha" \
      --for='jsonpath={.status.sync.status}=Synced' --for='jsonpath={.status.health.status}=Healthy' || return 1
    wait_idle "$child" || return 1
    if [[ $name == "$workload" ]]; then
      kdev get -k "deploy/kubernetes-baseline/network-policies/overlays/$name" -o name || return 1
    else
      kdev -n app-dev get "networkpolicy/$name-client-to-http" -o name || return 1
    fi
  done
  wait_parent "$sha" current
}

wait_release() {
  local name sha phase
  local -a names
  [[ ${1:-} == a || ${1:-} == b ]] || return 1
  IFS=, read -ra names <<< "$workload${extras:+,$extras}"
  sha=$(git rev-parse HEAD) || return 1
  for name in "${names[@]}"; do
    phase=a
    if [[ $name == "$workload" ]]; then phase=$1; fi
    wait_service "$name" "$phase" "$sha" || return 1
  done
  wait_parent "$sha" "$1"
}

wait_service() {
  local name=$1 phase=$2 sha=$3 child="applications.argoproj.io/$1" expected available
  expected="../../../applications/$name/dev/values.yaml"
  if [[ $phase == b ]]; then expected="../../../applications/$name/dev/release-b.yaml"; fi
  kdev -n argocd wait "$child" --for=create --timeout=5m || return 1
  kdev -n argocd wait "$child" --timeout=10m \
    --for="jsonpath={.status.sync.comparedTo.source.helm.valueFiles[-1]}=$expected" \
    --for="jsonpath={.status.sync.revision}=$sha" \
    --for='jsonpath={.status.sync.status}=Synced' --for='jsonpath={.status.health.status}=Healthy' || return 1
  kdev -n app-dev wait "hpa/$name" --for=condition=ScalingActive --timeout=4m || return 1
  kdev -n app-dev rollout status "deployment/$name" --timeout=10m || return 1
  available=$(kdev -n app-dev get "deployment/$name" -o jsonpath='{.status.availableReplicas}') || return 1
  [[ "$available" =~ ^[0-9]+$ && $available -ge 2 ]] || { echo "Wait for two available replicas of $name." >&2; return 1; }
  wait_idle "$child" || return 1
  kdev -n app-dev get pods -l "app.kubernetes.io/name=$name" \
    -o custom-columns='POD:.metadata.name,READY:.status.containerStatuses[0].ready,IMAGE:.spec.containers[0].image'
}

# The child can stay Healthy after its ApplicationSet stops reconciling.
tracked_status() {
  local crd generator='' repository controller desired deployed pods field image
  local -a images
  crd=$(kdev get crd/applicationsets.argoproj.io --ignore-not-found -o name) || return 1
  if [[ -n $crd ]]; then
    generator=$(kdev -n argocd get applicationsets.argoproj.io/dev-image --ignore-not-found \
      -o 'jsonpath={.metadata.name}{range .status.conditions[*]}{" "}{.type}{"="}{.status}{end}') || return 1
  fi
  if [[ -z $generator ]]; then
    if [[ ! -f $argo/child-dev-image.yaml ]]; then
      # A recovered profile may only have the live parent, without staged children.
      [[ -n $crd ]] || return 0
      repository=$(kdev -n argocd get applications.argoproj.io/kdp-root --ignore-not-found \
        -o jsonpath='{.spec.source.helm.valuesObject.imageRepository}') || return 1
      [[ -n $repository ]] || return 0
    fi
    echo 'Expected ApplicationSet/dev-image is missing.' >&2
    return 1
  fi

  controller=$(kdev -n argocd get deployment/argocd-applicationset-controller \
    -o 'jsonpath={.status.readyReplicas}{"/"}{.spec.replicas}') || return 1
  printf 'ApplicationSet/%s  Controller ready %s\n' "$generator" "$controller"
  desired=$(kdev -n argocd get "$app" -o 'jsonpath={.spec.source.helm.parameters[?(@.name=="image")].value}') || return 1
  field="spec.containers[?(@.name==\"$workload\")].image"
  deployed=$(kdev -n app-dev get "deployment/$workload" -o "jsonpath={.spec.template.$field}") || return 1
  pods=$(kdev -n app-dev get pods -l "app.kubernetes.io/name=$workload" -o "jsonpath={.items[*].$field}") || return 1
  printf 'Application image  %s\nDeployment image   %s\nPod images         %s\n' "$desired" "$deployed" "${pods:-none}"
  if [[ $controller != 1/1 || $generator != *' ErrorOccurred=False'* || $generator != *' ParametersGenerated=True'* ||
        $generator != *' ResourcesUpToDate=True'* ]]; then
    echo 'Check the ApplicationSet controller and generator before trusting the child status.' >&2
    return 1
  fi
  read -ra images <<< "$pods"
  for image in "$deployed" "${images[@]}"; do
    if [[ ! $desired =~ @sha256:[a-f0-9]{64}$ || $image != "$desired" || -z $pods ]]; then
      echo "Check the $workload rollout. Expected the generated image on every Pod." >&2
      return 1
    fi
  done
}
