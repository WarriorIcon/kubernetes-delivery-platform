"""Check the boundaries between kind, the CNI and the rendered example offline."""

import ipaddress
from pathlib import Path
import subprocess
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
KIND = ROOT / "local/kind"
CLUSTER = yaml.safe_load((KIND / "cluster.yaml").read_text())
IMAGE_PIN = r"@sha256:[0-9a-f]{64}$"


class ClusterTests(unittest.TestCase):
    def test_node_images_and_local_listeners(self):
        nodes = CLUSTER["nodes"]
        self.assertEqual([n["role"] for n in nodes], ["control-plane", "worker", "worker"])
        self.assertEqual(len({n["image"] for n in nodes}), 1)
        self.assertRegex(nodes[0]["image"], IMAGE_PIN)
        self.assertEqual(CLUSTER["networking"]["apiServerAddress"], "127.0.0.1")
        for node in nodes:
            for port in node.get("extraPortMappings", []):
                self.assertEqual(port["listenAddress"], "127.0.0.1")

    def test_calico_matches_cluster(self):
        network = CLUSTER["networking"]
        self.assertIs(network["disableDefaultCNI"], True)
        pods = ipaddress.ip_network(network["podSubnet"])
        self.assertFalse(pods.overlaps(ipaddress.ip_network(network["serviceSubnet"])))
        installation, api = yaml.safe_load_all((KIND / "calico-installation.yaml").read_text())
        self.assertEqual(api["kind"], "APIServer")
        pools = installation["spec"]["calicoNetwork"]["ipPools"]
        self.assertEqual([p["cidr"] for p in pools], [str(pods)])

    def test_audit_mounts_and_policy(self):
        control = CLUSTER["nodes"][0]
        mounts = {m["hostPath"]: m for m in control["extraMounts"]}
        server = yaml.safe_load(control["kubeadmConfigPatches"][0])["apiServer"]
        args = {arg["name"]: arg["value"] for arg in server["extraArgs"]}
        volumes = {v["hostPath"]: v for v in server["extraVolumes"]}
        for path, flag, read_only in (
            ("./local/kind/audit-policy.yaml", "audit-policy-file", True),
            ("./.local/audit", "audit-log-path", False),
        ):
            node = mounts[path]
            volume = volumes[node["containerPath"]]
            target = Path(args[flag])
            self.assertEqual(str(target if read_only else target.parent), volume["mountPath"])
            self.assertIs(node["readOnly"], read_only)
            self.assertIs(volume["readOnly"], read_only)
        for limit in ("maxsize", "maxage", "maxbackup"):
            self.assertGreater(int(args["audit-log-" + limit]), 0)
        policy = yaml.safe_load((KIND / "audit-policy.yaml").read_text())
        self.assertEqual(policy["rules"], [{"level": "Metadata"}])


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = subprocess.check_output(["make", "--no-print-directory", "render"], cwd=ROOT)
        cls.objects = {(o["kind"], o["metadata"]["name"]): o for o in yaml.safe_load_all(manifest)}
        cls.server = cls.objects["Deployment", "server"]["spec"]["template"]
        cls.allowed = cls.objects["Pod", "allowed-client"]
        cls.blocked = cls.objects["Pod", "blocked-client"]

    def test_isolated_fixture(self):
        self.assertEqual(len(self.objects), 7)
        self.assertIn(("Namespace", "network-policy-lab"), self.objects)
        for (kind, name), obj in self.objects.items():
            if kind != "Namespace":
                self.assertEqual(obj["metadata"]["namespace"], "network-policy-lab", name)

    def test_placement_and_pod_defaults(self):
        worker = CLUSTER["name"] + "-worker"
        for pod, node in ((self.server, worker), (self.allowed, worker + "2"), (self.blocked, worker + "2")):
            spec = pod["spec"]
            self.assertEqual(spec["nodeSelector"]["kubernetes.io/hostname"], node)
            self.assertIs(spec["automountServiceAccountToken"], False)
            self.assertIs(spec["securityContext"]["runAsNonRoot"], True)
            for container in spec["containers"]:
                self.assertRegex(container["image"], IMAGE_PIN)
                self.assertIs(container["securityContext"]["allowPrivilegeEscalation"], False)

    def test_deployment_selects_server_pods(self):
        selector = self.objects["Deployment", "server"]["spec"]["selector"]
        labels = self.server["metadata"]["labels"]
        self.assertTrue(labels)
        self.assertEqual(selector, {"matchLabels": labels})

    def test_service_reaches_server_port(self):
        service = self.objects["Service", "server"]["spec"]
        self.assertEqual(service["selector"], self.server["metadata"]["labels"])
        port, = service["ports"]
        self.assertEqual(port["port"], 8080)
        self.assertEqual(port.get("protocol", "TCP"), "TCP")
        container, = self.server["spec"]["containers"]
        target, = container["ports"]
        self.assertEqual(target["name"], port["targetPort"])
        self.assertEqual(target["containerPort"], 8080)
        self.assertEqual(target.get("protocol", "TCP"), "TCP")

    def test_only_allowed_client_matches_ingress_rule(self):
        deny = self.objects["NetworkPolicy", "server-deny-ingress"]["spec"]
        allow = self.objects["NetworkPolicy", "server-allow-client"]["spec"]
        for policy in (deny, allow):
            self.assertEqual(policy["policyTypes"], ["Ingress"])
            self.assertEqual(policy["podSelector"], {"matchLabels": self.server["metadata"]["labels"]})
        self.assertEqual(deny["ingress"], [])
        rule, = allow["ingress"]
        self.assertEqual(rule["ports"], [{"protocol": "TCP", "port": 8080}])
        self.assertEqual(rule["from"], [{"podSelector": {"matchLabels": {"access": "allowed"}}}])
        self.assertEqual(self.allowed["metadata"]["labels"]["access"], "allowed")
        self.assertEqual(self.blocked["metadata"]["labels"]["access"], "blocked")
