"""Check the rendered Argo CD chart before installing it on the dev cluster."""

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
        for rule in obj.get("rules") or []:
            require(all("*" not in rule[k] for k in ("apiGroups", "resources", "verbs")), "wildcard rule")
    if kind == "Service":
        spec = obj["spec"]
        require(spec.get("type", "ClusterIP") == "ClusterIP" and not spec.get("externalIPs"), "exposed service")

for (kind, name), obj in objects.items():
    if kind == "RoleBinding":
        ref = obj["roleRef"]
        require(ref["kind"] == "Role" and ("Role", ref["name"]) in objects, "unapproved role")
        for subject in obj["subjects"]:
            require(subject["kind"] == "ServiceAccount" and subject.get("namespace", "argocd") == "argocd"
                    and ("ServiceAccount", subject["name"]) in objects, "unapproved subject")

for name, kind in WORKLOADS.items():
    pod = objects[kind, name]["spec"]["template"]["spec"]
    if name in ("argocd-application-controller", "argocd-server"):
        require(pod["serviceAccountName"] == name and ("ServiceAccount", name) in objects, "unexpected identity")
    require(not pod.get("hostNetwork"), "host network")
    for container in pod.get("initContainers", []) + pod["containers"]:
        expected = REDIS if name == "argocd-redis" and container in pod["containers"] else ARGO
        require(container["image"] == expected, "unexpected image for " + name)
        require(not any(p.get("hostPort") for p in container.get("ports", [])), "host port")

cm = objects["ConfigMap", "argocd-cm"]["data"]
require(cm["resource.respectRBAC"] == "normal", "RBAC discovery")
require(cm["application.resourceTrackingMethod"] == "annotation", "tracking method")
require(all(str(cm.get(k, False)).lower() == "false" for k in ("users.anonymous.enabled", "exec.enabled")), "unsafe UI")
