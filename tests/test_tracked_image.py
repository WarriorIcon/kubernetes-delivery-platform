"""Exercise the generated ApplicationSet image expression offline using Helm's Go templates."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import yaml


@unittest.skipUnless(Path("deploy/applications/url-shortener/dev").is_dir(), "Optional shortener example excluded")
class TrackedImageTemplate(unittest.TestCase):
    def test_rendered_generator_accepts_only_pinned_shortener_images(self):
        tree = subprocess.check_output([
            "make", "--no-print-directory", "tree", "WORKLOAD=url-shortener",
            "TRACK_DEV=true", "EXTRA_APPS=", f"PYTHON={sys.executable}",
        ], text=True)
        spec, = [obj["spec"] for obj in yaml.safe_load_all(tree) if obj["kind"] == "ApplicationSet"]
        self.assertTrue(spec["goTemplate"])
        self.assertEqual(spec["goTemplateOptions"], ["missingkey=error"])
        generator = spec["generators"][0]["git"]
        self.assertEqual(generator["revision"], "main")
        selection = Path(generator["files"][0]["path"]).read_text()
        image = yaml.safe_load(selection)["image"]
        parameter, = spec["template"]["spec"]["source"]["helm"]["parameters"]
        self.assertEqual(parameter["name"], "image")
        self.assertTrue(parameter["forceString"])

        # Run the exact expression emitted for Argo CD with the parsed file as its root.
        with TemporaryDirectory() as folder:
            chart = Path(folder)
            (chart / "Chart.yaml").write_text("apiVersion: v2\nname: check\nversion: 1.0.0\n")
            (chart / "templates").mkdir()
            (chart / "templates" / "test.yaml").write_text(
                '{{ define "selection" }}' + parameter["value"] + '{{ end }}\n'
                'apiVersion: v1\nkind: ConfigMap\nmetadata: {name: check}\n'
                'data:\n  image: {{ include "selection" .Values | quote }}\n'
            )

            def render(values):
                return subprocess.run(["helm", "template", "test", folder, "-f", "-"],
                                      input=values, text=True, capture_output=True)

            candidate = image[:-1] + ("1" if image.endswith("0") else "0")
            for values, expected in [(selection, image), (f"image: {candidate}", candidate)]:
                result = render(values)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(yaml.safe_load(result.stdout)["data"]["image"], expected)

            for invalid in ["{}", "image: [", "image: []", "image: 1", "image: '{{ .image }}'",
                            "image: ghcr.io/warrioricon/go-url-shortener:latest",
                            "image: " + image.replace("ghcr.io", "ghcrXio"),
                            "image: " + image.replace("warrioricon/", "other/"),
                            "image: " + image[:-1], "image: " + image + "a",
                            f'image: "{image}\\nextra=value"']:
                with self.subTest(invalid=invalid):
                    self.assertNotEqual(render(invalid).returncode, 0)
