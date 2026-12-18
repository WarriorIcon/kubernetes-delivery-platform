"""Check the rendered Argo CD chart before installing it on the dev cluster."""

import re
import sys

import yaml


ARGO = "quay.io/argoproj/argocd:v3.6.7"
REDIS = "ecr-public.aws.com/docker/library/redis:8.6.4-alpine"
WORKLOADS = {
    "argocd-application-controller": "StatefulSet",
    "argocd-applicationset-controller": "Deployment",
    "argocd-repo-server": "Deployment",
    "argocd-server": "Deployment",
    "argocd-redis": "Deployment",
    "argocd-redis-secret-init": "Job",
}
ALLOWED = {"NetworkPolicy", "ServiceAccount", "Secret", "ConfigMap", "Role", "RoleBinding", "Service"}


def require(condition, message):
    if not condition:
        sys.exit("Rejected Argo CD chart: " + message)


def check_container(pod, container):
    """Check regular containers and the repo-server copyutil init container."""
    name = container["name"]
    security = {**pod.get("securityContext", {}), **container.get("securityContext", {})}
    require(security.get("runAsNonRoot") is True and security.get("runAsUser") != 0
            and security.get("seccompProfile") == {"type": "RuntimeDefault"}
            and security.get("allowPrivilegeEscalation") is False and not security.get("privileged")
            and security.get("readOnlyRootFilesystem") is True
            and security.get("capabilities") == {"drop": ["ALL"]}, "unsafe container " + name)
    require(not any(p.get("hostPort") for p in container.get("ports", [])), "host port")

    # This profile uses millicores and MiB. General-purpose bursting Pods need
    # at least 50m / 52Mi with a 1:1 to 1:6.5 vCPU-to-GiB ratio.
    requests = container.get("resources", {}).get("requests", {})
    cpu = re.fullmatch(r"([0-9]+)m", str(requests.get("cpu")))
    memory = re.fullmatch(r"([0-9]+)Mi", str(requests.get("memory")))
    require(cpu and memory, "missing or unexpected request units for " + name)
    millicores, mib = int(cpu[1]), int(memory[1])
    require(millicores >= 50 and mib >= 52 and 1 <= (mib / 1024) / (millicores / 1000) <= 6.5,
            "Autopilot would adjust requests for " + name)


def check_ingress(objects):
    policies = {name: obj["spec"] for (kind, name), obj in objects.items() if kind == "NetworkPolicy"}
    # NetworkPolicies are additive. A single extra allow-all bypasses default deny.
    require(set(policies) == {"default-deny-ingress", "argocd-repo-server", "argocd-redis"}, "policy set")
    require(policies.pop("default-deny-ingress") == {"podSelector": {}, "policyTypes": ["Ingress"]},
            "missing ingress isolation")

    def selector(name):
        return {"matchLabels": {"app.kubernetes.io/name": name, "app.kubernetes.io/instance": "argocd"}}

    for name, policy in policies.items():
        require(policy["policyTypes"] == ["Ingress"] and policy["podSelector"] == selector(name),
                "unexpected policy target " + name)
        peers = ["argocd-server", "argocd-application-controller"]
        peers.append("argocd-repo-server" if name == "argocd-redis" else "argocd-applicationset-controller")
        rules = policy["ingress"]
        require(len(rules) == (1 if name == "argocd-redis" else 2), "unexpected ingress for " + name)
        require(rules[0].get("ports") == [{"port": name.removeprefix("argocd-"), "protocol": "TCP"}]
                and len(rules[0].get("from", [])) == len(peers)
                and all({"podSelector": selector(peer)} in rules[0]["from"] for peer in peers),
                "unexpected component access to " + name)
        if name == "argocd-repo-server":
            require(rules[1] == {
                "ports": [{"port": "metrics"}],
                "from": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "argocd"}}}],
            }, "unexpected metrics access")


