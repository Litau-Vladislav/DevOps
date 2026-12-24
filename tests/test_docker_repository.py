import io
import sys
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest.mock import Mock, patch

from infra.ansible.roles.docker_engine.files import check_repository


REPOSITORY = "https://download.docker.com/linux/ubuntu"
RELEASE = "noble"
PACKAGES = ["containerd.io", "docker-ce", "docker-ce-cli", "docker-buildx-plugin", "docker-compose-plugin"]


def docker_origin(**overrides):
    fields = {"site": "download.docker.com", "archive": RELEASE, "component": "stable", "trusted": True}
    return SimpleNamespace(**(fields | overrides))


class DockerRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.argv = ["check_repository.py", REPOSITORY, RELEASE, *PACKAGES]
        self.cache = {
            package: SimpleNamespace(candidate=SimpleNamespace(origins=[docker_origin()]))
            for package in PACKAGES
        }
        self.calls = Mock()
        self.calls.cache.return_value = self.cache
        self.calls.update.return_value = SimpleNamespace(returncode=0)
        self.enterContext(patch.dict(sys.modules, {"apt": SimpleNamespace(Cache=self.calls.cache)}))
        self.enterContext(patch.object(check_repository, "subprocess", SimpleNamespace(run=self.calls.update)))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))

    def test_existing_candidates_need_no_refresh(self):
        with patch.object(sys, "argv", self.argv):
            self.assertEqual(check_repository.main(), 0)
        self.calls.update.assert_not_called()
        self.calls.cache.assert_called_once_with()
        self.assertEqual(self.stderr.getvalue(), "")

    def test_rejects_missing_unavailable_or_incorrect_candidates(self):
        package = PACKAGES[-1]
        for origin in (
            docker_origin(site="example.invalid"),
            docker_origin(archive="jammy"),
            docker_origin(component="test"),
            docker_origin(trusted=False),
        ):
            with self.subTest(origin=origin):
                self.cache[package].candidate.origins = [origin]
                missing = check_repository.missing_candidates(self.cache, PACKAGES, REPOSITORY, RELEASE)
                self.assertEqual(missing, [package])

        self.cache[package].candidate = None
        self.cache.pop(PACKAGES[0])
        with patch.object(sys, "argv", self.argv):
            self.assertEqual(check_repository.main(), 1)
        self.calls.update.assert_not_called()
        self.assertIn(f"{PACKAGES[0]}, {package}", self.stderr.getvalue())

    def test_refresh_checks_candidates_after_update(self):
        def update_indexes(*_args, **_kwargs):
            self.calls.cache.assert_not_called()
            self.cache[PACKAGES[-1]].candidate = SimpleNamespace(origins=[docker_origin()])
            return SimpleNamespace(returncode=0)

        self.cache[PACKAGES[-1]].candidate = None
        self.calls.update.side_effect = update_indexes
        with patch.object(sys, "argv", [*self.argv, "--refresh"]):
            self.assertEqual(check_repository.main(), 0)
        self.assertEqual(self.calls.update.call_args.args[0], ["apt-get", "update", "--error-on=any"])
        self.calls.cache.assert_called_once_with()

    def test_failed_update_cannot_accept_candidates_from_an_old_index(self):
        self.calls.update.return_value = SimpleNamespace(returncode=100)
        with patch.object(sys, "argv", [*self.argv, "--refresh"]):
            self.assertEqual(check_repository.main(), 1)
        self.calls.cache.assert_called_once_with()
        self.assertIn("кодом 100", self.stderr.getvalue())

    def test_successful_update_with_missing_candidate_still_fails(self):
        self.cache.pop(PACKAGES[-1])
        with patch.object(sys, "argv", [*self.argv, "--refresh"]):
            self.assertEqual(check_repository.main(), 1)
        self.calls.update.assert_called_once()
        self.assertIn(PACKAGES[-1], self.stderr.getvalue())
