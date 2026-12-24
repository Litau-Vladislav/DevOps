import base64
import hashlib
import shlex
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from infra import lab


ADDRESS = "192.0.2.10"


class LabTransportTests(unittest.TestCase):
    def test_detects_standard_wsl2_kernels(self):
        for release, expected in (
            ("5.15.167.4-microsoft-standard-WSL2", True),
            ("4.19.104-microsoft-standard", True),
            ("4.4.0-19041-Microsoft", False),
            ("6.8.0-55-generic", False),
        ):
            with self.subTest(release=release), patch.object(
                lab.os, "uname", return_value=SimpleNamespace(release=release)
            ):
                self.assertEqual(lab.is_wsl2(), expected)

    def test_linux_does_not_probe_tcp_or_require_powershell(self):
        with (
            patch.object(lab, "is_wsl2", return_value=False),
            patch.object(lab.socket, "create_connection") as connect,
            patch.object(lab.shutil, "which") as which,
        ):
            self.assertEqual(lab.ssh_transport_options(ADDRESS), [])
        connect.assert_not_called()
        which.assert_not_called()

    def test_wsl2_reachable_ssh_uses_direct_connection(self):
        with (
            patch.object(lab, "is_wsl2", return_value=True),
            patch.object(lab.socket, "create_connection") as connect,
            patch.object(lab.shutil, "which") as which,
        ):
            self.assertEqual(lab.ssh_transport_options(ADDRESS), [])
        connect.assert_called_once_with((ADDRESS, 22), timeout=2)
        connect.return_value.__exit__.assert_called_once()
        which.assert_not_called()

    def test_wsl2_unreachable_ssh_adds_one_proxy_command_to_inventory_args(self):
        with (
            patch.object(lab, "is_wsl2", return_value=True),
            patch.object(lab.socket, "create_connection", side_effect=TimeoutError),
            patch.object(lab.shutil, "which", return_value="/mnt/c/Windows/powershell.exe"),
        ):
            options = lab.ssh_transport_options(ADDRESS)
        # Ansible получает общие параметры SSH, SFTP и SCP в экранированной строке.
        flag, argument = shlex.split(shlex.join(options))
        self.assertEqual(flag, "-o")
        key, value = argument.split("=", 1)
        self.assertEqual(key, "ProxyCommand")
        command = shlex.split(value)
        self.assertEqual(command[:-1], [
            "powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
        ])
        script = base64.b64decode(command[-1]).decode("utf-16-le")
        self.assertTrue(script.startswith(f"$targetAddress = '{ADDRESS}'\n"))
        self.assertIn("OpenStandardInput().CopyToAsync", script)
        self.assertIn("CopyToAsync([Console]::OpenStandardOutput())", script)

    def test_wsl2_fallback_reports_missing_powershell(self):
        with (
            patch.object(lab, "is_wsl2", return_value=True),
            patch.object(lab.socket, "create_connection", side_effect=ConnectionRefusedError),
            patch.object(lab.shutil, "which", return_value=None),
        ):
            with self.assertRaisesRegex(RuntimeError, r"powershell\.exe"):
                lab.ssh_transport_options(ADDRESS)

    def test_windows_http_hashes_exact_bytes_for_requested_job(self):
        body = '[{"text":"цитата"}]\n'.encode("utf-8")
        response = subprocess.CompletedProcess(args=[], returncode=0, stdout=body, stderr=b"")
        with (
            patch.object(lab.shutil, "which", return_value="/mnt/c/Windows/powershell.exe"),
            patch.object(lab.subprocess, "run", return_value=response) as run,
        ):
            self.assertEqual(lab.windows_http_sha256(ADDRESS, "example_1"), hashlib.sha256(body).hexdigest())
        command = run.call_args.args[0]
        script = base64.b64decode(command[-1]).decode("utf-16-le")
        self.assertIn(f"http://{ADDRESS}/example_1.json", script)
        self.assertIn("$request.AllowAutoRedirect = $false", script)
        self.assertEqual(run.call_args.kwargs["timeout"], 8)

    def test_windows_http_rejects_invalid_address_and_job_before_running_command(self):
        with patch.object(lab.subprocess, "run") as run:
            with self.assertRaises(ValueError):
                lab.windows_http_sha256("invalid", "example")
            with self.assertRaises(ValueError):
                lab.windows_http_sha256(ADDRESS, "../example")
        run.assert_not_called()

    def test_windows_http_reports_process_failure(self):
        response = subprocess.CompletedProcess(args=[], returncode=1, stdout=b"", stderr=b"HTTP 404")
        with (
            patch.object(lab.shutil, "which", return_value="/mnt/c/Windows/powershell.exe"),
            patch.object(lab.subprocess, "run", return_value=response),
        ):
            with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
                lab.windows_http_sha256(ADDRESS, "example")