objects = {}
for obj in yaml.safe_load_all(sys.stdin):
    if obj is None:
        continue
    kind, meta = obj["kind"], obj["metadata"]
    name = meta["name"]
    require(meta.get("namespace") == "argocd", "unexpected namespace")
    require(kind in ALLOWED or WORKLOADS.get(name) == kind, "unexpected resource")
    require((kind, name) not in objects, "duplicate resource")
    objects[kind, name] = obj
    if kind == "Role":
        require(name in WORKLOADS and name != "argocd-redis", "unexpected role")
        for rule in obj.get("rules") or []:
            require(all("*" not in rule[k] for k in ("apiGroups", "resources", "verbs")), "wildcard rule")
    if kind == "Service":
        spec = obj["spec"]
        require(spec.get("type", "ClusterIP") == "ClusterIP" and not spec.get("externalIPs"), "exposed service")

for (kind, name), obj in objects.items():
    if kind == "RoleBinding":
        ref = obj["roleRef"]
        require(ref["kind"] == "Role" and ref["name"] == name and ("Role", name) in objects, "unapproved role")
        require(obj["subjects"] == [{"kind": "ServiceAccount", "name": name, "namespace": "argocd"}]
                and ("ServiceAccount", name) in objects, "unapproved subject")

for name, kind in WORKLOADS.items():
    pod = objects[kind, name]["spec"]["template"]["spec"]
    if name != "argocd-redis":
        require(pod["serviceAccountName"] == name and ("RoleBinding", name) in objects, "unexpected identity")
    if name in ("argocd-redis", "argocd-repo-server"):
        require(pod.get("automountServiceAccountToken") is False, "unnecessary API token")
    else:
        account = objects["ServiceAccount", name]
        require(pod.get("automountServiceAccountToken", account.get("automountServiceAccountToken", True)) is True,
                "missing API token for " + name)
    require(not any(pod.get(k) for k in ("hostNetwork", "hostPID", "hostIPC")), "host namespace")
    require(not any("hostPath" in volume for volume in pod.get("volumes", [])), "host mount")
    for container in pod.get("initContainers", []) + pod["containers"]:
        expected = REDIS if name == "argocd-redis" and container in pod["containers"] else ARGO
        require(container["image"] == expected, "unexpected image for " + name)
        check_container(pod, container)

check_ingress(objects)
appset = objects["Deployment", "argocd-applicationset-controller"]["spec"]
tracked = sys.argv[1:] == ["true"]
if tracked:
    args = appset["template"]["spec"]["containers"][0]["args"]
    require("--policy=create-update" in args, "generator deletion policy")
require(appset["replicas"] == int(tracked),
        "unexpected ApplicationSet workload")
# This chart's Role is confined to argocd. Check destination grants in test_argocd_rbac.py.
require(objects["Role", "argocd-application-controller"]["rules"] == [
    {"apiGroups": [""], "resources": ["secrets", "configmaps"], "verbs": ["get", "list", "watch"]},
    {"apiGroups": ["argoproj.io"], "resources": ["applications", "applicationsets", "appprojects"],
     "verbs": ["create", "get", "list", "watch", "update", "patch", "delete"]},
    {"apiGroups": [""], "resources": ["events"], "verbs": ["create", "list"]},
    {"apiGroups": ["apps"], "resources": ["deployments"], "verbs": ["get", "list", "watch"]},
], "unexpected controller permissions")
require(objects["Role", "argocd-redis-secret-init"]["rules"] == [
    {"apiGroups": [""], "resources": ["secrets"], "resourceNames": ["argocd-redis"], "verbs": ["get"]},
    {"apiGroups": [""], "resources": ["secrets"], "verbs": ["create"]},
], "unexpected Redis hook permissions")

cm = objects["ConfigMap", "argocd-cm"]["data"]
require(cm["resource.respectRBAC"] == "normal", "RBAC discovery")
require(cm["application.resourceTrackingMethod"] == "annotation", "tracking method")
require(all(str(cm.get(k, False)).lower() == "false" for k in ("users.anonymous.enabled", "exec.enabled")), "unsafe UI")
