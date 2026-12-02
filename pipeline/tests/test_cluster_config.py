"""The Kubernetes stack's files agree with each other and with the command line (ADR 0057), read as files: no cluster.

The cluster serves the lakehouse on the same 127.0.0.1 ports as Compose, so `capabilities lakehouse ...` works against
either. That holds only while kind's port mappings, the Services' NodePorts and the client's addresses agree.
"""

from pathlib import Path
from urllib.parse import urlparse

import pytest
import yaml

from capabilities_pipeline.lakehouse import POLARIS_URL, S3_URL, SPARK_URL

K8S = Path(__file__).resolve().parents[2] / "deploy" / "k8s"


def documents(path: Path) -> list[dict]:
    return [document for document in yaml.safe_load_all(path.read_text(encoding="utf-8")) if document]


def kind_mappings() -> dict[int, dict]:
    """Each NodePort the control plane maps, with its mapping."""
    [control_plane] = [node for node in documents(K8S / "kind.yaml")[0]["nodes"] if node["role"] == "control-plane"]
    return {mapping["containerPort"]: mapping for mapping in control_plane["extraPortMappings"]}


def node_ports() -> dict[str, int]:
    """Every NodePort our manifests and values ask for, by service and port name."""
    ports = {}
    for path in sorted((K8S / "manifests").glob("*.yaml")):
        for document in documents(path):
            if document["kind"] == "Service" and document["spec"].get("type") == "NodePort":
                for port in document["spec"]["ports"]:
                    ports[f"{document['metadata']['name']}/{port['name']}"] = port["nodePort"]
    polaris = documents(K8S / "values" / "polaris.yaml")[0]
    for port in polaris["service"]["ports"]:
        ports[f"polaris/{port['name']}"] = port["nodePort"]
    return ports


class TestPorts:
    def test_every_node_port_is_mapped_to_this_machine_only(self):
        mappings = kind_mappings()
        for name, node_port in node_ports().items():
            assert node_port in mappings, f"{name}: NodePort {node_port} isn't mapped in kind.yaml"
            assert mappings[node_port]["listenAddress"] == "127.0.0.1", name

    @pytest.mark.parametrize("service, url", [
        ("polaris/polaris-http", POLARIS_URL), ("seaweedfs/s3", S3_URL), ("spark/connect", SPARK_URL),
    ])
    def test_the_command_line_reaches_each_service_on_its_compose_port(self, service, url):
        host_port = kind_mappings()[node_ports()[service]]["hostPort"]
        assert host_port == urlparse(url).port

    def test_no_two_mappings_share_a_host_port(self):
        host_ports = [mapping["hostPort"] for mapping in kind_mappings().values()]
        assert len(host_ports) == len(set(host_ports))


class TestImages:
    def test_every_node_runs_the_same_pinned_kubernetes(self):
        images = {node["image"] for node in documents(K8S / "kind.yaml")[0]["nodes"]}
        [image] = images
        assert "@sha256:" in image

    def test_no_manifest_runs_an_unpinned_image(self):
        for path in sorted((K8S / "manifests").glob("*.yaml")):
            for document in documents(path):
                text = yaml.safe_dump(document)
                for line in text.splitlines():
                    if line.strip().startswith(("image:", "imageName:")):
                        image = line.split(":", 1)[1].strip()
                        assert ":" in image and not image.endswith(":latest"), f"{path.name}: {image}"
