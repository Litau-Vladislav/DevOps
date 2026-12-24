import json
import subprocess
import unittest
from unittest.mock import patch

from infra import prepare_images as images


def image(revision="abc", arch="arm64"):
    return {
        "Os": "linux", "Architecture": arch, "RootFS": {"Layers": ["layer1"]},
        "Config": {"Labels": {images.REVISION_LABEL: revision}},
    }


class PrepareImagesTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch.object(images.subprocess, "run"))
        self.sleep = self.enterContext(patch.object(images.time, "sleep"))
        self.services = {"redis": {"image": "redis:test"}, "worker": {"image": "worker:test"}}

    def test_existing_images_need_no_download_or_build(self):
        self.run.return_value = subprocess.CompletedProcess([], 0, json.dumps([image()]))
        result = images.prepare_images("linux/arm64", self.services, "abc")
        self.assertFalse(result["changed"])
        self.assertEqual(len(result["images"]), 2)
        self.assertEqual(self.run.call_count, 2)
        for call in self.run.call_args_list:
            self.assertEqual(call.args[0][:3], ["docker", "image", "inspect"])

    def test_missing_images_are_prepared_for_vm_platform(self):
        missing = subprocess.CompletedProcess([], 1, "", "Error: No such image")
        success = subprocess.CompletedProcess([], 0, "")
        ready = subprocess.CompletedProcess([], 0, json.dumps([image()]))
        self.run.side_effect = [missing, success, ready] * 2
        result = images.prepare_images("linux/arm64", self.services, "abc")
        self.assertTrue(result["changed"])
        self.assertEqual(self.run.call_args_list[1].args[0], [
            "docker", "pull", "--platform", "linux/arm64", "redis:test",
        ])
        build = self.run.call_args_list[4].args[0]
        self.assertIn("--load", build)
        self.assertIn("linux/arm64", build)
        self.assertIn(f"{images.REVISION_LABEL}=abc", build)

    def test_changed_worker_alone_is_rebuilt(self):
        old = subprocess.CompletedProcess([], 0, json.dumps([image("old")]))
        self.run.side_effect = [
            old, old, subprocess.CompletedProcess([], 0, ""),
            subprocess.CompletedProcess([], 0, json.dumps([image()])),
        ]
        self.assertTrue(images.prepare_images("linux/arm64", self.services, "abc")["changed"])
        self.assertEqual(self.run.call_args_list[2].args[0][1:3], ["buildx", "build"])

    def test_inspect_failure_does_not_trigger_pull(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, "", "Cannot connect to daemon")
        with self.assertRaisesRegex(RuntimeError, "Cannot connect"):
            images.prepare_images("linux/arm64", self.services, "abc")
        self.run.assert_called_once()

    def test_foreign_architecture_is_not_reused(self):
        self.run.side_effect = [
            subprocess.CompletedProcess([], 0, json.dumps([image(arch="amd64")])),
            subprocess.CompletedProcess([], 1, "", "platform not found"),
        ]
        self.assertIsNone(images.inspect_image("worker:test", "linux/arm64"))

    def test_retry_after_network_failure(self):
        self.run.side_effect = [
            subprocess.CompletedProcess([], 1, "[Errno 101] Network is unreachable"),
            subprocess.CompletedProcess([], 0, ""),
        ]
        images.acquire_image(["pull", "redis:test"])
        self.sleep.assert_called_once_with(10)

    def test_retry_limit(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, "dial tcp: i/o timeout")
        with self.assertRaisesRegex(RuntimeError, "i/o timeout"):
            images.acquire_image(["pull", "redis:test"])
        self.assertEqual(self.run.call_count, 5)
        self.assertEqual(self.sleep.call_count, 4)

    def test_pip_timeout_argument_is_not_a_network_failure(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, "pip --timeout 30: invalid requirement")
        with self.assertRaisesRegex(RuntimeError, "invalid requirement"):
            images.acquire_image(["buildx", "build"])
        self.run.assert_called_once()

    def test_fingerprint_uses_layers_and_config_not_index(self):
        original = images.fingerprint(image())
        self.assertEqual(original, images.fingerprint(image() | {"Id": "other"}))
        self.assertNotEqual(original, images.fingerprint(image("new")))
        self.assertNotEqual(original, images.fingerprint(image() | {"RootFS": {"Layers": ["new"]}}))

    def test_revision_covers_docker_context(self):
        paths = []
        def read_file(path):
            paths.append(path.relative_to(images.ROOT).as_posix())
            return b"data"

        with patch.object(images.Path, "read_bytes", read_file):
            images.build_revision(images.ROOT)
        rules = (images.ROOT / ".dockerignore").read_text().splitlines()
        self.assertEqual(set(paths), {".dockerignore", "Dockerfile"} | {
            rule[1:] for rule in rules if rule.startswith("!") and not rule.endswith("/")
        })
